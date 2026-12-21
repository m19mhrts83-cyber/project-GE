"""scripts/jarvis_notebooklm_workbench_helper.py のテスト。

ブラウザ・Finder・NotebookLM・Studio runner には触れない（起動は差し替え、待ち受けは 127.0.0.1 の空きポートだけ）。
launchd も使わない。パス・キーはすべて仮のもの。
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_notebooklm_workbench_helper as h  # noqa: E402


class ResolveTest(unittest.TestCase):
    def test_python_env_wins_when_exists(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            py = Path(d) / "python"
            py.write_text("")
            got = h.resolve_studio_python({h.STUDIO_PYTHON_ENV: str(py)}, home=Path(d))
            self.assertEqual(got, str(py))

    def test_python_default_under_home(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            py = Path(d) / h.STUDIO_PYTHON_REL_DEFAULT
            py.parent.mkdir(parents=True)
            py.write_text("")
            self.assertEqual(h.resolve_studio_python({}, home=Path(d)), str(py))

    def test_python_falls_back_to_current(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(h.resolve_studio_python({}, home=Path(d)), sys.executable)
            missing = str(Path(d) / "nope")
            got = h.resolve_studio_python({h.STUDIO_PYTHON_ENV: missing}, home=Path(d))
            self.assertEqual(got, sys.executable)

    def test_no_home_literal_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_notebooklm_workbench_helper.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)

    def test_log_path(self) -> None:
        self.assertEqual(h.resolve_log_path({}), h.LOG_DEFAULT)
        self.assertEqual(h.resolve_log_path({h.LOG_ENV: "/tmp/x/y.log"}), Path("/tmp/x/y.log"))

    def test_notebook_key_order(self) -> None:
        self.assertIsNone(h.resolve_default_notebook_key({}, {}))
        cfg = {"helper_default_notebook_key": "from_yaml"}
        self.assertEqual(h.resolve_default_notebook_key(cfg, {}), "from_yaml")
        self.assertEqual(h.resolve_default_notebook_key(cfg, {h.NOTEBOOK_KEY_ENV: "from_env"}), "from_env")

    def test_bind(self) -> None:
        self.assertEqual(h.resolve_bind({}, {}), ("127.0.0.1", 8766))
        self.assertEqual(h.resolve_bind({"helper_port": 9000}, {}), ("127.0.0.1", 9000))
        self.assertEqual(h.resolve_bind({"helper_port": 9000}, {h.PORT_ENV: "9100"}), ("127.0.0.1", 9100))

    def test_helper_path(self) -> None:
        self.assertEqual(h.resolve_helper_path({}), "/notebooklm-workbench")
        self.assertEqual(h.resolve_helper_path({"helper_path": "/x/"}), "/x")


class BuildCommandTest(unittest.TestCase):
    def build(self, payload, cfg=None, env=None):
        with tempfile.TemporaryDirectory() as d:
            return h.build_studio_command(payload, cfg=cfg or {}, env=env or {}, home=Path(d))

    def test_default_is_dry_run_and_no_notebook_key(self) -> None:
        cmd, summary = self.build({"prompt_inline": "p"})
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1], str(h.STUDIO_SCRIPT))
        self.assertIn("--artifact", cmd)
        self.assertEqual(cmd[cmd.index("--artifact") + 1], "infographic")
        self.assertIn("--prompt-section=info", cmd)
        self.assertIn("--dry-run", cmd)
        self.assertNotIn("--confirm-generate", cmd)
        self.assertFalse(any(a.startswith("--notebook-key") for a in cmd))
        self.assertNotIn("--display", cmd)
        self.assertEqual(summary, {"dry_run": True, "confirm_generate": False})

    def test_full_payload(self) -> None:
        cmd, summary = self.build(
            {
                "artifact": "slide_deck",
                "prompt_file": "a.md",
                "prompt_section": "slide",
                "notebook_url": "https://example.invalid/nb",
                "notebook_key": "k1",
                "dry_run": False,
                "confirm_generate": True,
                "wait_and_save": True,
                "display": "Offscreen",
            }
        )
        self.assertIn("--notebook-key=k1", cmd)
        self.assertEqual(cmd[cmd.index("--notebook-url") + 1], "https://example.invalid/nb")
        self.assertEqual(cmd[cmd.index("--prompt-file") + 1], "a.md")
        self.assertEqual(cmd[cmd.index("--display") + 1], "offscreen")
        self.assertNotIn("--dry-run", cmd)
        self.assertIn("--confirm-generate", cmd)
        self.assertIn("--wait-and-save", cmd)
        self.assertEqual(summary, {"dry_run": False, "confirm_generate": True})

    def test_default_key_from_env(self) -> None:
        cmd, _ = self.build({"prompt_inline": "p"}, env={h.NOTEBOOK_KEY_ENV: "k_env"})
        self.assertIn("--notebook-key=k_env", cmd)

    def test_bad_artifact(self) -> None:
        with self.assertRaises(h.BadRequest) as cm:
            self.build({"artifact": "video", "prompt_inline": "p"})
        self.assertFalse(cm.exception.body["ok"])

    def test_missing_prompt(self) -> None:
        with self.assertRaises(h.BadRequest) as cm:
            self.build({"artifact": "infographic"})
        self.assertEqual(cm.exception.body["docs"], h.STUDIO_DOCS)

    def test_bad_display(self) -> None:
        with self.assertRaises(h.BadRequest):
            self.build({"prompt_inline": "p", "display": "fullscreen"})


class StartStudioTest(unittest.TestCase):
    def test_writes_log_and_runs(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "sub" / "helper.log"
            with mock.patch.object(h.subprocess, "Popen") as popen:
                h.start_studio(["py", "script", "--dry-run"], log)
            self.assertIn("# start ['py', 'script', '--dry-run']", log.read_text(encoding="utf-8"))
            popen.assert_called_once()
            self.assertTrue(popen.call_args.kwargs["start_new_session"])
            self.assertEqual(popen.call_args.kwargs["cwd"], str(h.REPO))


class DescribeTest(unittest.TestCase):
    def test_describe_and_main_dry_run(self) -> None:
        lines = h.describe_config({}, {}, home=Path("/nonexistent-home"))
        self.assertIn("# listen: http://127.0.0.1:8766/notebooklm-workbench", lines)
        buf = io.StringIO()
        with mock.patch.object(h, "_cfg", return_value={}), redirect_stdout(buf):
            self.assertEqual(h.main(["--dry-run"]), 0)
        self.assertIn("# listen:", buf.getvalue())


class HttpTest(unittest.TestCase):
    """127.0.0.1 の空きポートで実際に待ち受け、起動処理は差し替える。"""

    def setUp(self) -> None:
        self.cfg_patch = mock.patch.object(h, "_cfg", return_value={})
        self.cfg_patch.start()
        self.started: list = []
        self.start_patch = mock.patch.object(
            h, "start_studio", side_effect=lambda cmd, log: self.started.append((cmd, log))
        )
        self.start_patch.start()
        self.open_patch = mock.patch.object(h, "_open_workbench", return_value=0)
        self.opened = self.open_patch.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), h.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        mock.patch.stopall()

    def req(self, path: str, data: bytes | None = None):
        r = urllib.request.Request(self.base + path, data=data, method="POST" if data is not None else "GET")
        r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                body = resp.read()
                return resp.status, json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            body = e.read()
            return e.code, json.loads(body) if body else None

    def test_health(self) -> None:
        self.assertEqual(self.req("/health"), (200, {"ok": True, "service": "notebooklm-workbench"}))

    def test_workbench_open(self) -> None:
        code, body = self.req("/notebooklm-workbench")
        self.assertEqual((code, body), (200, {"ok": True, "opened": True}))
        self.opened.assert_called_once()

    def test_unknown_path(self) -> None:
        self.assertEqual(self.req("/nope")[0], 404)
        self.assertEqual(self.req("/nope", b"{}")[0], 404)

    def test_post_starts_runner(self) -> None:
        code, body = self.req("/notebooklm-studio", json.dumps({"prompt_inline": "p"}).encode())
        self.assertEqual(code, 202)
        self.assertTrue(body["started"])
        self.assertTrue(body["dry_run"])
        self.assertEqual(len(self.started), 1)
        self.assertIn("--dry-run", self.started[0][0])

    def test_post_bad(self) -> None:
        self.assertEqual(self.req("/notebooklm-studio", b"not json")[0], 400)
        self.assertEqual(self.req("/notebooklm-studio", b"[1]")[0], 400)
        code, body = self.req("/notebooklm-studio", b"{}")
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "prompt_file or prompt_inline required")
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
