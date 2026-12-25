"""jarvis_todoist_313_done_elsewhere.py のテスト（ネットワーク・画面なし）。

Todoist・Supabase・判断ログは偽物に差し替え、置き場と状態ファイルは一時フォルダに置く。
名前・文面はすべて架空。画面に出す形（snapshot_doc）は test_todoist_313_close_leak.py。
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
import jarvis_owner_decision_log as decision_log  # noqa: E402
import jarvis_todoist_312_miss_scan as ms  # noqa: E402
import jarvis_todoist_313_done_elsewhere as m  # noqa: E402

TOKEN = "dummy-token-value"
NOW = datetime(2026, 12, 25, 10, 30, tzinfo=m.JST)
PAST = {"date": "2020-01-01"}
CREATED = "2026-10-27T01:00:00.000000Z"  # 日本時間 10/27 10:00
SENT = "### 2026/11/01 10:00｜見積の件｜自分から送信\n"


class Base(unittest.TestCase):
    """外へ出る口をすべてふさぎ、書く先を一時フォルダへ向ける。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.partners = self.root / "partners"
        self.state = self.root / "state" / "elsewhere.json"
        self.shown = self.root / "state" / "list.json"
        self.judgments = self.root / "state" / "judgments.json"
        self.digest = self.root / "state" / "digest.json"
        self.tasks: list[dict] = []
        self.children: list[dict] = []
        self.calls: list[tuple] = []
        self.log = mock.Mock()
        self.sb = mock.Mock(return_value=[])
        self.out, self.err = io.StringIO(), io.StringIO()

        def request(method, path, token, body=None, **_):
            self.assertEqual(token, TOKEN)
            self.calls.append((method, path, body))
            if method != "GET":
                return {}
            if path.startswith("/tasks?parent_id="):
                return {"results": self.children}
            return {"results": [{"added_at": CREATED, **t} for t in self.tasks]}

        env = {"TODOIST_API_TOKEN_OWNER": TOKEN, "YORITOORI_BASE_PATH": str(self.partners)}
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(m.http313, "request", side_effect=request),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("ネットに出てはいけない")),
            mock.patch.object(m, "STATE", self.state),
            mock.patch.object(m, "SHOWN", self.shown),
            mock.patch.object(m.jd, "JUDGMENTS_PATH", self.judgments),
            mock.patch.object(m.jd, "LEGACY_DIGEST_PATH", self.digest),
            mock.patch.object(m, "_sb", return_value=self.sb),
            mock.patch.object(decision_log, "log_owner_decision", self.log),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def partner(self, folder, body=SENT, mtime=None):
        md = self.partners / folder / "5.やり取り.md"
        md.parent.mkdir(parents=True)
        md.write_text(body, encoding="utf-8")
        if mtime:
            os.utime(md, (mtime, mtime))

    def show(self):
        self.assertEqual(m.main([]), 0)

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))


class SettingTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        self.assertNotIn("/Users/", Path(m.__file__).read_text(encoding="utf-8"))

    def test_partner_folder_is_shared_with_312(self):
        self.assertIs(m.partners_dir, ms.partners_dir)

    def test_owner_token_first(self):
        with mock.patch.dict(os.environ, {"TODOIST_API_TOKEN": "bot"}, clear=True):
            self.assertEqual(m._token(), "bot")
            os.environ["TODOIST_API_TOKEN_OWNER"] = " owner "
            self.assertEqual(m._token(), "owner")


