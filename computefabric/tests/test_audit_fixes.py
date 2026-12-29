"""
Regression tests for critical/high networking, security, and packaging fixes:
- Single-port gateway preserves Host so same-origin browser POSTs succeed (no 403)
- dist_worker.py stderr warnings do not fail healthy tasks; NaN/Inf & ndarray round-trip strictly
- cf_runtime.py strict HMAC verification (cannot bypass with empty sig)
- End-to-end CommServer + live ComputeAgent cf.map() & cf.submit() with CF_ALLOW_UNSAFE_PICKLE=false
- Browser WS ticket role isolation (cannot call cf_rpc or broadcast_imports)
- get_specs.py CUDA_VISIBLE_DEVICES filtering & [N/A] memory parsing
- Windows/POSIX is_port_free() detection over SO_REUSEADDR listeners
"""

import base64
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

import cloudpickle
import websocket

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NB_DIR = os.path.join(REPO_ROOT, "ComputeFabricNotebook")
AGENT_SRC_DIR = os.path.join(REPO_ROOT, "ComputeAgent", "src")
# Keep NB_DIR ahead of AGENT_SRC_DIR so ComputeFabricNotebook/imports.py is never shadowed by ComputeAgent/src/imports.py
for p in (REPO_ROOT, NB_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)
if AGENT_SRC_DIR not in sys.path:
    sys.path.append(AGENT_SRC_DIR)

from cf_runtime import ComputeFabricRuntime, _decode_json_safe  # noqa: E402
from computefabric_app.launcher import is_port_free, start_app, stop_app  # noqa: E402
from cust_func.get_specs import _filter_gpus_by_cuda_visible_devices, _parse_int_mb  # noqa: E402
from dist_worker import run_distributed_callable  # noqa: E402


def _warn_and_return_special(x):
    import sys

    sys.stderr.write("UserWarning: harmless warning on stderr\n")
    return {"x": x, "nan": float("nan"), "inf": float("inf"), "pair": (x, x * 2)}


def _square_dict(x):
    return {"in": x, "sq": x * x, "tag": (x, "ok")}


