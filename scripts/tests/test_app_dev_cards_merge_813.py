#!/usr/bin/env python3
"""アプリ開発カード: 表確認は1件にまとめ、空カードは起票しない（ネットワーク不要・値は架空）。"""
from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_app_dev_cards_morning as cards  # noqa: E402
import jarvis_app_dev_todoist_sync as sync  # noqa: E402
import jarvis_todoist_api as api  # noqa: E402


def one(text: str, **kw) -> dict:
    got = cards.parse_cards(text, source="gmail", source_id="m1", **kw)
    assert len(got) == 1
    return got[0]


MATERIAL = "📎 Jarvis向け（材料）\n- アプリ: 見本アプリ\n- 知りたいこと: ①件数は合うか\n- 見る場所: 一覧\n- 返し方: 1行で\n"


def ui(app="見本アプリ", want="画面が開くか", week="2030-01-14"):
    return one(f"📎 Jarvis向け（表確認）\n- アプリ: {app}\n- 裏の怪しさ: {want}\n", week=week)


class ParseTests(unittest.TestCase):
    def test_material_question_is_read(self):
        c = one(MATERIAL)
        self.assertFalse(c["empty"])
        self.assertEqual(c["want"], "①件数は合うか")
        self.assertEqual((c["where"], c["done"]), ("一覧", "1行で"))

    def test_card_id_is_unchanged(self):
        """番号が変わると起票済みのカードが二重に起票される。"""
        raw = MATERIAL.strip()
        want_id = hashlib.sha1(f"材料|見本アプリ||—|{raw[:200]}".encode()).hexdigest()[:12]
        self.assertEqual(one(MATERIAL)["id"], want_id)

    def test_app_name_only_is_empty(self):
        for extra in ("", "- 欲しいもの: \n", "- リスク: 低\n- 知りたいこと: なし\n"):
            with self.subTest(extra=extra):
                self.assertTrue(one(f"📎 Jarvis向け（材料）\n- アプリ: 見本アプリ\n{extra}")["empty"])

    def test_unknown_heading_or_next_line_is_not_empty(self):
        for extra in ("- 調べ物: 件数\n", "- 知りたいこと:\n  ①件数\n"):
            with self.subTest(extra=extra):
                c = one(f"📎 Jarvis向け（材料）\n- アプリ: 見本アプリ\n{extra}")
                self.assertFalse(c["empty"])
                self.assertIn("件数", c["want"])

    def test_week(self):
        self.assertEqual(cards.week_of("2030-01-20_app_dev_cards_2030-01-14.md"), "2030-01-14")
        self.assertEqual(cards.week_of("m1"), "")


class SplitTests(unittest.TestCase):
    def test_empty_marked_and_old_week_first(self):
        empty = one("📎 Jarvis向け（材料）\n- アプリ: 見本アプリ\n")
        new, old = ui(want="b", week="2030-01-14"), ui(want="a", week="2030-01-07")
        state: dict = {}
        self.assertEqual(sync.split_empty([empty, new, old], state, mark=True), [old, new])
        self.assertEqual(state["todoist_by_card_id"][empty["id"]]["reason"], "empty_card")
        state = {}
        sync.split_empty([empty], state, mark=False)
        self.assertEqual(state, {})


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.posts: list[tuple[str, dict]] = []

    def run_register(self, card, tasks, req_error=None):
        def req(method, path, body=None, **kw):
            if req_error:
                raise req_error
            self.posts.append((path, body))
            return {}

        with mock.patch.object(api, "_load_yaml", return_value={}), mock.patch.object(
            api, "_use_lane_token"
        ), mock.patch.object(api, "_lane", return_value={}), mock.patch.object(
            api, "_project_for_lane", return_value={"project_id": "P"}
        ), mock.patch.object(api, "_paginate_results", return_value=tasks), mock.patch.object(
            api, "_req", side_effect=req
        ), mock.patch.object(sync, "create_todoist", return_value={"ok": True, "id": "NEW"}) as create:
            return sync.register_card(card, dry_run=False), create

    @staticmethod
    def task(card, tid="T1", added="2030-01-08"):
        return {"id": tid, "content": "🤖 " + sync.task_title(card), "description": sync.task_note(card), "added_at": added}

    def test_same_app_updates_latest_open_task(self):
        old, new = ui(want="前の用件", week="2030-01-07"), ui(app="見本アプリ（再送）", want="新しい用件")
        tasks = [self.task(old, "T0", "2030-01-01"), self.task(old, "T1", "2030-01-08")]
        res, create = self.run_register(new, tasks)
        create.assert_not_called()
        self.assertEqual((res["id"], res["merged"]), ("T1", True))
        self.assertEqual([p for p, _ in self.posts], ["/comments", "/tasks/T1"])
        self.assertIn("前の用件", self.posts[0][1]["content"])
        self.assertIn("新しい用件", self.posts[1][1]["content"])

    def test_other_app_or_none_creates(self):
        for tasks in ([], [self.task(ui(app="別アプリ"))]):
            res, create = self.run_register(ui(), tasks)
            create.assert_called_once()
            self.assertEqual(res["id"], "NEW")
        self.assertEqual(self.posts, [])

    def test_unnamed_app_is_not_merged(self):
        card = one("📎 Jarvis向け（表確認）\n- 裏の怪しさ: x\n")
        _, create = self.run_register(card, [self.task(card)])
        create.assert_called_once()

    def test_material_is_not_merged(self):
        _, create = self.run_register(one(MATERIAL), [self.task(ui())])
        create.assert_called_once()

    def test_older_week_does_not_overwrite(self):
        res, _ = self.run_register(ui(want="遅れて届いた", week="2030-01-07"), [self.task(ui())])
        self.assertTrue(res["merged"])
        self.assertEqual([p for p, _ in self.posts], ["/comments"])

    def test_same_card_is_not_written_twice(self):
        card = ui()
        self.run_register(card, [self.task(card)])
        self.assertEqual(self.posts, [])

    def test_api_failure_is_retried_later(self):
        res, create = self.run_register(ui(want="新"), [self.task(ui(want="前"))], req_error=SystemExit(1))
        self.assertFalse(res["ok"])
        create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
