"""Phase 4 tests: Tamper-Evident Audit Log, Tag-Scoped Secrets, Multi-User RBAC, and TLS config."""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

import websocket

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NB_DIR = os.path.join(REPO_ROOT, "ComputeFabricNotebook")
if NB_DIR not in sys.path:
    sys.path.insert(0, NB_DIR)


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
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


class TestEnterpriseSecurityControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="cf-p4-sec-")
        cls.comm_port = _free_port()
        cls.token = "phase4-enterprise-token-123456"
        cls.base_url = f"http://127.0.0.1:{cls.comm_port}"
        cls.db_path = os.path.join(cls.tmp_dir, "p4.db")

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
                c, _ = _http_json(f"{cls.base_url}/health")
                if c == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("CommServer did not start")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "comm_proc", None):
            cls.comm_proc.terminate()
            try:
                cls.comm_proc.wait(timeout=5)
            except Exception:
                cls.comm_proc.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _rpc_get_param(self, ws, req_id: str, name: str):
        ws.send(
            json.dumps(
                {
                    "type": "cf_rpc",
                    "requestId": req_id,
                    "action": "get_param",
                    "payload": {"name": name},
                }
            )
        )
        for _ in range(10):
            msg = json.loads(ws.recv())
            if msg.get("type") == "cf_rpc_result" and msg.get("requestId") == req_id:
                return msg
        raise TimeoutError("No cf_rpc_result received")

    def test_01_scoped_secrets_enforce_head_only_tag_and_node_policies(self):
        # Create 3 differently scoped secrets
        for name, val, scope in [
            ("HEAD_MASTER_KEY", "head-only-secret", "head-only"),
            ("GPU_HF_TOKEN", "hf_prod_secret", "tag:prod-gpu"),
            ("NODE_SPECIFIC_KEY", "node-specific-val", "node:worker-scoped-1"),
        ]:
            code, _ = _http_json(
                f"{self.base_url}/ssm/params",
                method="POST",
                token=self.token,
                body={"name": name, "value": val, "isSecret": True, "scope": scope},
            )
            self.assertEqual(code, 200)

        ws = websocket.create_connection(f"ws://127.0.0.1:{self.comm_port}", timeout=5)
        try:
            ws.send(
                json.dumps(
                    {
                        "type": "register",
                        "nodeId": "worker-scoped-1",
                        "nodeName": "ScopedWorker",
                        "role": "worker",
                        "origin": "cloud",
                        "token": self.token,
                    }
                )
            )
            time.sleep(0.2)

            # 1) head-only must ALWAYS be denied (403)
            r1 = self._rpc_get_param(ws, "rpc-1", "HEAD_MASTER_KEY")
            self.assertEqual(r1["statusCode"], 403)

            # 2) tag:prod-gpu denied BEFORE worker has tag
            r2 = self._rpc_get_param(ws, "rpc-2", "GPU_HF_TOKEN")
            self.assertEqual(r2["statusCode"], 403)

            # 3) node:worker-scoped-1 allowed for matching node (even for cloud origin!)
            r3 = self._rpc_get_param(ws, "rpc-3", "NODE_SPECIFIC_KEY")
            self.assertEqual(r3["statusCode"], 200)
            self.assertEqual(r3["body"]["value"], "node-specific-val")

            # Assign tag 'prod-gpu' to worker-scoped-1 -> now tag:prod-gpu is allowed!
            c_tag, _ = _http_json(
                f"{self.base_url}/ssm/nodes/worker-scoped-1/tags",
                method="POST",
                token=self.token,
                body={"tags": ["prod-gpu"]},
            )
            self.assertEqual(c_tag, 200)

            r4 = self._rpc_get_param(ws, "rpc-4", "GPU_HF_TOKEN")
            self.assertEqual(r4["statusCode"], 200)
            self.assertEqual(r4["body"]["value"], "hf_prod_secret")
        finally:
            ws.close()

    def test_02_tamper_evident_audit_chain_detects_sql_modification(self):
        code, ver = _http_json(f"{self.base_url}/audit/verify", token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(ver["valid"])
        self.assertGreaterEqual(ver["checked"], 4)

        # Verify SIEM JSONL export
        req = urllib.request.Request(
            f"{self.base_url}/audit/export.jsonl",
            headers={"X-CF-Token": self.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            lines = [ln for ln in resp.read().decode("utf-8").splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 4)
        first = json.loads(lines[0])
        self.assertIn("entryHash", first)

        # Directly tamper with row #1 in SQLite and prove /audit/verify catches it!
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE audit_events SET outcome = 'forged' WHERE seq = 1")
            conn.commit()
        finally:
            conn.close()

        code2, ver2 = _http_json(f"{self.base_url}/audit/verify", token=self.token)
        self.assertEqual(code2, 409)
        self.assertFalse(ver2["valid"])
        self.assertEqual(ver2["brokenAtSeq"], 1)

    def test_03_notebook_multi_user_rbac_enforces_viewer_and_developer_roles(self):
        import main as nb_main

        orig_dev = os.environ.get("CF_DEVELOPER_TOKENS")
        orig_view = os.environ.get("CF_VIEWER_TOKENS")
        try:
            os.environ["CF_DEVELOPER_TOKENS"] = "dev-tok-123"
            os.environ["CF_VIEWER_TOKENS"] = "view-tok-456"
            client = nb_main.app.test_client()

            # Viewer whoami succeeds
            r_who = client.get("/api/auth/whoami", headers={"X-CF-Notebook-Token": "view-tok-456"})
            self.assertEqual(r_who.status_code, 200)
            self.assertEqual(r_who.get_json()["role"], "viewer")

            # Viewer blocked from /api/execute and /api/terminal/exec
            r_exec = client.post(
                "/api/execute",
                json={"code": "print(1)"},
                headers={"X-CF-Notebook-Token": "view-tok-456"},
            )
            self.assertEqual(r_exec.status_code, 403)

            r_term = client.post(
                "/api/terminal/exec",
                json={"command": "echo hi"},
                headers={"X-CF-Notebook-Token": "view-tok-456"},
            )
            self.assertEqual(r_term.status_code, 403)

            # Developer blocked from admin-only /api/ssm/command and /api/app/shutdown
            r_ssm = client.post(
                "/api/ssm/command",
                json={"command": "echo hi"},
                headers={"X-CF-Notebook-Token": "dev-tok-123"},
            )
            self.assertEqual(r_ssm.status_code, 403)

            r_shut = client.post("/api/app/shutdown", headers={"X-CF-Notebook-Token": "dev-tok-123"})
            self.assertEqual(r_shut.status_code, 403)

            # Developer whoami returns developer
            r_dev_who = client.get("/api/auth/whoami", headers={"X-CF-Notebook-Token": "dev-tok-123"})
            self.assertEqual(r_dev_who.status_code, 200)
            self.assertEqual(r_dev_who.get_json()["role"], "developer")

            # Developer must be blocked from decrypting secrets, reading audit logs, or mutating cloud burst/parameters
            self.assertEqual(
                client.get("/api/ssm/params/value?name=FOO", headers={"X-CF-Notebook-Token": "dev-tok-123"}).status_code,
                403,
            )
            self.assertEqual(
                client.get("/api/ssm/params/FOO/value", headers={"X-CF-Notebook-Token": "dev-tok-123"}).status_code,
                403,
            )
            self.assertEqual(
                client.get("/api/audit/events", headers={"X-CF-Notebook-Token": "dev-tok-123"}).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    "/api/ssm/params",
                    json={"name": "P1", "value": "v"},
                    headers={"X-CF-Notebook-Token": "dev-tok-123"},
                ).status_code,
                403,
            )

            # Viewer must be blocked from SSM params and audit logs
            self.assertEqual(
                client.get("/api/ssm/params", headers={"X-CF-Notebook-Token": "view-tok-456"}).status_code,
                403,
            )
            self.assertEqual(
                client.get("/api/audit/verify", headers={"X-CF-Notebook-Token": "view-tok-456"}).status_code,
                403,
            )

            # URL query-token login (`/?token=<dev_token>`) must set session cookie for developer/viewer roles
            r_login = client.get("/?token=dev-tok-123")
            self.assertEqual(r_login.status_code, 302)
            r_cookie_who = client.get("/api/auth/whoami")
            self.assertEqual(r_cookie_who.status_code, 200)
            self.assertEqual(r_cookie_who.get_json()["role"], "developer")
        finally:
            if orig_dev is None:
                os.environ.pop("CF_DEVELOPER_TOKENS", None)
            else:
                os.environ["CF_DEVELOPER_TOKENS"] = orig_dev
            if orig_view is None:
                os.environ.pop("CF_VIEWER_TOKENS", None)
            else:
                os.environ["CF_VIEWER_TOKENS"] = orig_view

    def test_04_tls_helper_san_format_supports_ipv4_ipv6_and_dns(self):
        agent_src = os.path.join(REPO_ROOT, "ComputeAgent", "src")
        if agent_src not in sys.path:
            sys.path.insert(0, agent_src)
        import tls_helper

        self.assertEqual(tls_helper._format_san("127.0.0.1"), "IP:127.0.0.1")
        self.assertEqual(tls_helper._format_san("::1"), "IP:::1")
        self.assertEqual(tls_helper._format_san("2001:db8::1"), "IP:2001:db8::1")
        self.assertEqual(tls_helper._format_san("head.example.internal"), "DNS:head.example.internal")


if __name__ == "__main__":
    unittest.main(verbosity=2)
