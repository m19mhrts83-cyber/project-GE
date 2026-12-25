"""jarvis_todoist_313_stage0_clear.py のテスト（ネットワーク・画面なし）。

Todoist は偽物に差し替え、状態ファイルは一時フォルダに置く。題・名前はすべて架空。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_313_stage0_clear as m  # noqa: E402

TOKEN = "dummy-token-value"
NOW = datetime(2026, 12, 25, 10, 30, tzinfo=m.JST)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def day(offset: int) -> str:
    return (NOW.date() + timedelta(days=offset)).isoformat()


def task(tid, title, days_over, suffix=""):
    return {"id": tid, "content": title, "due": {"date": day(-days_over) + suffix}}


class Base(unittest.TestCase):
    """外へ出る口をすべてふさぎ、書く先を一時フォルダへ向ける。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state" / "stage0.json"
        self.tasks: list[dict] = []
        self.calls: list[tuple] = []
        self.out, self.err = io.StringIO(), io.StringIO()

        def request(method, path, token, body=None, **_):
            self.assertEqual(token, TOKEN)
            self.calls.append((method, path, body))
            return {"results": self.tasks} if method == "GET" else {}

        env = {"TODOIST_API_TOKEN_OWNER": TOKEN, "OWNER_NAME": "山田"}
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(m.http313, "request", side_effect=request),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("ネットに出てはいけない")),
            mock.patch.object(m, "datetime", FixedDatetime),
            mock.patch.object(m, "STATE", self.state),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def seed(self):
        """古い順に 1=a（40日）、2=b（20日・要確認）、3=c（3日）。"""
        self.tasks = [task("c", "書類の整理", 3), task("a", "棚の修理", 40), task("b", "【要確認】保険", 20)]

    def propose(self):
        self.assertEqual(m.main([]), 0)

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]


class SettingTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        self.assertNotIn("/Users/", Path(m.__file__).read_text(encoding="utf-8"))

    def test_owner_token_first(self):
        with mock.patch.dict(os.environ, {"TODOIST_API_TOKEN": "bot"}, clear=True):
            self.assertEqual(m._token(), "bot")
            os.environ["TODOIST_API_TOKEN_OWNER"] = " owner "
            self.assertEqual(m._token(), "owner")

    def test_owner_name_fallback(self):
        for kw in ({"return_value": ""}, {"side_effect": ValueError("No closing quotation")}):
            with self.subTest(kw=kw), mock.patch.object(m, "personal_value", **kw):
                self.assertEqual(m._owner_name(), "オーナー")


class ProposeTests(Base):
    def test_new_due_by_days_over(self):
        # 2026-12-25 は金曜。2営業日後は火曜（暦で4日後）
        for days, plus in ((1, 4), (13, 4), (14, 7), (29, 7), (30, 14)):
            with self.subTest(days=days):
                got = m._propose(days, "棚の修理")
                self.assertEqual((got["action"], got["new_due"]), ("reschedule", day(plus)))

    def test_confirm_words_win_over_days(self):
        for word in ("要ボス", "要確認", "検討", "どうする", "振込", "解約"):
            with self.subTest(word=word):
                got = m._propose(40, f"保険の{word}")
                self.assertEqual((got["action"], got["label"], got["new_due"]), ("ask", "要確認（山田）", day(7)))


class InventoryTests(Base):
    def test_oldest_first_and_numbered(self):
        self.seed()
        self.assertEqual([(r["n"], r["task_id"], r["days_over"]) for r in m.inventory()], [(1, "a", 40), (2, "b", 20), (3, "c", 3)])

    def test_no_due_is_skipped_and_time_is_accepted(self):
        self.tasks = [{"id": "x", "content": "期日なし", "due": None}, task("t", "時刻付き", 2, "T09:00:00")]
        self.assertEqual([(r["task_id"], r["due"]) for r in m.inventory()], [("t", day(-2))])

    def test_plain_list_response(self):
        with mock.patch.object(m, "_api", return_value=[task("a", "棚の修理", 1)]):
            self.assertEqual(len(m.inventory()), 1)


