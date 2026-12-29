"""Phase 3 tests: Cloud Idle Auto-Shutdown, Burst Templates/Bootstrap, and @cf.remote decorator."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NB_DIR = os.path.join(REPO_ROOT, "ComputeFabricNotebook")
AGENT_SRC_DIR = os.path.join(REPO_ROOT, "ComputeAgent", "src")
if NB_DIR not in sys.path:
    sys.path.insert(0, NB_DIR)

from cf_runtime import ComputeFabricRuntime


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http_json(url: str, method: str = "GET", token: str = "", body=None):
    headers = {}
    if token:
        headers["X-CF-Token"] = token
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class _MockCloudWorker:
    def __init__(self, node_id: str, node_name: str, token: str):
        self.node_id = node_id
        self.node_name = node_name
        self.token = token
        self.port = _free_port()
        self._loop = None
        self._stop_evt = None
        self._thread = None

    def start(self):
        ready = threading.Event()

        def _run():
            import websockets

            async def _handler(ws):
                await ws.send(
                    json.dumps(
                        {
                            "type": "register",
                            "nodeId": self.node_id,
                            "nodeName": self.node_name,
                            "role": "worker",
                            "origin": "cloud",
                            "token": self.token,
                            "maxConcurrent": 2,
                        }
                    )
                )
                try:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") == "specs":
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "specs_result",
                                        "nodeId": self.node_id,
                                        "taskId": msg.get("taskId"),
                                        "specs": {"CPU": {"cores": 4}, "RAM": {"total": 8 * 1024**3, "free": 6 * 1024**3}, "GPU": []},
                                    }
                                )
                            )
                except Exception:
                    pass

            async def _main():
                self._stop_evt = asyncio.Event()
                async with websockets.serve(_handler, "127.0.0.1", self.port):
                    ready.set()
                    await self._stop_evt.wait()

            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(_main())

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        ready.wait(timeout=5)
        return self

    def stop(self):
        if self._loop and self._stop_evt:
            self._loop.call_soon_threadsafe(self._stop_evt.set)
        if self._thread:
            self._thread.join(timeout=3)


class TestCloudBurstAndRemote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="cf-p3-test-")
        cls.comm_port = _free_port()
        cls.worker_http_port = _free_port()
        cls.token = "phase3-burst-remote-token-123456"
        cls.base_url = f"http://127.0.0.1:{cls.comm_port}"
        cls.db_path = os.path.join(cls.tmp_dir, "p3.db")

        comm_entry = os.path.join(REPO_ROOT, "comm_server", "dist", "index.js")
        comm_env = {
            **os.environ,
            "PORT": str(cls.comm_port),
            "PUBLIC_PORT": "0",
            "SQLITE_DB_PATH": cls.db_path,
            "CF_CLUSTER_TOKEN": cls.token,
            "ENABLE_LAN_DISCOVERY": "false",
            "CF_ENABLE_CUSTOM_HOOKS": "true",
            "CF_IDLE_CHECK_INTERVAL_MS": "400",
        }
        cls.comm_proc = subprocess.Popen(
            ["node", comm_entry],
            cwd=os.path.join(REPO_ROOT, "comm_server"),
            env=comm_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.time() + 12
        while time.time() < deadline:
            try:
                c, _ = _http_json(f"{cls.base_url}/health")
                if c == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("CommServer failed to start")

        worker_env = {
            **os.environ,
            "COMM_SERVER_URL": f"ws://127.0.0.1:{cls.comm_port}",
            "CF_CLUSTER_TOKEN": cls.token,
            "CF_NODE_NAME": "p3-lan-worker",
            "PORT": str(cls.worker_http_port),
            "CF_DATA_DIR": os.path.join(cls.tmp_dir, "worker-data"),
        }
        cls.worker_proc = subprocess.Popen(
            [sys.executable, os.path.join(AGENT_SRC_DIR, "agent.py")],
            cwd=AGENT_SRC_DIR,
            env=worker_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        cls.rt = ComputeFabricRuntime(cls.base_url, cluster_token=cls.token)
        deadline = time.time() + 15
        while time.time() < deadline:
            if len(cls.rt.cluster_info()) >= 1:
                break
            time.sleep(0.25)

    @classmethod
    def tearDownClass(cls):
        for p in (getattr(cls, "worker_proc", None), getattr(cls, "comm_proc", None)):
            if p is not None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_01_cf_remote_decorator_sync_submit_and_map(self):
        @self.rt.remote(target="auto", timeout=20)
        def _scale(x, factor=3):
            return x * factor

        self.assertEqual(_scale(7, factor=4), 28)
        fut = _scale.submit(5, factor=6)
        self.assertEqual(fut.result(timeout=20), 30)
        self.assertEqual(_scale.map([1, 2, 3]), [3, 6, 9])

    def test_02_burst_templates_and_hardened_bootstrap_script(self):
        code, created = _http_json(
            f"{self.base_url}/cloud-burst/templates",
            method="POST",
            token=self.token,
            body={"name": "aws-g5-spot", "provider": "aws-ec2", "idleShutdownMinutes": 20},
        )
        self.assertEqual(code, 200)
        tpl_id = created["template"]["id"]

        code2, boot = _http_json(
            f"{self.base_url}/cloud-burst/bootstrap-script",
            method="POST",
            token=self.token,
            body={"nodeName": "gpu-burst-01", "listenPort": 8765},
        )
        self.assertEqual(code2, 200)
        self.assertIn("sha256sum -c -", boot["script"])
        self.assertIn("export CF_CLUSTER_TOKEN=", boot["script"])
        self.assertNotIn("--token ", boot["script"])

        _http_json(f"{self.base_url}/cloud-burst/templates/{tpl_id}", method="DELETE", token=self.token)

    def test_03_cloud_idle_auto_shutdown_fires_stop_hook(self):
        mock_worker = _MockCloudWorker("cloud-idle-worker-1", "idle-gpu-vm", self.token).start()
        stop_marker = os.path.join(self.tmp_dir, "idle_stopped.txt")
        stop_cmd = (
            f'"{sys.executable}" -c '
            f'"import os; open(r\'{stop_marker}\', \'w\').write(os.environ.get(\'CF_HOOK_EVENT\', \'\'))"'
        )
        try:
            # Configure idleShutdownMinutes=0.02 (~1.2 seconds) so idle sweep fires fast in CI
            code, added = _http_json(
                f"{self.base_url}/cloud-nodes",
                method="POST",
                token=self.token,
                body={
                    "label": "idle-gpu-vm",
                    "wsUrl": f"ws://127.0.0.1:{mock_worker.port}",
                    "token": self.token,
                    "hooks": {
                        "provider": "custom",
                        "stopAction": "custom-stop",
                        "stopCmd": stop_cmd,
                        "idleShutdownMinutes": 0.02,
                    },
                },
            )
            self.assertEqual(code, 200, added)
            self.assertTrue(added["cloudNode"]["connected"])

            # Wait up to 6 seconds for idle monitor to fire stopCmd
            deadline = time.time() + 6.0
            while time.time() < deadline and not os.path.isfile(stop_marker):
                time.sleep(0.2)

            self.assertTrue(os.path.isfile(stop_marker), "Expected idle auto-stop hook to fire")
            with open(stop_marker, "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read().strip(), "idle_stop")
        finally:
            mock_worker.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
