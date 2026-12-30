"""python3 -m unittest scripts/tests/test_jarvis_triage_dashboard.py
夜間トリアージのローカル画面（アイテム570）。
本物のキュー・状況ウォッチ・ブラウザ・Terminal・Cursor は使わない。待ち受けの試験は 127.0.0.1 の空きポートだけ。
名前と本文はすべて架空。
"""
import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_triage_dashboard as dash  # noqa: E402

SCRIPT = Path(dash.__file__).resolve()
PROMPT = """架空の'調査'と"確認" <b>&"""


def queue():
    base = {"status": "pending", "kind": "mail", "original_body": "架空の本文", "received_at": "2026/01/01 09:00"}
    return {"items": [
        {**base, "id": "p1", "seq": 1, "lane": "partner", "partner": "架空管理", "subject": "<script>x</script>"},
        {**base, "id": "g1", "seq": 2, "lane": "general", "subject": "架空のお知らせ"},
        {"id": "o1", "lane": "openchat", "kind": "activity", "summary": "架空の話題"},
    ]}


def watch():
    return {"items": [{"id": "w1", "level": "warn", "title": "架空の見張り", "cursor_prompt": PROMPT}],
            "counts": {"warn": 1, "popup": 1}, "popup_item_ids": ["w1"]}


class Clicks(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.found = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        value = dict(attrs).get("onclick")
        if value:
            self.found.append(value)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / ".jarvis_state"
        night = self.state / "night_triage"
        night.mkdir(parents=True)
        self.settings = {}
        self.runs = []
        for name, value in (
            ("JARVIS_STATE", self.state), ("DEFAULT_STATE", self.state), ("STATE_DIR", night),
            ("QUEUE_PATH", night / "queue.json"), ("CONFIG_PATH", night / "config.json"),
            ("HTML_PATH", night / "dashboard.html"), ("WATCH_OUT", self.state / "situation_watch.json"),
            ("WATCH_POPUP_DISMISS", self.state / "dismiss.json"), ("PY", Path(sys.executable)),
            ("_PORT", dash.DEFAULT_PORT), ("_SERVE_MODE", False),
            ("_setting", lambda key: os.environ.get(key) or self.settings.get(key, "")),
        ):
            self.patch(patch.object(dash, name, value))
        self.patch(patch.object(dash.subprocess, "run", self.fake_run))
        self.patch(patch.dict(os.environ))
        for key in (dash.PORT_ENV, dash.STATE_DIR_ENV, dash.PYTHON_ENV, dash.CURSOR_AGENT_ENV, dash.NO_GUI_ENV):
            os.environ.pop(key, None)
        dash.QUEUE_PATH.write_text(json.dumps(queue()), encoding="utf-8")
        dash.WATCH_OUT.write_text(json.dumps(watch()), encoding="utf-8")

    def patch(self, p):
        p.start()
        self.addCleanup(p.stop)

    def mac(self):
        self.patch(patch.object(dash.sys, "platform", "darwin"))
        self.patch(patch.object(dash.shutil, "which", lambda name: f"/dummy/{name}"))

    def fake_run(self, cmd, **kw):
        self.runs.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "Not logged in" if cmd[-1] == "status" else "", "")

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dash.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def programs(self):
        return [cmd[0] for cmd in self.runs]