class CommandTests(Base):
    def test_no_token(self):
        del os.environ["TODOIST_API_TOKEN_OWNER"]
        self.assertEqual(m.main([]), 2)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.state.exists())

    def test_default_only_proposes(self):
        self.seed()
        self.assertEqual(m.main([]), 0)
        self.assertEqual(self.writes(), [])
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual([r["task_id"] for r in saved["rows"]], ["a", "b", "c"])
        self.assertIn("超過 3 件", self.out.getvalue())
        self.assertNotIn(TOKEN, self.out.getvalue() + self.err.getvalue())

    def test_select_without_apply_writes_nothing(self):
        self.seed()
        self.assertEqual(m.main(["--select", "all-safe"]), 0)
        self.assertEqual(self.writes(), [])

    def test_apply_moves_selected_and_skips_confirm(self):
        self.seed()
        self.propose()
        self.assertEqual(m.main(["--apply", "--select", "1,2", "--author", "FRIDAY"]), 0)
        comment, update = self.writes()
        self.assertEqual(comment[:2], ("POST", "/comments"))
        self.assertEqual(comment[2]["task_id"], "a")
        self.assertTrue(comment[2]["content"].startswith("【FRIDAY】\n"))
        self.assertEqual(update, ("POST", "/tasks/a", {"due_date": day(14)}))
        self.assertIn("skip #2 要確認", self.out.getvalue())

    def test_all_safe_never_closes(self):
        self.seed()
        self.assertEqual(m.main(["--apply", "--select", "all-safe"]), 0)
        self.assertEqual([c[1] for c in self.writes()], ["/comments", "/tasks/a", "/comments", "/tasks/c"])
        self.assertTrue(self.writes()[0][2]["content"].startswith("【Jarvis】\n"))

    def test_apply_without_target(self):
        self.seed()
        self.propose()
        for argv in (["--apply"], ["--apply", "--select", "9"]):
            with self.subTest(argv=argv):
                self.assertEqual(m.main(argv), 1)
                self.assertEqual(self.writes(), [])

    def test_more_than_40_and_10_left(self):
        self.tasks = [task(str(i), "棚の修理", 1) for i in range(41)]
        self.propose()
        self.assertEqual(m.main(["--apply", "--select", "1"]), 0)
        self.assertIn("…他 1 件", self.out.getvalue())
        self.assertIn("要確認分は山田判断", self.out.getvalue())


class OverdueFilterTests(Base):
    def test_only_past_due_even_if_api_returns_more(self):
        self.tasks = [
            task("past", "棚の修理", 1),
            task("today", "今日の件", 0),
            task("today_time", "今日の時刻付き", 0, "T00:00:00"),
            task("future", "先の件", -3),
            {"id": "none", "content": "期日なし", "due": None},
        ]
        self.assertEqual([r["task_id"] for r in m.inventory()], ["past"])

    def test_uses_filter_endpoint_and_follows_cursor(self):
        pages = [
            {"results": [task("a", "棚の修理", 2)], "next_cursor": "x=="},
            {"results": [task("b", "書類の整理", 1)], "next_cursor": None},
        ]
        with mock.patch.object(m, "_api", side_effect=pages) as api:
            self.assertEqual([r["task_id"] for r in m.inventory()], ["a", "b"])
        self.assertEqual(api.call_args_list[0].args, ("GET", "/tasks/filter?query=overdue&limit=200"))
        self.assertTrue(api.call_args_list[1].args[1].endswith("&cursor=x%3D%3D"))

    def test_recurring_is_never_moved(self):
        self.seed()
        self.tasks[1]["due"]["is_recurring"] = True  # a
        self.propose()
        for select in ("1", "all-safe"):
            with self.subTest(select=select):
                self.calls.clear()
                m.main(["--apply", "--select", select])
                self.assertNotIn("/tasks/a", [c[1] for c in self.writes()])
                self.assertFalse(any(c[2].get("task_id") == "a" for c in self.writes() if c[1] == "/comments"))
        self.assertIn("skip #1 繰り返し", self.out.getvalue())


class SavedNumberTests(Base):
    def test_number_follows_task_id_when_list_shifts(self):
        self.seed()  # 1=a 2=b 3=c
        self.propose()
        before = self.state.read_text(encoding="utf-8")
        self.tasks = [task("z", "もっと古い件", 90), *[t for t in self.tasks if t["id"] != "a"]]
        self.assertEqual(m.main(["--apply", "--select", "1,3,9"]), 0)
        self.assertEqual([c[1] for c in self.writes()], ["/comments", "/tasks/c"])
        out = self.out.getvalue()
        self.assertIn("skip #1 今の超過に無い: 棚の修理", out)
        self.assertIn("skip #9 保存した一覧に無い番号", out)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_due_changed_after_list(self):
        self.seed()
        self.propose()
        self.tasks[1] = task("a", "棚の修理", 1)
        self.assertEqual(m.main(["--apply", "--select", "1"]), 1)
        self.assertEqual(self.writes(), [])
        self.assertIn("skip #1 一覧の後で期日が変わった", self.out.getvalue())

    def test_missing_broken_or_old_list_moves_nothing(self):
        self.seed()
        old = {"at": (NOW - timedelta(days=1)).isoformat(), "rows": [{"n": 1, "task_id": "a", "due": day(-40)}]}
        for content in (None, "{broken", json.dumps(old)):
            with self.subTest(content=content):
                if content is not None:
                    self.state.parent.mkdir(parents=True, exist_ok=True)
                    self.state.write_text(content, encoding="utf-8")
                self.assertEqual(m.main(["--apply", "--select", "1"]), 1)
                self.assertEqual(self.writes(), [])
        self.assertIn("保存した一覧が古い（2026-12-24）", self.out.getvalue())


class BusinessDayTests(unittest.TestCase):
    def test_skips_weekend(self):
        for start, want in (("2026-12-21", "2026-12-23"), ("2026-12-24", "2026-12-28"),
                            ("2026-12-25", "2026-12-29"), ("2026-12-26", "2026-12-29"),
                            ("2026-12-27", "2026-12-29")):
            with self.subTest(start=start):
                got = m._add_business_days(m.date.fromisoformat(start), 2)
                self.assertEqual(got.isoformat(), want)


if __name__ == "__main__":
    unittest.main()