class HitTests(Base):
    def test_missing_folder_is_zero(self):
        self.assertEqual(m._yoritoori_send_hits(), [])

    def test_only_dated_sent_headings_newest_first_and_limit(self):
        self.partner("P01_青空管理", mtime=1000)
        self.partner(
            "P02_みどり工務",
            "### 2026/02/10 08:51｜鍵｜送信（Gmail）\n本文\n### 2026/11/02｜鍵｜自分から送信\n",
            mtime=2000,
        )
        self.partner("P03_受信だけ", "### 2026/11/03 09:00｜件｜相手から返信\n自分から送信\n### 自分から送信\n", mtime=3000)
        hits = m._yoritoori_send_hits()
        self.assertEqual(
            [(h["folder"], h["at"]) for h in hits],
            [
                ("P02_みどり工務", "2026-11-02"),
                ("P02_みどり工務", "2026-02-10T08:51:00+09:00"),
                ("P01_青空管理", "2026-11-01T10:00:00+09:00"),
            ],
        )
        self.assertEqual({h["folder"] for h in m._yoritoori_send_hits(2)}, {"P02_みどり工務"})


class CreatedDateTests(Base):
    def rows(self, heading, **task):
        self.partner("P01_青空管理", f"### {heading}｜件｜自分から送信\n")
        self.tasks = [{"id": "1", "content": "青空管理へ返事", "due": PAST, **task}]
        return m.propose()

    def test_only_records_after_the_task_was_made(self):
        for heading, found in (
            ("2026/02/10 08:51", False),
            ("2026/10/27 09:59", False),
            ("2026/10/27 10:01", True),
            ("2026/10/27", False),
            ("2026/10/28", True),
        ):
            with self.subTest(heading=heading):
                for md in self.partners.glob("*/*.md"):
                    md.unlink()
                    md.parent.rmdir()
                self.assertEqual(bool(self.rows(heading)), found)

    def test_unknown_creation_date_is_not_a_candidate(self):
        self.assertEqual(self.rows("2026/11/01 10:00", added_at=""), [])

    def test_child_needs_its_own_evidence(self):
        self.partner("P01_青空管理")
        self.tasks = [
            {"id": "p", "content": "青空管理へ返事", "due": PAST},
            {"id": "c", "content": "青空管理の控え", "due": PAST, "parent_id": "p", "added_at": "2026-11-05T00:00:00Z"},
        ]
        self.assertEqual([r["task_id"] for r in m.propose()], ["p"])


class MatchTests(unittest.TestCase):
    def test_match(self):
        hit = {"folder": "P01_青空管理", "subject": "### 外壁塗装の件"}
        self.assertTrue(m._match("青空管理へ返事", hit))
        self.assertTrue(m._match("外壁塗装", hit))
        self.assertFalse(m._match("保険の更新", hit))


class ProposeTests(Base):
    def test_candidates(self):
        self.partner("P01_青空管理")
        self.tasks = [
            {"id": "1", "content": "青空管理へ返事", "due": PAST, "labels": ["x"]},
            {"id": "2", "content": "【要確認】青空管理", "due": PAST},
            {"id": "3", "content": "保険の更新", "due": PAST},
        ]
        rows = m.propose()
        self.assertEqual([(r["n"], r["task_id"], r["confidence"]) for r in rows], [(1, "1", "low")])
        method, path, _ = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertNotIn(" ", path)

    def test_overdue_to_30_days_ahead(self):
        self.partner("P01_青空管理")
        today = datetime.now(m.JST).date()
        dues = {"past": -400, "today": 0, "d29": 29, "d30": 30, "far": 90, "none": None}
        self.tasks = [
            {"id": k, "content": "青空管理へ返事",
             "due": None if v is None else {"date": (today + timedelta(days=v)).isoformat()}}
            for k, v in dues.items()
        ]
        self.assertEqual([r["task_id"] for r in m.propose()], ["past", "today", "d29"])
        self.assertTrue(self.calls[0][1].startswith("/tasks/filter?query=%28overdue"))

    def test_two_evidences_are_medium(self):
        self.partner("P01_青空管理")
        self.partner("P02_青空管理")
        self.tasks = [{"id": "1", "content": "青空管理へ返事", "due": PAST}]
        self.assertEqual(m.propose()[0]["confidence"], "medium")

    def test_cap_15(self):
        self.partner("P01_青空管理")
        self.tasks = [{"id": str(i), "content": "青空管理へ返事", "due": PAST} for i in range(20)]
        self.assertEqual(len(m.propose()), 15)