class Render(Base):
    def test_lanes_and_escape(self):
        partner = dash.render_html(queue(), serve_mode=True, watch=watch())
        self.assertIn("架空管理", partner)
        self.assertNotIn("架空のお知らせ", partner)
        self.assertNotIn("<script>x", partner)
        self.assertIn('id="watchModal"', partner)
        self.assertIn("架空のお知らせ", dash.render_html(queue(), serve_mode=True, lane="general", watch=watch()))
        self.assertIn("架空の話題", dash.render_html(queue(), serve_mode=True, lane="openchat", watch=watch()))

    def test_onclick_survives_html_parsing(self):
        for serve in (True, False):
            clicks = Clicks(dash.render_html(queue(), serve_mode=serve, watch=watch())).found
            sent = [c for c in clicks if c.startswith("copyCmd(")]
            self.assertEqual(json.loads(sent[0][len("copyCmd("):-1]), "夜間下書き #1 を送って")
        self.assertIn('showLane("general");return false;', clicks)
        clicks = Clicks(dash.render_html(queue(), serve_mode=True, lane="situation", watch=watch())).found
        self.assertIn(PROMPT, [json.loads(c[len("copyCmd("):-1]) for c in clicks])

    def test_static_page_links_to_port(self):
        self.assertIn('href="http://127.0.0.1:8765/"', dash.render_html(queue(), serve_mode=False, watch=watch()))
        with patch.object(dash, "_PORT", 9123):
            self.assertIn('href="http://127.0.0.1:9123/"', dash.render_html(queue(), serve_mode=False, watch=watch()))


class Gui(Base):
    def test_write_never_opens(self):
        self.mac()
        self.assertEqual(self.run_main("--write"), 0)
        self.assertEqual(self.programs(), [sys.executable])  # 状況ウォッチの再集約だけ
        self.assertTrue(dash.HTML_PATH.is_file())

    def test_default_and_open_use_browser(self):
        self.mac()
        for argv in ((), ("--open",), ("--write", "--open")):
            self.runs.clear()
            self.assertEqual(self.run_main(*argv), 0)
            self.assertEqual(self.runs[-1], ["open", str(dash.HTML_PATH)])

    def test_no_gui_flag_and_setting(self):
        self.mac()
        self.settings[dash.NO_GUI_ENV] = "1"
        self.run_main("--open")
        self.settings.clear()
        self.run_main("--open", "--no-gui")
        self.assertNotIn("open", self.programs())
        self.assertIn("no-gui", self.out)

    def test_other_os_never_opens(self):
        self.patch(patch.object(dash.sys, "platform", "linux"))
        self.run_main("--open")
        self.assertNotIn("open", self.programs())

    def test_login_opens_terminal_only_with_gui(self):
        self.mac()
        with patch.object(dash, "REPO", Path("/dummy/my repo")):
            self.assertIn("起動しました", dash.maybe_start_cursor_login())
        self.assertEqual(self.programs(), ["/dummy/agent", "osascript"])
        body = (dash.STATE_DIR / "_agent_login.sh").read_text(encoding="utf-8")
        self.assertIn("cd '/dummy/my repo' || true", body)
        self.assertIn("\n/dummy/agent login\n", body)
        (dash.STATE_DIR / "_agent_login.sh").unlink()
        self.runs.clear()
        os.environ[dash.NO_GUI_ENV] = "1"
        self.assertIn("手動で agent login", dash.maybe_start_cursor_login())
        self.assertEqual(self.programs(), ["/dummy/agent"])
        self.assertFalse((dash.STATE_DIR / "_agent_login.sh").exists())

    def test_applescript_string(self):
        self.assertEqual(dash._applescript_string('a"b\\c'), '"a\\"b\\\\c"')


