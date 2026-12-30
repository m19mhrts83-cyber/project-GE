"""python3 -m unittest scripts/tests/test_google_calendar_today.py
今日の予定の一覧（アイテム570）。
ネット・本物の token・カレンダーは使わない。件名・ID・アドレスはすべて架空。
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import google_calendar_today as gct  # noqa: E402
import jarvis_weather_morning_brief as brief  # noqa: E402

CAL_ID = "dummy-calendar@group.example.invalid"
OWNER = "owner@example.invalid"
TIMED = {
    "summary": "架空の打合せ",
    "start": {"dateTime": "2030-01-10T10:00:00+09:00"},
    "end": {"dateTime": "2030-01-10T11:00:00+09:00"},
    "location": "架空会議室",
    "description": "1行目\n2行目",
}
ALL_DAY = {"start": {"date": "2030-01-10"}, "end": {"date": "2030-01-11"}}


class FixedNow(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2030, 1, 10, 23, 59, 58, tzinfo=tz)


class HttpFail(Exception):
    def __init__(self):
        super().__init__(f"https://calendar.example.invalid/{CAL_ID}")
        self.resp = types.SimpleNamespace(status=403)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = {
            gct.TOKEN_DIR_ENV: str(self.dir),
            gct.CREDENTIALS_ENV: str(self.dir / "client.json"),
        }
        self.pages = [{"items": [TIMED, ALL_DAY]}]
        self.queries = []
        self.auth = []  # 認可に渡った引数
        self.auth_error = None

        create = types.ModuleType("google_calendar_create")
        create._load_credentials = self.load_credentials
        self.create = create
        discovery = types.ModuleType("googleapiclient.discovery")
        discovery.build = lambda *a, **kw: self
        for p in (
            patch.dict(sys.modules, {
                "google_calendar_create": create,
                "googleapiclient": types.ModuleType("googleapiclient"),
                "googleapiclient.discovery": discovery,
            }),
            patch.object(gct, "personal_value", lambda name: self.env.get(name, "")),
            patch.object(gct, "datetime", FixedNow),
        ):
            p.start()
            self.addCleanup(p.stop)

    def load_credentials(self, **kw):
        self.auth.append(kw)
        if self.auth_error:
            raise self.auth_error
        return "creds"

    # Google カレンダーの代わり（読む操作しか持たない）
    def events(self):
        return self

    def list(self, **kw):
        self.queries.append(kw)
        page = self.pages[len(self.queries) - 1]

        def execute():
            if isinstance(page, Exception):
                raise page
            return page

        return types.SimpleNamespace(execute=execute)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gct.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code


class Listing(Base):
    def test_markdown_keeps_shape(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(
            self.out,
            "# 本日の予定（2030-01-10 · admin カレンダー）\n\n"
            "- **2030-01-10 10:00** 架空の打合せ @ 架空会議室\n"
            "  - メモ: 1行目 2行目\n"
            "- **2030-01-10** (無題)\n\n",
        )
        self.assertEqual(self.queries[0]["calendarId"], "primary")
        self.assertEqual(self.queries[0]["timeMin"], "2030-01-10T00:00:00+09:00")
        self.assertEqual(self.queries[0]["timeMax"], "2030-01-11T00:00:00+09:00")

    def test_json_keeps_shape(self):
        self.assertEqual(self.run_main("--json"), 0)
        data = json.loads(self.out)
        self.assertEqual(data["date"], "2030-01-10")
        self.assertEqual(data["events"][0], {
            "summary": "架空の打合せ",
            "start": "2030-01-10T10:00:00+09:00",
            "end": "2030-01-10T11:00:00+09:00",
            "location": "架空会議室",
            "description": "1行目\n2行目",
        })
        self.assertEqual(data["events"][1]["start"], "2030-01-10")

    def test_no_events(self):
        self.pages = [{}]
        self.assertEqual(self.run_main(), 0)
        self.assertIn("- （予定なし）", self.out)

    def test_long_note_is_cut(self):
        md = gct.format_md([{"summary": "架空", "start": "", "description": "あ" * 200}], "2030-01-10")
        self.assertIn("- **終日** 架空", md)
        self.assertIn("メモ: " + "あ" * 157 + "…\n", md)

    def test_reads_every_page(self):
        self.pages = [{"items": [TIMED], "nextPageToken": "p2"}, {"items": [ALL_DAY]}]
        self.assertEqual(len(gct.fetch_events()), 2)
        self.assertNotIn("pageToken", self.queries[0])
        self.assertEqual(self.queries[1]["pageToken"], "p2")

    def test_calendar_and_label_come_from_settings(self):
        self.env.update({gct.CALENDAR_ENV: CAL_ID, gct.LABEL_ENV: "架空の呼び名"})
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.queries[0]["calendarId"], CAL_ID)
        self.assertIn("（2030-01-10 · 架空の呼び名）", self.out)


class Auth(Base):
    def test_listing_never_opens_browser(self):
        self.auth_error = PermissionError("置き場の入った文面")
        self.assertEqual(self.run_main(), 1)
        self.assertIs(self.auth[0]["allow_browser"], False)
        self.assertIn("--auth", self.err)
        self.assertNotIn("置き場の入った文面", self.err)
        self.assertEqual((self.out, self.queries), ("", []))

    def test_missing_client_file_is_explained(self):
        self.auth_error = FileNotFoundError(str(self.dir))
        self.assertEqual(self.run_main("--auth"), 1)
        self.assertIn(gct.CREDENTIALS_ENV, self.err)
        self.assertNotIn(str(self.dir), self.err)

    def test_paths_come_from_settings(self):
        gct.fetch_events()
        self.assertEqual(self.create.TOKEN_PATH, self.dir / gct.TOKEN_NAME)
        self.assertEqual(self.create.CREDENTIALS_PATH, self.dir / "client.json")

    def test_auth_only(self):
        self.env[gct.ACCOUNT_ENV] = OWNER
        self.assertEqual(self.run_main("--auth"), 0)
        self.assertEqual(self.run_main("--auth", "--login-hint", "other@example.invalid"), 0)
        self.assertEqual([a["login_hint"] for a in self.auth], [OWNER, "other@example.invalid"])
        self.assertTrue(all(a["allow_browser"] for a in self.auth))
        self.assertEqual(self.queries, [])
        self.assertNotIn("example.invalid", self.out + self.err)

    def test_error_hides_details(self):
        self.pages = [HttpFail()]
        self.assertEqual(self.run_main("--json"), 1)
        self.assertEqual(self.err, "calendar error: HttpFail HTTP 403\n")
        self.assertEqual(self.out, "")


class Check(Base):
    def test_check_reports_without_values_or_network(self):
        self.env[gct.CALENDAR_ENV] = CAL_ID
        with patch.object(gct.importlib.util, "find_spec", lambda name: object()):
            self.assertEqual(self.run_main("--check"), 1)
            self.assertIn(f"不足: {gct.TOKEN_NAME}", self.out)
            (self.dir / gct.TOKEN_NAME).touch()
            self.assertEqual(self.run_main("--check"), 0)
        self.assertNotIn(CAL_ID, self.out)
        self.assertNotIn(str(self.dir), self.out)
        self.assertEqual((self.auth, self.queries), ([], []))

    def test_check_reports_missing_module(self):
        (self.dir / gct.TOKEN_NAME).touch()
        with patch.object(gct.importlib.util, "find_spec", lambda name: None):
            self.assertEqual(self.run_main("--check"), 1)
        self.assertEqual(self.out.count("- 不足:"), 2)


class Caller(Base):
    def test_weather_brief_still_works(self):
        """朝の材料づくりは、このモジュールの本物を import して使う。"""
        with patch.object(brief, "personal_value", lambda name: self.env.get(name, "")), \
                patch.object(gct, "_load_credentials", gct._load_credentials):  # brief の差し替えを後で戻す
            events, md = brief.fetch_calendar("2030-01-10")
        self.assertEqual([e["summary"] for e in events], ["架空の打合せ", "(無題)"])
        self.assertTrue(md.startswith("# 本日の予定（2030-01-10 · "))
        self.assertIs(self.auth[0]["allow_browser"], False)


if __name__ == "__main__":
    unittest.main()
