"""
Lifecycle tests for computefabric_app local desktop launcher:
- Collision-free port selection & automatic fallback when preferred port is occupied
- Cold start of CommServer + Notebook Engine without Docker
- Single-instance reuse on second start call
- Graceful shutdown releasing all processes and ports
"""

import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from computefabric_app.launcher import (  # noqa: E402
    _build_runtime_path,
    _resolve_node_executable,
    _seed_starter_examples,
    check_health,
    find_chrome_executable,
    get_repo_root,
    get_running_instance,
    pick_free_port,
    start_app,
    stop_app,
)


class TestComputeFabricAppLauncher(unittest.TestCase):
    def setUp(self):
        self.tmp_data = tempfile.mkdtemp(prefix="cf_app_data_")
        self.tmp_ws = tempfile.mkdtemp(prefix="cf_app_ws_")

    def tearDown(self):
        stop_app(data_dir=self.tmp_data)
        time.sleep(0.3)
        shutil.rmtree(self.tmp_data, ignore_errors=True)
        shutil.rmtree(self.tmp_ws, ignore_errors=True)

    def test_01_pick_free_port_skips_occupied(self):
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:
            picked = pick_free_port(busy_port)
            self.assertNotEqual(picked, busy_port)
            self.assertGreater(picked, busy_port)
        finally:
            blocker.close()

    def test_02_start_reuse_health_and_clean_stop(self):
        # Use a dedicated test port block away from 8000 and 18780
        preferred = 19780
        info = start_app(
            preferred_port=preferred,
            workspace_dir=self.tmp_ws,
            data_dir=self.tmp_data,
            open_browser=False,
            wait_timeout=25.0,
        )
        self.assertFalse(info["reused"])
        self.assertGreaterEqual(info["publicPort"], preferred)
        self.assertNotIn(info["publicPort"], (8000, 8080, 3000, 5000, 8888))
        self.assertTrue(check_health(info["publicPort"]))

        # Verify login page is served at / and API is protected without session token
        with urllib.request.urlopen(f"http://127.0.0.1:{info['publicPort']}/", timeout=5) as resp:
            html = resp.read().decode("utf-8", errors="replace")
            self.assertEqual(resp.status, 200)
            self.assertIn("ComputeFabric", html)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{info['publicPort']}/api/available", timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        # Verify persisted random cluster_token is strong and non-default
        tok_file = os.path.join(self.tmp_data, "cluster_token")
        self.assertTrue(os.path.isfile(tok_file))
        with open(tok_file, "r", encoding="utf-8") as fh:
            gen_tok = fh.read().strip()
        self.assertGreaterEqual(len(gen_tok), 32)
        self.assertNotEqual(gen_tok, "computefabric-lan-secret")

        # Second start call must reuse the existing instance instead of spawning duplicates
        info2 = start_app(
            preferred_port=preferred,
            workspace_dir=self.tmp_ws,
            data_dir=self.tmp_data,
            open_browser=False,
        )
        self.assertTrue(info2["reused"])
        self.assertEqual(info2["notebookPid"], info["notebookPid"])
        self.assertEqual(info2["commPid"], info["commPid"])

        # Stop cleanly and verify health endpoint goes down
        stopped = stop_app(data_dir=self.tmp_data)
        self.assertTrue(stopped["stopped"])
        time.sleep(0.4)
        self.assertFalse(check_health(info["publicPort"], timeout=0.6))
        self.assertIsNone(get_running_instance(data_dir=self.tmp_data))

    def test_03_chrome_detection_runs_safely(self):
        chrome = find_chrome_executable()
        # May be None on headless CI, or valid file path on desktop
        if chrome is not None:
            self.assertTrue(os.path.isfile(chrome))

    def test_04_bundled_runtime_resolution(self):
        fake_root = tempfile.mkdtemp(prefix="cf_bundle_test_")
        orig_app_home = os.environ.get("CF_APP_HOME")
        orig_node_bin = os.environ.get("CF_NODE_BIN")
        try:
            app_dir = os.path.join(fake_root, "app")
            os.makedirs(os.path.join(app_dir, "ComputeFabricNotebook"), exist_ok=True)
            os.makedirs(os.path.join(app_dir, "examples"), exist_ok=True)
            with open(os.path.join(app_dir, "examples", "demo.ipynb"), "w", encoding="utf-8") as fh:
                fh.write("{}\n")

            if os.name == "nt":
                bundled_node = os.path.join(fake_root, "runtime", "node", "node.exe")
            else:
                bundled_node = os.path.join(fake_root, "runtime", "node", "bin", "node")
            os.makedirs(os.path.dirname(bundled_node), exist_ok=True)
            with open(bundled_node, "wb") as fh:
                fh.write(b"fake-node")

            os.environ["CF_APP_HOME"] = app_dir
            os.environ.pop("CF_NODE_BIN", None)
            self.assertEqual(get_repo_root(), os.path.realpath(app_dir))
            self.assertEqual(_resolve_node_executable(app_dir), os.path.realpath(bundled_node))

            rpath = _build_runtime_path(sys.executable, bundled_node, app_dir)
            self.assertIn(os.path.dirname(os.path.realpath(bundled_node)), rpath.split(os.pathsep))

            # Seeding populates an empty workspace once, and never overwrites a non-empty workspace
            empty_ws = tempfile.mkdtemp(prefix="cf_seed_ws_")
            try:
                _seed_starter_examples(app_dir, empty_ws)
                self.assertTrue(os.path.isfile(os.path.join(empty_ws, "examples", "demo.ipynb")))
            finally:
                shutil.rmtree(empty_ws, ignore_errors=True)
        finally:
            if orig_app_home is None:
                os.environ.pop("CF_APP_HOME", None)
            else:
                os.environ["CF_APP_HOME"] = orig_app_home
            if orig_node_bin is None:
                os.environ.pop("CF_NODE_BIN", None)
            else:
                os.environ["CF_NODE_BIN"] = orig_node_bin
            shutil.rmtree(fake_root, ignore_errors=True)

    def test_05_clean_startup_variables_same_origin_cell_run_and_stale_restart(self):
        import json
        import sqlite3

        # Pre-seed SQLite DB with stale variables (including cloudpickle) + persistent parameter
        db_path = os.path.join(self.tmp_data, "computefabric.db")
        conn = sqlite3.connect(db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS globals (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS global_imports (
                    statement TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS parameters (
                    name TEXT PRIMARY KEY,
                    value_stored TEXT NOT NULL,
                    is_secret INTEGER NOT NULL DEFAULT 0,
                    scope TEXT NOT NULL DEFAULT 'global',
                    description TEXT DEFAULT '',
                    updated_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO globals (key, value, updated_at) VALUES (?, ?, ?)",
                ("stale_var", '{"__cf_type__":"cloudpickle","__cf_data__":"gAWVBQAAAAAAAACMA2JhZJQ."}', 1000),
            )
            conn.execute(
                "INSERT INTO globals (key, value, updated_at) VALUES (?, ?, ?)",
                ("old_num", "99999", 1000),
            )
            conn.execute(
                "INSERT INTO global_imports (statement, created_at) VALUES (?, ?)",
                ("import math", 1000),
            )
            conn.execute(
                "INSERT INTO parameters (name, value_stored, is_secret, scope, description, updated_at) VALUES (?, ?, 0, 'global', '', 1000)",
                ("KEEP_ME", "persisted-value"),
            )
            conn.commit()
        finally:
            conn.close()

        preferred = 19820
        info = start_app(
            preferred_port=preferred,
            workspace_dir=self.tmp_ws,
            data_dir=self.tmp_data,
            open_browser=False,
            wait_timeout=25.0,
        )
        self.assertFalse(info["reused"])
        pub_port = info["publicPort"]
        nb_token = info["notebookToken"]
        origin = f"http://localhost:{pub_port}"

        # Allow notebook WS registration to complete
        time.sleep(0.5)

        # 1) Fresh startup must have ZERO stale/random variables in Variables & Debug
        var_req = urllib.request.Request(
            f"http://localhost:{pub_port}/api/variables?sessionId=default",
            headers={"X-CF-Notebook-Token": nb_token, "Origin": origin},
        )
        with urllib.request.urlopen(var_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            vdata = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(vdata.get("variables"), [], f"Unexpected stale variables on boot: {vdata}")

        # 2) Creating a new notebook session and running a cell via gateway with Origin header must succeed (no 403)
        sess_req = urllib.request.Request(
            f"http://localhost:{pub_port}/api/sessions",
            data=json.dumps({"name": "Fresh.ipynb", "kernelName": "python3"}).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-CF-Notebook-Token": nb_token,
                "Origin": origin,
            },
        )
        with urllib.request.urlopen(sess_req, timeout=5) as resp:
            self.assertEqual(resp.status, 201)
            sid = json.loads(resp.read().decode("utf-8"))["session"]["sessionId"]

        exec_req = urllib.request.Request(
            f"http://localhost:{pub_port}/api/execute",
            data=json.dumps({"code": "val = 6 * 7\nprint(val)", "sessionId": sid}).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-CF-Notebook-Token": nb_token,
                "Origin": origin,
            },
        )
        with urllib.request.urlopen(exec_req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            edata = json.loads(resp.read().decode("utf-8"))
        self.assertIsNone(edata.get("error"))
        self.assertEqual(edata.get("output", "").strip(), "42")

        # 3) Persistent SSM parameters in SQLite must survive ephemeral session cleanup
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute("SELECT value_stored FROM parameters WHERE name = 'KEEP_ME'").fetchone()
            self.assertEqual(row[0], "persisted-value")
        finally:
            conn.close()

        # 4) Stale codeFingerprint in runtime.json must trigger a clean restart instead of reusing outdated server
        rt_file = os.path.join(self.tmp_data, "runtime.json")
        with open(rt_file, "r", encoding="utf-8") as fh:
            rt = json.load(fh)
        rt["codeFingerprint"] = "outdated-fingerprint-000"
        with open(rt_file, "w", encoding="utf-8") as fh:
            json.dump(rt, fh)

        info_restarted = start_app(
            preferred_port=preferred,
            workspace_dir=self.tmp_ws,
            data_dir=self.tmp_data,
            open_browser=False,
            wait_timeout=25.0,
        )
        self.assertFalse(info_restarted["reused"])
        self.assertNotEqual(info_restarted["notebookPid"], info["notebookPid"])
        self.assertNotEqual(info_restarted["commPid"], info["commPid"])

    def test_06_cli_status_redacts_token_and_logs_subcommand(self):
        import contextlib
        import io
        import json

        from computefabric_app.launcher import main as launcher_main

        orig_data = os.environ.get("CF_DATA_DIR")
        try:
            os.environ["CF_DATA_DIR"] = self.tmp_data
            info = start_app(
                preferred_port=19860,
                workspace_dir=self.tmp_ws,
                data_dir=self.tmp_data,
                open_browser=False,
                wait_timeout=25.0,
            )
            real_tok = info["notebookToken"]

            # Default `status` redacts notebookToken and loginUrl token
            buf_redacted = io.StringIO()
            with contextlib.redirect_stdout(buf_redacted):
                rc = launcher_main(["status"])
            self.assertEqual(rc, 0)
            st_redacted = json.loads(buf_redacted.getvalue())
            self.assertTrue(st_redacted["running"])
            self.assertNotIn(real_tok, st_redacted.get("notebookToken", ""))
            self.assertNotIn(real_tok, st_redacted.get("loginUrl", ""))
            self.assertIn("redacted", st_redacted.get("notebookToken", ""))

            # `--show-token` reveals plaintext notebookToken
            buf_shown = io.StringIO()
            with contextlib.redirect_stdout(buf_shown):
                rc2 = launcher_main(["status", "--show-token"])
            self.assertEqual(rc2, 0)
            st_shown = json.loads(buf_shown.getvalue())
            self.assertEqual(st_shown.get("notebookToken"), real_tok)

            # `logs --tail 5` prints service headers cleanly without error
            buf_logs = io.StringIO()
            with contextlib.redirect_stdout(buf_logs):
                rc3 = launcher_main(["logs", "--tail", "5"])
            self.assertEqual(rc3, 0)
            self.assertIn("comm_server.log", buf_logs.getvalue())
            self.assertIn("notebook.log", buf_logs.getvalue())
        finally:
            if orig_data is None:
                os.environ.pop("CF_DATA_DIR", None)
            else:
                os.environ["CF_DATA_DIR"] = orig_data


if __name__ == "__main__":
    unittest.main(verbosity=2)
