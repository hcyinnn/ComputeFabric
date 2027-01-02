"""Phase 1 tests: Built-in Experiment Tracking & Checkpointed Fault-Tolerant cf.map()."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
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


class TestExperimentsAndCheckpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="cf-exp-test-")
        cls.comm_port = _free_port()
        cls.worker_http_port = _free_port()
        cls.token = "exp-checkpoint-test-token-123456"
        cls.base_url = f"http://127.0.0.1:{cls.comm_port}"
        cls.db_path = os.path.join(cls.tmp_dir, "exp.db")

        comm_entry = os.path.join(REPO_ROOT, "comm_server", "dist", "index.js")
        comm_env = {
            **os.environ,
            "PORT": str(cls.comm_port),
            "PUBLIC_PORT": "0",
            "SQLITE_DB_PATH": cls.db_path,
            "CF_CLUSTER_TOKEN": cls.token,
            "ENABLE_LAN_DISCOVERY": "false",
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
                with urllib.request.urlopen(f"{cls.base_url}/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("CommServer failed to start")

        worker_env = {
            **os.environ,
            "COMM_SERVER_URL": f"ws://127.0.0.1:{cls.comm_port}",
            "CF_CLUSTER_TOKEN": cls.token,
            "CF_NODE_NAME": "exp-worker-1",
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
        if not cls.rt.cluster_info():
            raise RuntimeError("Worker failed to register with CommServer")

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

    def test_01_head_experiment_tracking_lifecycle_and_export(self):
        with self.rt.start_run(experiment="resnet-sweep", name="lr-1e-3", params={"lr": 0.001}) as run:
            run.log_params({"batch_size": 32})
            run.log_metric("val_loss", 0.45, step=1)
            run.log_metrics({"val_loss": 0.21, "val_acc": 0.92}, step=2)
            run_id = run.run_id

        exps = self.rt.list_experiments()
        self.assertTrue(any(e["name"] == "resnet-sweep" and e["runCount"] >= 1 for e in exps))

        runs = self.rt.list_runs(experiment="resnet-sweep")
        rec = next(r for r in runs if r["id"] == run_id)
        self.assertEqual(rec["status"], "finished")
        self.assertEqual(rec["params"]["lr"], 0.001)
        self.assertEqual(rec["params"]["batch_size"], 32)
        self.assertAlmostEqual(rec["metrics"]["val_loss"], 0.21, places=5)
        self.assertAlmostEqual(rec["metrics"]["val_acc"], 0.92, places=5)
        self.assertEqual(len(rec["metricHistory"]["val_loss"]), 2)

        # Verify CSV export
        req = urllib.request.Request(
            f"{self.base_url}/experiments/resnet-sweep/export?format=csv",
            headers={"X-CF-Token": self.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            csv_body = resp.read().decode("utf-8")
        self.assertIn("param.lr", csv_body)
        self.assertIn("metric.val_acc", csv_body)
        self.assertIn("lr-1e-3", csv_body)

    def test_02_worker_remote_experiment_logging_via_rpc(self):
        def _train_on_worker(lr):
            with cf.start_run(experiment="worker-exp", name=f"w-lr-{lr}", params={"lr": lr}) as r:
                r.log_param("optimizer", "adamw")
                r.log_metric("loss", lr * 10.0, step=1)
                r.log_artifact(b"remote-model-weights-v1", name="worker_weights.pt")
                return r.run_id

        run_id = self.rt.submit(_train_on_worker, 0.02, timeout=20).result(timeout=25)
        runs = self.rt.list_runs(experiment="worker-exp")
        rec = next(r for r in runs if r["id"] == run_id)
        self.assertEqual(rec["status"], "finished")
        self.assertEqual(rec["params"].get("optimizer"), "adamw")
        self.assertAlmostEqual(rec["metrics"]["loss"], 0.2, places=5)
        self.assertNotEqual(rec["nodeId"], "head")
        artifacts = rec.get("artifacts") or []
        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0]["name"], "worker_weights.pt")
        self.assertEqual(self.rt.get_blob(artifacts[0]["sha256"], as_bytes=True), b"remote-model-weights-v1")

    def test_03_checkpointed_cf_map_resumes_completed_shards(self):
        # First call persists shards under checkpoint_id="sweep-ckpt-1"
        def _cube(x):
            return x * x * x

        cp_id = "sweep-ckpt-1"
        res1 = self.rt.map(_cube, [1, 2, 3, 4], chunk_size=1, checkpoint_id=cp_id, resume=True, timeout=20)
        self.assertEqual(res1, [1, 8, 27, 64])

        # Verify batch checkpoint exists in SQLite via REST API
        req = urllib.request.Request(
            f"{self.base_url}/batches/{cp_id}",
            headers={"X-CF-Token": self.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            bdata = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(bdata["batch"]["status"], "completed")
        self.assertEqual(bdata["batch"]["completedItems"], 4)

        # Second call with a DIFFERENT function that would raise if executed proves
        # all 4 shards are served directly from the persisted checkpoint!
        def _must_not_run(x):
            raise RuntimeError("Shard should have been served from checkpoint!")

        res2 = self.rt.map(_must_not_run, [1, 2, 3, 4], chunk_size=1, checkpoint_id=cp_id, resume=True, timeout=20)
        self.assertEqual(res2, [1, 8, 27, 64])

    def test_04_runs_filter_by_status_search_tag_and_offset(self):
        with self.rt.start_run(experiment="filter-exp", name="alpha-run", params={"arch": "vit"}, tags={"env": "prod"}):
            pass
        with self.rt.start_run(experiment="filter-exp", name="beta-run", params={"arch": "cnn"}, tags={"env": "staging"}):
            pass
        req = urllib.request.Request(
            f"{self.base_url}/runs?experiment=filter-exp&status=finished&tag=env:prod&search=vit",
            headers={"X-CF-Token": self.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        runs = data.get("runs") or []
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["name"], "alpha-run")

        req_page = urllib.request.Request(
            f"{self.base_url}/runs?experiment=filter-exp&limit=1&offset=1",
            headers={"X-CF-Token": self.token},
        )
        with urllib.request.urlopen(req_page, timeout=5) as resp:
            page_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(len(page_data.get("runs") or []), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