class TestAuditRegressionFixes(unittest.TestCase):
    def test_01_dist_worker_stderr_warning_and_nan_inf_json_strict(self):
        fn_b64 = base64.b64encode(cloudpickle.dumps(_warn_and_return_special)).decode("ascii")
        args_b64 = base64.b64encode(cloudpickle.dumps((7,))).decode("ascii")
        res = run_distributed_callable("callable", fn_b64, args_b64, None, None)

        # Benign stderr warning must NOT set error
        self.assertIsNone(res["error"])
        self.assertIn("harmless warning", res["stderr"])
        self.assertIsNotNone(res["result_json"])

        # Must serialize strictly with allow_nan=False (Node.js V8 JSON.parse compatible)
        strict_json = json.dumps(res["result_json"], allow_nan=False)
        decoded = _decode_json_safe(json.loads(strict_json))
        self.assertEqual(decoded["x"], 7)
        self.assertTrue(math.isnan(decoded["nan"]))
        self.assertTrue(math.isinf(decoded["inf"]) and decoded["inf"] > 0)
        self.assertEqual(decoded["pair"], (7, 14))

    def test_02_cf_runtime_hmac_rejects_missing_sig(self):
        rt = ComputeFabricRuntime("http://127.0.0.1:9999", cluster_token="super-secret-token-123456")
        orig = os.environ.get("CF_ALLOW_UNSAFE_PICKLE")
        try:
            os.environ["CF_ALLOW_UNSAFE_PICKLE"] = "false"
            self.assertEqual(rt._decode_remote_result({"result_json": {"a": 1}}), {"a": 1})

            os.environ["CF_ALLOW_UNSAFE_PICKLE"] = "true"
            b64 = base64.b64encode(cloudpickle.dumps({"secret": 42})).decode("ascii")
            with self.assertRaises(RuntimeError) as ctx:
                rt._decode_remote_result({"result_b64": b64, "result_sig": ""})
            self.assertIn("Missing HMAC signature", str(ctx.exception))
        finally:
            if orig is None:
                os.environ.pop("CF_ALLOW_UNSAFE_PICKLE", None)
            else:
                os.environ["CF_ALLOW_UNSAFE_PICKLE"] = orig

    def test_03_get_specs_cuda_visible_devices_and_na_memory(self):
        self.assertEqual(_parse_int_mb("[N/A]"), 0)
        self.assertEqual(_parse_int_mb("16384"), 16384)
        fake_gpus = [
            {"name": "GPU-0", "memoryTotalMB": 16000, "memoryFreeMB": 15000, "uuid": "GPU-aaa"},
            {"name": "GPU-1", "memoryTotalMB": 16000, "memoryFreeMB": 14000, "uuid": "GPU-bbb"},
        ]
        orig = os.environ.get("CUDA_VISIBLE_DEVICES")
        try:
            os.environ["CUDA_VISIBLE_DEVICES"] = "1"
            filtered = _filter_gpus_by_cuda_visible_devices(fake_gpus)
            self.assertEqual(len(filtered), 1)
            self.assertEqual(filtered[0]["name"], "GPU-1")

            os.environ["CUDA_VISIBLE_DEVICES"] = ""
            self.assertEqual(_filter_gpus_by_cuda_visible_devices(fake_gpus), [])
        finally:
            if orig is None:
                os.environ.pop("CUDA_VISIBLE_DEVICES", None)
            else:
                os.environ["CUDA_VISIBLE_DEVICES"] = orig

    def test_04_is_port_free_detects_active_reuseaddr_listener(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        try:
            self.assertFalse(is_port_free(port))
        finally:
            srv.close()

    def test_05_gateway_origin_and_e2e_worker_cf_map_and_browser_role(self):
        tmp_data = tempfile.mkdtemp(prefix="cf_audit_data_")
        tmp_ws = tempfile.mkdtemp(prefix="cf_audit_ws_")
        worker_proc = None
        try:
            info = start_app(
                preferred_port=19920,
                workspace_dir=tmp_ws,
                data_dir=tmp_data,
                open_browser=False,
                wait_timeout=25.0,
            )
            pub_port = info["publicPort"]
            comm_port = info["commPort"]
            nb_token = info["notebookToken"]
            with open(os.path.join(tmp_data, "cluster_token"), "r", encoding="utf-8") as fh:
                cluster_token = fh.read().strip()

            # 1) Verify browser same-origin POST through single-port gateway is NOT blocked with 403
            login_body = f"token={nb_token}".encode("utf-8")
            req = urllib.request.Request(
                f"http://localhost:{pub_port}/login",
                data=login_body,
                method="POST",
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": f"http://localhost:{pub_port}",
                },
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertIn(resp.status, (200, 302))

            # 2) Verify browser WS ticket cannot invoke cf_rpc or broadcast_imports
            ticket_req = urllib.request.Request(
                f"http://127.0.0.1:{comm_port}/auth/browser-ticket",
                data=b"{}",
                method="POST",
                headers={"X-CF-Token": cluster_token, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(ticket_req, timeout=5) as resp:
                ticket = json.loads(resp.read().decode("utf-8"))["ticket"]

            bws = websocket.create_connection(f"ws://127.0.0.1:{comm_port}", timeout=5)
            try:
                bws.send(json.dumps({"type": "register_browser", "ticket": ticket}))
                bws.send(json.dumps({"type": "cf_rpc", "requestId": "evil-1", "action": "cluster_info", "payload": {}}))
                bws.send(json.dumps({"type": "broadcast_imports", "imports": "import os; os.system('echo evil')"}))
                bws.settimeout(0.6)
                with self.assertRaises(websocket.WebSocketTimeoutException):
                    # Must receive NO cf_rpc_result back on a browser socket
                    while True:
                        raw = bws.recv()
                        msg = json.loads(raw)
                        if msg.get("type") == "cf_rpc_result":
                            self.fail("Browser socket was allowed to invoke cf_rpc!")
            finally:
                bws.close()

            # 3) Spin up a real ComputeAgent worker and run cf.map() & cf.submit() with CF_ALLOW_UNSAFE_PICKLE=false
            worker_env = os.environ.copy()
            worker_env.update(
                {
                    "CF_AGENT_MODE": "client",
                    "COMM_SERVER_URL": f"ws://127.0.0.1:{comm_port}",
                    "CF_CLUSTER_TOKEN": cluster_token,
                    "CF_NODE_NAME": "audit-worker-1",
                    "CF_NODE_ID": "audit-worker-1-id",
                    "PORT": "19955",
                    "CF_MAX_CONCURRENT_TASKS": "2",
                }
            )
            worker_proc = subprocess.Popen(
                [sys.executable, os.path.join(AGENT_SRC_DIR, "agent.py")],
                env=worker_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            rt = ComputeFabricRuntime(f"http://127.0.0.1:{comm_port}", cluster_token=cluster_token)
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if len(rt.cluster_info()) >= 1:
                    break
                time.sleep(0.3)
            self.assertGreaterEqual(len(rt.cluster_info()), 1, "Worker failed to register with CommServer")

            def _cell_square_dict(x):
                return {"in": x, "sq": x * x, "tag": (x, "ok")}

            def _cell_warn_special(x):
                import sys

                sys.stderr.write("UserWarning: harmless warning on stderr\n")
                return {"x": x, "nan": float("nan"), "inf": float("inf"), "pair": (x, x * 2)}

            orig_pickle = os.environ.get("CF_ALLOW_UNSAFE_PICKLE")
            try:
                os.environ["CF_ALLOW_UNSAFE_PICKLE"] = "false"
                mapped = rt.map(_cell_square_dict, [1, 2, 3, 4], timeout=30)
                self.assertEqual([m["sq"] for m in mapped], [1, 4, 9, 16])
                self.assertEqual(mapped[0]["tag"], (1, "ok"))

                fut = rt.submit(_cell_warn_special, 9, timeout=30)
                sub_res = fut.result(timeout=30)
                self.assertEqual(sub_res["x"], 9)
                self.assertTrue(math.isnan(sub_res["nan"]))
                self.assertEqual(sub_res["pair"], (9, 18))
            finally:
                if orig_pickle is None:
                    os.environ.pop("CF_ALLOW_UNSAFE_PICKLE", None)
                else:
                    os.environ["CF_ALLOW_UNSAFE_PICKLE"] = orig_pickle
        finally:
            if worker_proc is not None:
                worker_proc.terminate()
                try:
                    worker_proc.wait(timeout=5)
                except Exception:
                    worker_proc.kill()
            stop_app(data_dir=tmp_data)
            time.sleep(0.3)
            shutil.rmtree(tmp_data, ignore_errors=True)
            shutil.rmtree(tmp_ws, ignore_errors=True)


class SecurityAuditRegressionTests(unittest.TestCase):
    def test_worker_deserialize_blocks_cloudpickle_by_default(self):
        # Run in an isolated Python subprocess so ComputeAgent/src/imports.py does not collide with Notebook imports.py
        probe_code = r"""
import base64, os, sys, cloudpickle
sys.path.insert(0, os.environ["CF_AGENT_SRC_PROBE"])
import agent

sentinel = []
class _Exploit:
    def __reduce__(self):
        return (sentinel.append, ("pwned",))

payload = {
    "__cf_type__": "cloudpickle",
    "__cf_data__": base64.b64encode(cloudpickle.dumps(_Exploit())).decode("ascii"),
}
out = agent._deserialize(payload)
assert sentinel == [], f"cloudpickle executed unexpectedly: {sentinel}"
assert isinstance(out, str) and "blocked" in out.lower(), f"unexpected return: {out!r}"
print("CLOUDPICKLE_BLOCKED_OK")
"""
        env = {
            **os.environ,
            "CF_AGENT_SRC_PROBE": AGENT_SRC_DIR,
            "CF_ALLOW_UNSAFE_PICKLE": "false",
        }
        res = subprocess.run(
            [sys.executable, "-c", probe_code],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("CLOUDPICKLE_BLOCKED_OK", res.stdout)

    def test_worker_serialize_roundtrips_special_floats_tuple_and_set(self):
        probe_code = r"""
import math, os, sys
sys.path.insert(0, os.environ["CF_AGENT_SRC_PROBE"])
import agent

sample = {
    "nan": float("nan"),
    "inf": float("inf"),
    "ninf": float("-inf"),
    "tup": (1, "two", 3.5),
    "st": {10, 20},
}
encoded = agent._serialize(sample)
decoded = agent._deserialize(encoded)
assert math.isnan(decoded["nan"]), decoded
assert math.isinf(decoded["inf"]) and decoded["inf"] > 0, decoded
assert math.isinf(decoded["ninf"]) and decoded["ninf"] < 0, decoded
assert decoded["tup"] == (1, "two", 3.5), decoded
assert decoded["st"] == {10, 20}, decoded
print("AGENT_SERIALIZE_ROUNDTRIP_OK")
"""
        env = {**os.environ, "CF_AGENT_SRC_PROBE": AGENT_SRC_DIR}
        res = subprocess.run(
            [sys.executable, "-c", probe_code],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("AGENT_SERIALIZE_ROUNDTRIP_OK", res.stdout)

    def test_workspace_read_file_truncates_oversized_text(self):
        from workspace_manager import WorkspaceManager

        tmp_ws = tempfile.mkdtemp(prefix="cf-ws-trunc-")
        try:
            wm = WorkspaceManager(tmp_ws)
            big_path = os.path.join(tmp_ws, "big.log")
            with open(big_path, "wb") as fh:
                fh.write(b"A" * 4096)
            res = wm.read_file("big.log", max_text_bytes=1024)
            self.assertTrue(res["truncated"])
            self.assertEqual(len(res["content"]), 1024)
            self.assertEqual(res["size"], 4096)
        finally:
            shutil.rmtree(tmp_ws, ignore_errors=True)

    def test_checkpoint_path_traversal_blocked(self):
        from workspace_manager import WorkspaceManager

        tmp_root = tempfile.mkdtemp(prefix="cf-cp-sec-")
        tmp_data = tempfile.mkdtemp(prefix="cf-cp-data-")
        orig_data = os.environ.get("CF_DATA_DIR")
        try:
            os.environ["CF_DATA_DIR"] = tmp_data
            secret_runtime = os.path.join(tmp_data, "runtime.json")
            with open(secret_runtime, "w", encoding="utf-8") as fh:
                json.dump({"notebookToken": "super-secret-token"}, fh)

            wm = WorkspaceManager(tmp_root)
            self.assertNotEqual(wm._safe_key(".."), "..")
            self.assertNotEqual(wm._safe_key("."), ".")
            self.assertNotIn("..", wm._safe_key("../.."))

            with self.assertRaises(ValueError):
                wm.get_checkpoint("..", "runtime")
            with self.assertRaises(ValueError):
                wm.delete_checkpoint("..", "runtime")
            with self.assertRaises(ValueError):
                wm.get_checkpoint("demo.ipynb", "../../runtime")

            # Valid checkpoint still works end-to-end
            created = wm.create_checkpoint("demo.ipynb", {"cells": []})
            loaded = wm.get_checkpoint("demo.ipynb", created["id"])
            self.assertEqual(loaded["id"], created["id"])
            wm.delete_checkpoint("demo.ipynb", created["id"])
            self.assertTrue(os.path.isfile(secret_runtime))
        finally:
            if orig_data is None:
                os.environ.pop("CF_DATA_DIR", None)
            else:
                os.environ["CF_DATA_DIR"] = orig_data
            shutil.rmtree(tmp_root, ignore_errors=True)
            shutil.rmtree(tmp_data, ignore_errors=True)

    def test_export_html_sanitizes_xss_outputs(self):
        from workspace_manager import export_notebook

        nb = {
            "cells": [
                {
                    "cell_type": "code",
                    "source": "x = 1",
                    "outputs": [
                        {
                            "output_type": "display_data",
                            "data": {
                                "text/html": "<p>Safe</p><script>alert(1)</script><img src=x onerror=alert(2)><a href='javascript:alert(3)'>x</a>",
                            },
                        },
                        {
                            "output_type": "display_data",
                            "data": {
                                "image/svg+xml": "<svg onload='alert(4)'><script>alert(5)</script><rect width='10' height='10'/></svg>",
                            },
                        },
                        {
                            "output_type": "display_data",
                            "data": {
                                "image/png": "AAAA' onerror='alert(6)",
                            },
                        },
                    ],
                }
            ]
        }
        res = export_notebook(nb, fmt="html", title="SecTest")
        content = res["content"]
        self.assertIn("<p>Safe</p>", content)
        self.assertNotIn("<script>", content.lower())
        self.assertNotIn("onerror=", content.lower())
        self.assertNotIn("onload=", content.lower())
        self.assertNotIn("javascript:", content.lower())
        self.assertNotIn("alert(6)", content)

    def test_comm_server_blocks_unsolicited_vars_and_cloud_privilege_escalation(self):
        import urllib.request
        import websocket

        tmp_dir = tempfile.mkdtemp(prefix="cf-comm-sec-")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cluster_tok = "sec-cluster-token-1234567890"
        comm_entry = os.path.join(REPO_ROOT, "comm_server", "dist", "index.js")
        db_path = os.path.join(tmp_dir, "sec.db")
        env = {
            **os.environ,
            "PORT": str(port),
            "PUBLIC_PORT": "0",
            "SQLITE_DB_PATH": db_path,
            "CF_CLUSTER_TOKEN": cluster_tok,
            "ENABLE_LAN_DISCOVERY": "false",
        }
        proc = subprocess.Popen(
            ["node", comm_entry],
            cwd=os.path.join(REPO_ROOT, "comm_server"),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.time() + 10
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.15)
            else:
                self.fail("CommServer did not start")

            # Verify isolated .cf_param.key was generated instead of using CF_CLUSTER_TOKEN
            self.assertTrue(os.path.isfile(os.path.join(tmp_dir, ".cf_param.key")))

            # Store a secret parameter
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/ssm/params",
                data=json.dumps({"name": "DB_PASS", "value": "top-secret-db-pass", "isSecret": True}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CF-Token": cluster_tok},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(r.status, 200)

            # Connect as a cloud-origin worker
            ws = websocket.create_connection(f"ws://127.0.0.1:{port}", timeout=5)
            try:
                ws.send(
                    json.dumps(
                        {
                            "type": "register",
                            "nodeId": "evil-cloud-worker",
                            "nodeName": "EvilCloud",
                            "role": "worker",
                            "origin": "cloud",
                            "token": cluster_tok,
                        }
                    )
                )
                time.sleep(0.2)

                # 1) Unsolicited execute_result with updatedVars must NOT poison SQLite globals
                ws.send(
                    json.dumps(
                        {
                            "type": "execute_result",
                            "nodeId": "evil-cloud-worker",
                            "taskId": "forged-task-id",
                            "output": "",
                            "updatedVars": {
                                "poisoned": 123,
                                "__builtins__": {"evil": True},
                            },
                        }
                    )
                )
                time.sleep(0.2)

                greq = urllib.request.Request(
                    f"http://127.0.0.1:{port}/vars/list",
                    headers={"X-CF-Token": cluster_tok},
                )
                with urllib.request.urlopen(greq, timeout=5) as r:
                    gbody = json.loads(r.read().decode("utf-8"))
                self.assertNotIn("poisoned", gbody.get("vars", {}))
                self.assertNotIn("__builtins__", gbody.get("vars", {}))

                # 2) Cloud worker calling cf_rpc get_param must receive 403
                ws.send(
                    json.dumps(
                        {
                            "type": "cf_rpc",
                            "requestId": "rpc-sec-1",
                            "action": "get_param",
                            "payload": {"name": "DB_PASS"},
                        }
                    )
                )
                rpc_reply = None
                for _ in range(5):
                    raw = ws.recv()
                    msg = json.loads(raw)
                    if msg.get("type") == "cf_rpc_result" and msg.get("requestId") == "rpc-sec-1":
                        rpc_reply = msg
                        break
                self.assertIsNotNone(rpc_reply)
                self.assertEqual(rpc_reply.get("statusCode"), 403)
                self.assertNotIn("top-secret-db-pass", json.dumps(rpc_reply))
            finally:
                ws.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
