"""Phase 2 tests: Content-Addressed Blob Store, Sharded Parquet/Data Map, and cf.torchrun()."""

import hashlib
import json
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


class TestBlobsParquetAndTorchrun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="cf-p2-test-")
        cls.comm_port = _free_port()
        cls.worker_http_port = _free_port()
        cls.token = "phase2-blob-torchrun-token-123456"
        cls.base_url = f"http://127.0.0.1:{cls.comm_port}"
        cls.db_path = os.path.join(cls.tmp_dir, "p2.db")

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
            "CF_NODE_NAME": "p2-worker-1",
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
            raise RuntimeError("Worker failed to register")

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

    def test_01_blob_put_get_integrity_and_artifact_attach(self):
        payload = b"ComputeFabric binary weights " * 2048
        expected_sha = hashlib.sha256(payload).hexdigest()

        ref = self.rt.put_blob(payload, name="weights.bin")
        self.assertEqual(ref["sha256"], expected_sha)
        self.assertEqual(ref["sizeBytes"], len(payload))

        fetched = self.rt.get_blob(ref, as_bytes=True)
        self.assertEqual(fetched, payload)

        # Reject mismatched SHA-256 on PUT /blobs/:sha256
        wrong_sha = "0" * 64
        req = urllib.request.Request(
            f"{self.base_url}/blobs/{wrong_sha}",
            data=b"tampered",
            headers={"X-CF-Token": self.token, "Content-Type": "application/octet-stream"},
            method="PUT",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

        # Attach blob as experiment run artifact
        with self.rt.start_run(experiment="artifact-exp", name="art-1") as run:
            art = run.log_artifact(payload, name="model.pt")
            self.assertEqual(art["sha256"], expected_sha)
            run_id = run.run_id

        runs = self.rt.list_runs(experiment="artifact-exp")
        rec = next(r for r in runs if r["id"] == run_id)
        self.assertEqual(len(rec["artifacts"]), 1)
        self.assertEqual(rec["artifacts"][0]["name"], "model.pt")

    def test_02_worker_blob_roundtrip_and_map_parquet(self):
        # Create 3 tiny data shard files (JSON/CSV-like payload with .parquet extension for zero-optional-dep CI)
        shard_dir = os.path.join(self.tmp_dir, "shards")
        os.makedirs(shard_dir, exist_ok=True)
        for i in range(3):
            with open(os.path.join(shard_dir, f"part-{i}.parquet"), "wb") as fh:
                fh.write(json.dumps({"part": i, "rows": [i + 1, i + 2, i + 3]}).encode("utf-8"))

        def _sum_shard(local_path):
            import json as _json

            with open(local_path, "r", encoding="utf-8") as fh:
                obj = _json.load(fh)
            return {"part": obj["part"], "total": sum(obj["rows"])}

        res = self.rt.map_parquet(shard_dir, _sum_shard, checkpoint_id="pq-ckpt-1", timeout=25)
        self.assertEqual([r["total"] for r in res], [6, 9, 12])

        # Verify uploading a .json file via put_blob (Content-Type: application/json) streams intact without hanging
        json_file = os.path.join(self.tmp_dir, "metrics_config.json")
        json_payload = json.dumps({"lr": 0.001, "epochs": 25}).encode("utf-8")
        with open(json_file, "wb") as fh:
            fh.write(json_payload)
        meta_json = self.rt.put_blob(json_file)
        self.assertEqual(meta_json["sha256"], hashlib.sha256(json_payload).hexdigest())
        json_downloaded = self.rt.get_blob(meta_json["sha256"])
        with open(json_downloaded, "rb") as fh:
            self.assertEqual(fh.read(), json_payload)

        # Verify map_parquet local fallback (0 online workers) runs cleanly without NameError
        orig_cluster_info = self.rt.cluster_info
        try:
            self.rt.cluster_info = lambda: []
            local_res = self.rt.map_parquet(shard_dir, _sum_shard, timeout=25)
            self.assertEqual([r["total"] for r in local_res], [6, 9, 12])
        finally:
            self.rt.cluster_info = orig_cluster_info

    def test_03_torchrun_coordinator_sets_distributed_rank_env(self):
        script = """
import json, os
print(json.dumps({
    "master_addr": os.environ.get("MASTER_ADDR"),
    "master_port": os.environ.get("MASTER_PORT"),
    "nnodes": int(os.environ.get("NNODES", "0")),
    "node_rank": int(os.environ.get("NODE_RANK", "-1")),
    "world_size": int(os.environ.get("WORLD_SIZE", "0")),
    "rank": int(os.environ.get("RANK", "-1")),
    "custom": os.environ.get("MY_LR"),
}))
"""
        out = self.rt.torchrun(
            script,
            nodes="@all",
            nproc_per_node=1,
            master_port=29511,
            env={"MY_LR": "0.003"},
            timeout=30,
        )
        self.assertEqual(out["status"], "success")
        self.assertEqual(out["worldSize"], 1)
        self.assertEqual(out["masterPort"], 29511)
        rank0 = out["results"][0]
        self.assertTrue(rank0["ok"])
        parsed = json.loads(rank0["stdout"].strip())
        self.assertEqual(parsed["master_port"], "29511")
        self.assertEqual(parsed["nnodes"], 1)
        self.assertEqual(parsed["node_rank"], 0)
        self.assertEqual(parsed["world_size"], 1)
        self.assertEqual(parsed["rank"], 0)
        self.assertEqual(parsed["custom"], "0.003")


if __name__ == "__main__":
    unittest.main(verbosity=2)