class CommandTests(Base):
    def seed(self):
        """1 番が medium、2 番が low。"""
        self.partner("P01_青空管理")
        self.partner("P02_青空管理")
        self.partner("P03_みどり工務")
        self.tasks = [
            {"id": "t1", "content": "青空管理へ返事", "due": PAST},
            {"id": "t2", "content": "みどり工務へ返事", "due": PAST},
        ]

    def test_no_token(self):
        del os.environ["TODOIST_API_TOKEN_OWNER"]
        self.assertEqual(m.main([]), 2)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.state.exists())

    def test_default_only_proposes(self):
        self.seed()
        self.assertEqual(m.main([]), 0)
        self.assertEqual(self.writes(), [])
        self.assertEqual([c["task_id"] for c in self.saved()["candidates"]], ["t1", "t2"])
        self.assertIn("last_run_at", json.loads(self.digest.read_text(encoding="utf-8")))
        self.sb.assert_not_called()
        self.assertNotIn(TOKEN, self.out.getvalue() + self.err.getvalue())

    def test_apply_closes_only_selected_medium(self):
        self.seed()
        self.show()
        self.assertEqual(m.main(["--apply", "--select", "1,2", "--author", "FRIDAY"]), 0)
        self.assertEqual([(c[0], c[1]) for c in self.writes()], [("POST", "/comments"), ("POST", "/tasks/t1/close")])
        self.assertTrue(self.writes()[0][2]["content"].startswith("【FRIDAY】タスク完了したよ"))
        self.assertIn("skip #2 low", self.out.getvalue())
        self.log.assert_called_once()

    def test_low_is_blocked_even_when_called_directly(self):
        self.seed()
        row = next(r for r in m.propose() if r["confidence"] == "low")
        self.assertFalse(m.apply_close(row, "Jarvis"))
        self.assertEqual(self.writes(), [])

    def test_future_due_is_only_a_candidate(self):
        self.seed()
        self.tasks[0]["due"] = {"date": (datetime.now(m.JST).date() + timedelta(days=3)).isoformat()}
        self.show()
        self.assertEqual(m.main(["--apply", "--select", "1"]), 0)
        self.assertEqual(self.writes(), [])
        self.assertIn("期日がまだ先", self.out.getvalue())
        self.assertEqual(self.saved()["candidates"][0]["task_id"], "t1")

    def test_parent_with_open_child_is_not_closed(self):
        self.seed()
        self.children = [{"id": "c1", "parent_id": "t1"}]
        self.show()
        self.assertEqual(m.main(["--apply", "--select", "1"]), 0)
        self.assertEqual(self.writes(), [])
        self.assertIn("未完了の子タスク", self.out.getvalue())

    def test_parent_and_child_are_separate_and_child_goes_first(self):
        self.partner("P01_青空管理")
        self.partner("P02_青空管理")
        self.tasks = [
            {"id": "p", "content": "青空管理へ返事", "due": PAST},
            {"id": "c", "content": "青空管理の控え", "due": PAST, "parent_id": "p"},
        ]
        self.children = [self.tasks[1]]
        real = m.apply_close

        def close(row, author):
            done = real(row, author)
            if done and row["task_id"] == "c":
                self.children.clear()
            return done

        self.show()
        self.assertEqual([r["task_id"] for r in self.saved()["candidates"]], ["p", "c"])
        with mock.patch.object(m, "apply_close", side_effect=close):
            self.assertEqual(m.main(["--apply", "--select", "1,2"]), 0)
        self.assertEqual([c[1] for c in self.writes() if c[1].endswith("/close")], ["/tasks/c/close", "/tasks/p/close"])

    def test_apply_without_number_or_with_json_closes_nothing(self):
        self.seed()
        for argv in (["--apply"], ["--apply", "--select", "1", "--json"]):
            with self.subTest(argv=argv):
                self.assertEqual(m.main(argv), 0)
                self.assertEqual(self.writes(), [])

    def test_decision_log_failure_does_not_stop(self):
        self.seed()
        self.show()
        self.log.side_effect = RuntimeError("db down")
        self.assertEqual(m.main(["--apply", "--select", "1"]), 0)
        self.assertIn("soft-fail", self.err.getvalue())

    def test_number_follows_task_id_and_publish_does_not_renumber(self):
        self.seed()  # 1=t1（medium）2=t2
        self.show()
        before = self.shown.read_text(encoding="utf-8")
        self.partner("P04_白浜設備")
        self.partner("P05_白浜設備")
        self.tasks.insert(0, {"id": "t0", "content": "白浜設備へ返事", "due": PAST})
        self.out.truncate(0)
        self.assertEqual(m.main(["--publish"]), 0)
        self.assertNotIn("#1", self.out.getvalue())
        self.assertEqual(m.main(["--apply", "--select", "1,9"]), 0)
        self.assertEqual([c[1] for c in self.writes()], ["/comments", "/tasks/t1/close"])
        self.assertIn("skip #9 保存した一覧に無い番号", self.out.getvalue())
        self.assertEqual(self.shown.read_text(encoding="utf-8"), before)

    def test_apply_skips_gone_and_changed(self):
        self.seed()
        self.show()
        self.tasks[0]["description"] = "追記"
        del self.tasks[1]
        self.assertEqual(m.main(["--apply", "--select", "1,2"]), 0)
        self.assertEqual(self.writes(), [])
        self.assertIn("skip #1 一覧の後で内容が変わった", self.out.getvalue())
        self.assertIn("skip #2 今の候補に無い", self.out.getvalue())

    def test_apply_needs_todays_list(self):
        self.seed()
        for content in (None, "{broken", json.dumps({"at": "2020-01-01T10:00:00+09:00", "candidates": []})):
            with self.subTest(content=content):
                if content is not None:
                    self.shown.parent.mkdir(parents=True, exist_ok=True)
                    self.shown.write_text(content, encoding="utf-8")
                self.assertEqual(m.main(["--apply", "--select", "1"]), 1)
                self.assertEqual(self.writes(), [])

    def test_keep_hides_until_changed(self):
        self.seed()
        m.main([])
        self.assertEqual(m.main(["--keep", "1"]), 0)
        self.assertEqual(self.writes(), [])
        m.main([])
        self.assertEqual([c["task_id"] for c in self.saved()["candidates"]], ["t2"])
        self.tasks[0]["description"] = "追記"
        m.main([])
        self.assertEqual([c["task_id"] for c in self.saved()["candidates"]], ["t1", "t2"])

    def test_keep_errors(self):
        self.assertEqual(m.main(["--keep", "1"]), 2)
        self.seed()
        m.main([])
        self.assertEqual(m.main(["--keep", "9"]), 1)

    def test_publish_excludes_held_and_hides_path(self):
        self.seed()
        self.sb.return_value = [{"target_id": "t2"}]
        self.assertEqual(m.main(["--publish"]), 0)
        self.assertEqual(self.writes(), [])
        body = self.sb.call_args.kwargs["body"]
        self.assertEqual(body["key"], m.SNAPSHOT_KEY)
        self.assertEqual([c["id"] for c in json.loads(body["value"])["cards"]], ["t1"])
        self.assertNotIn(str(self.root), body["value"])

    def test_publish_failure_returns_1(self):
        self.seed()
        self.sb.side_effect = RuntimeError("db down")
        self.assertEqual(m.main(["--publish"]), 1)
        self.assertIn("Nody へ置けませんでした", self.err.getvalue())

    def test_held_ids_window(self):
        self.sb.return_value = [{"target_id": 5}]
        self.assertEqual(m.nody_held_ids(self.sb, NOW), {"5"})
        self.assertEqual(self.sb.call_args.kwargs["params"]["decided_at"], "gte.2026-11-27T10:30:00+09:00")


if __name__ == "__main__":
    unittest.main()