class Settings(Base):
    def test_port_order(self):
        seen = []
        self.patch(patch.object(dash, "serve", lambda *, port: seen.append(port)))
        self.run_main("--serve")
        self.settings[dash.PORT_ENV] = "9123"
        self.run_main("--serve")
        self.run_main("--serve", "--port", "8765")  # 常駐の runner と同じ呼び方
        self.assertEqual(seen, [8765, 9123, 8765])

    def test_bad_port(self):
        for bad in ("abc", "0", "70000"):
            self.settings[dash.PORT_ENV] = bad
            self.assertEqual(self.run_main("--serve"), 2)
            self.assertEqual(self.run_main("--check"), 1)
        self.assertEqual(self.runs, [])

    def test_cursor_agent_setting(self):
        self.mac()
        self.assertEqual(dash.find_cursor_agent(), "/dummy/agent")
        self.settings[dash.CURSOR_AGENT_ENV] = sys.executable
        self.assertEqual(dash.find_cursor_agent(), sys.executable)
        self.settings[dash.CURSOR_AGENT_ENV] = "/dummy/none"
        self.assertIsNone(dash.find_cursor_agent())

    def test_other_state_dir_never_runs_watch(self):
        with patch.object(dash, "DEFAULT_STATE", Path("/dummy/state")):
            self.assertEqual(dash.refresh_situation_watch()["items"][0]["id"], "w1")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(dash.archive_watch_item("w1"))
        self.assertEqual(self.runs, [])

    def test_paths_from_environment(self):
        code = "import jarvis_triage_dashboard as d; print(d.QUEUE_PATH); print(d.WATCH_OUT); print(d.PY)"
        env = {**os.environ, "PYTHONPATH": str(SCRIPT.parent), "HOME": str(self.state)}

        def paths(**extra):
            # patch した subprocess.run ではなく Popen で、まっさらな Python から読む
            with subprocess.Popen([sys.executable, "-c", code], env={**env, **extra},
                                  stdout=subprocess.PIPE, text=True) as p:
                return p.communicate()[0].splitlines()

        got = paths(**{dash.STATE_DIR_ENV: "/dummy/state", dash.PYTHON_ENV: "/dummy/python"})
        self.assertEqual(got, ["/dummy/state/night_triage/queue.json", "/dummy/state/situation_watch.json",
                               "/dummy/python"])


class Check(Base):
    def snapshot(self):
        return {p: p.read_bytes() for p in self.state.rglob("*") if p.is_file()}

    def test_check_changes_nothing(self):
        before = self.snapshot()
        self.assertEqual(self.run_main("--check"), 0)
        self.assertEqual((self.snapshot(), self.runs), (before, []))
        self.assertNotIn(str(self.state), self.out)
        self.assertNotIn("架空", self.out)

    def test_check_reports_problems(self):
        dash.QUEUE_PATH.write_text("{", encoding="utf-8")
        self.settings[dash.CURSOR_AGENT_ENV] = "/dummy/none"
        self.assertEqual(self.run_main("--check"), 1)
        self.assertEqual(self.out.count("NG "), 2)
        self.assertNotIn("/dummy/none", self.out)


class Server(Base):
    def setUp(self):
        super().setUp()
        self.patch(patch.object(dash.Handler, "log_message", lambda *a: None))
        self.httpd = dash.ThreadingHTTPServer((dash.HOST, 0), dash.Handler)
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, path):
        conn = http.client.HTTPConnection(*self.httpd.server_address, timeout=10)
        self.addCleanup(conn.close)
        with contextlib.redirect_stdout(io.StringIO()):
            conn.request("GET", path)
            res = conn.getresponse()
            return res.status, res.getheader("Location"), res.read().decode("utf-8")

    def test_page_and_404(self):
        status, _, body = self.get("/?lane=general")
        self.assertEqual(status, 200)
        self.assertIn("架空のお知らせ", body)
        self.assertEqual(self.get("/none")[0], 404)

    def test_status_change_is_saved(self):
        self.assertEqual(self.get("/api/status?id=p1&status=skipped&lane=partner")[:2], (302, "/?lane=partner"))
        self.assertEqual(dash.load_queue()["items"][0]["status"], "skipped")
        self.get("/api/status?id=g1&status=broken")
        self.assertEqual(dash.load_queue()["items"][1]["status"], "pending")

    def test_engine_without_gui_shows_notice(self):
        self.mac()
        os.environ[dash.NO_GUI_ENV] = "1"
        status, location, _ = self.get("/api/engine?engine=cursor&lane=partner")
        self.assertEqual(status, 302)
        self.assertEqual(dash.load_config()["engine"], "cursor")
        self.assertIn("agent login", self.get(location)[2])
        self.assertNotIn("osascript", self.programs())

    def test_popup_dismiss(self):
        self.assertIn('id="watchModal"', self.get("/")[2])
        self.get("/api/watch?action=dismiss_popup")
        self.assertNotIn('id="watchModal"', self.get("/")[2])


if __name__ == "__main__":
    unittest.main()
