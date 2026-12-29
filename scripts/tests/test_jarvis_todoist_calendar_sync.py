"""python3 -m unittest scripts/tests/test_jarvis_todoist_calendar_sync.py
Todoist → カレンダーの同期（アイテム570）。
ネット・本物の token・カレンダーは使わない。件名・ID・アドレスはすべて架空。
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_todoist_calendar_sync as sync  # noqa: E402

TOKEN = "dummy-todoist-token"
CAL_ID = "dummy-calendar@group.example.invalid"
CONFIG = """
integrations:
  calendar_sync:
    enabled: {enabled}
    due_label: cal
    default_duration_minutes: {minutes}
    calendar_id: primary
"""


def task(tid, title="架空の用事", due="2030-01-10", labels=("cal",)):
    return {"id": tid, "content": title, "labels": list(labels), "due": {"date": due} if due else None}


class HttpFail(Exception):
    def __init__(self, status):
        super().__init__(f"https://calendar.example.invalid/{CAL_ID}")
        self.resp = types.SimpleNamespace(status=status)


class FakeCalendar:
    """Google カレンダーの代わり。呼ばれた内容をためる。"""

    def __init__(self):
        self.calls = []
        self.fail = {}  # {操作: 例外}

    def events(self):
        return self

    def _req(self, op, **kw):
        def execute():
            self.calls.append((op, kw))
            if op in self.fail:
                raise self.fail[op]
            return {"id": kw.get("eventId") or f"ev{len(self.calls)}", "htmlLink": "https://example.invalid/ev"}

        return types.SimpleNamespace(execute=execute)

    def insert(self, **kw):
        return self._req("insert", **kw)

    def patch(self, **kw):
        return self._req("patch", **kw)

    def delete(self, **kw):
        return self._req("delete", **kw)

    def ops(self):
        return [op for op, _ in self.calls]


@unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML が無い")
class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = self.dir / "projects.yaml"
        self.write_config()
        self.state = self.dir / sync.STATE_NAME
        self.env = {
            sync.TODOIST_TOKEN_ENV: TOKEN,
            sync.CONFIG_ENV: str(self.config),
            sync.STATE_DIR_ENV: str(self.dir),
            sync.TOKEN_DIR_ENV: str(self.dir),
        }
        self.pages = [[]]  # /tasks のページごとの行
        self.raw = None  # 応答をそのまま差し替える時
        self.http_error = None
        self.requests = []
        self.cal = FakeCalendar()
        for p in (
            patch.object(sync, "personal_value", lambda name: self.env.get(name, "")),
            patch.object(sync.urllib.request, "urlopen", self.urlopen),
            patch.object(sync, "_calendar_service", lambda: self.cal),
        ):
            p.start()
            self.addCleanup(p.stop)

    def write_config(self, enabled="true", minutes="60"):
        self.config.write_text(CONFIG.format(enabled=enabled, minutes=minutes), encoding="utf-8")

    def urlopen(self, req, timeout=None):
        self.requests.append(req)
        if self.http_error:
            raise self.http_error
        if self.raw is not None:
            return io.BytesIO(self.raw)
        if "/labels" in req.full_url:
            return io.BytesIO(b'{"results": [], "next_cursor": null}' if req.method == "GET" else b"{}")
        i = int(req.full_url.partition("cursor=")[2] or 0)
        nxt = str(i + 1) if i + 1 < len(self.pages) else None
        return io.BytesIO(json.dumps({"results": self.pages[i], "next_cursor": nxt}).encode())

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(list(argv))
        self.out = out.getvalue() + err.getvalue()
        self.assertNotIn(TOKEN, self.out)
        self.assertNotIn(CAL_ID, self.out)
        return code

    def mappings(self):
        return json.loads(self.state.read_text(encoding="utf-8"))["mappings"]


class Candidates(Base):
    def test_due_and_label_only_all_pages(self):
        self.pages = [
            [task("1", due="2030-01-11"), task("2", labels=("other",)), task("3", due=None)],
            [task("4", due="2030-01-10T09:30:00")],
        ]
        self.assertEqual(self.run_main("--json"), 0)
        data = json.loads(self.out)
        self.assertEqual([c["task_id"] for c in data["candidates"]], ["4", "1"])
        self.assertEqual(data["mode"], "dry-run")
        self.assertEqual(self.requests[0].get_header("Authorization"), f"Bearer {TOKEN}")

    def test_due_formats(self):
        self.assertEqual(sync._parse_due({"date": "2030-01-10T00:30:00Z"})[0].isoformat(), "2030-01-10T09:30:00+09:00")
        self.assertEqual(sync._parse_due({"date": "2030-01-10"})[1], True)
        self.assertIsNone(sync._parse_due({"date": "不明"})[0])

    def test_event_body(self):
        self.write_config(minutes="30")
        self.pages = [[task("1", due="2030-01-31"), task("2", due="2030-02-01T23:45:00")]]
        self.run_main("--apply")
        day, timed = (kw["body"] for _, kw in self.cal.calls)
        self.assertEqual((day["start"], day["end"]), ({"date": "2030-01-31"}, {"date": "2030-02-01"}))
        self.assertEqual(timed["end"]["dateTime"], "2030-02-02T00:15:00")
        self.assertEqual(day["extendedProperties"]["private"]["jarvis_todoist_task_id"], "1")


class DryRun(Base):
    def test_default_writes_nothing(self):
        self.pages = [[task("1")]]
        with patch.object(sync, "_calendar_service", side_effect=AssertionError("カレンダーにつないだ")):
            self.assertEqual(self.run_main(), 0)
        self.assertIn("[create]", self.out)
        self.assertFalse(self.state.exists())
        self.assertEqual({r.method for r in self.requests}, {"GET"})

    def test_modes_are_exclusive(self):
        for argv in (("--apply", "--json"), ("--apply", "--dry-run"), ("--check", "--ensure-label")):
            with self.assertRaises(SystemExit) as cm:
                self.run_main(*argv)
            self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.requests, [])


class Apply(Base):
    def test_create_skip_update_delete(self):
        self.pages = [[task("1")]]
        self.assertEqual(self.run_main("--apply"), 0)
        self.assertEqual(self.mappings()["1"]["event_id"], "ev1")
        self.run_main("--apply")
        self.assertEqual(self.cal.ops(), ["insert"])
        self.pages = [[task("1", title="架空の用事（変更）")]]
        self.run_main("--apply")
        self.assertEqual(self.cal.calls[-1][1]["eventId"], "ev1")
        self.pages = [[]]
        self.assertEqual(self.run_main("--apply"), 0)
        self.assertEqual(self.cal.ops(), ["insert", "patch", "delete"])
        self.assertEqual(self.mappings(), {})

    def test_calendar_id_env_wins(self):
        self.env[sync.CALENDAR_ENV] = CAL_ID
        self.pages = [[task("1")]]
        self.run_main("--apply")
        self.assertEqual(self.cal.calls[0][1]["calendarId"], CAL_ID)

    def test_disabled_needs_force(self):
        self.write_config(enabled="false")
        self.pages = [[task("1")]]
        self.assertEqual(self.run_main("--apply"), 2)
        self.assertEqual(self.cal.calls, [])
        self.assertEqual(self.run_main("--apply", "--force"), 0)
        self.assertEqual(self.cal.ops(), ["insert"])

    def test_delete_failure_is_retried(self):
        self.pages = [[task("1")]]
        self.run_main("--apply")
        self.pages = [[]]
        self.cal.fail["delete"] = HttpFail(503)
        self.assertEqual(self.run_main("--apply"), 1)
        self.assertIn("1", self.mappings())
        self.cal.fail["delete"] = HttpFail(410)
        self.assertEqual(self.run_main("--apply"), 0)
        self.assertEqual(self.mappings(), {})

    def test_create_failure_keeps_others(self):
        self.pages = [[task("1")]]
        self.cal.fail["insert"] = HttpFail(403)
        self.assertEqual(self.run_main("--apply"), 1)
        self.assertIn("HTTP 403", self.out)
        self.assertEqual(self.mappings(), {})

    def test_recorded_after_each_event(self):
        self.pages = [[task("1", due="2030-01-10"), task("2", due="2030-01-11")]]
        real = self.cal.insert

        def insert(**kw):
            if self.cal.calls:
                raise KeyboardInterrupt
            return real(**kw)

        self.cal.insert = insert
        with self.assertRaises(KeyboardInterrupt):
            self.run_main("--apply")
        self.assertEqual(list(self.mappings()), ["1"])

    def test_broken_state_stops(self):
        self.pages = [[task("1")]]
        for text in ("{", "[]", '{"mappings": []}', '{"mappings": {"1": "x"}}'):
            self.state.write_text(text, encoding="utf-8")
            self.assertEqual(self.run_main("--apply"), 2, text)
            self.assertEqual(self.state.read_text(encoding="utf-8"), text)
        self.assertEqual(self.cal.calls, [])

    def test_bad_todoist_response_deletes_nothing(self):
        self.pages = [[task("1")]]
        self.run_main("--apply")
        for raw in (b"", b"{}", b"null", b"<html>"):
            self.raw = raw
            self.assertEqual(self.run_main("--apply"), 1, raw)
        self.raw = None
        self.http_error = urllib.error.HTTPError("https://example.invalid", 401, "x", {}, io.BytesIO(b"secret-body"))
        self.assertEqual(self.run_main("--apply"), 1)
        self.assertIn("HTTP 401", self.out)
        self.assertNotIn("secret-body", self.out)
        self.assertEqual(self.cal.ops(), ["insert"])
        self.assertIn("1", self.mappings())

    def test_google_token_unusable(self):
        self.pages = [[task("1")]]
        with patch.object(sync, "_calendar_service", side_effect=PermissionError("x")):
            self.assertEqual(self.run_main("--apply"), 1)
        self.assertIn("--auth", self.out)
        self.assertFalse(self.state.exists())


class Settings(Base):
    def test_disable(self):
        self.env[sync.DISABLE_ENV] = "1"
        self.assertEqual(self.run_main("--apply"), 0)
        self.assertEqual(self.requests, [])

    def test_missing_or_bad_settings(self):
        self.write_config(minutes="長め")
        self.assertEqual(self.run_main(), 2)
        self.write_config()
        self.env[sync.TODOIST_TOKEN_ENV] = ""
        self.assertEqual(self.run_main(), 2)
        self.config.unlink()
        self.assertEqual(self.run_main(), 2)
        self.assertEqual(self.requests, [])

    def test_ensure_label(self):
        self.assertEqual(self.run_main("--ensure-label"), 0)
        posts = [r for r in self.requests if r.method == "POST"]
        self.assertEqual([json.loads(r.data) for r in posts], [{"name": "cal"}])

    def test_check_no_network(self):
        real = importlib.util.find_spec
        with patch.object(sync.importlib.util, "find_spec", lambda n: object() if n.startswith("google") else real(n)):
            self.assertEqual(self.run_main("--check"), 1)
            self.assertIn(sync.TOKEN_NAME, self.out)
            (self.dir / sync.TOKEN_NAME).write_text("{}", encoding="utf-8")
            self.env[sync.CALENDAR_ENV] = CAL_ID
            self.assertEqual(self.run_main("--check"), 0)
            self.assertIn("結果: OK", self.out)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.state.exists())

    def test_calendar_creds_use_settings_and_no_browser(self):
        seen = {}
        fake = types.ModuleType("google_calendar_create")
        fake._load_credentials = lambda **kw: seen.update(kw) or "creds"
        self.env[sync.ACCOUNT_ENV] = "owner@example.invalid"
        with patch.dict(sys.modules, {"google_calendar_create": fake}):
            self.assertEqual(sync._calendar_creds(allow_browser=False), "creds")
            self.assertEqual(self.run_main("--auth"), 0)
        self.assertEqual(fake.TOKEN_PATH, self.dir / sync.TOKEN_NAME)
        self.assertEqual(seen["login_hint"], "owner@example.invalid")
        self.assertTrue(seen["allow_browser"])

    def test_service_never_opens_browser(self):
        discovery = types.ModuleType("googleapiclient.discovery")
        discovery.build = lambda *a, **kw: kw["credentials"]
        calls = []
        patch.stopall()
        with patch.dict(sys.modules, {"googleapiclient": types.ModuleType("googleapiclient"),
                                      "googleapiclient.discovery": discovery}), \
                patch.object(sync, "_calendar_creds", lambda **kw: calls.append(kw) or "creds"):
            self.assertEqual(sync._calendar_service(), "creds")
        self.assertEqual(calls, [{"allow_browser": False}])


if __name__ == "__main__":
    unittest.main()
