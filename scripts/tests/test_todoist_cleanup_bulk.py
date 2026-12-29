from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_cleanup_bulk as b  # noqa: E402

TODAY = date(2026, 11, 17)
NOW = datetime(2026, 11, 17, 8, 0, tzinfo=timezone(timedelta(hours=9)))


def task(i, content, desc="", **kw):
    return {"id": str(i), "content": content, "description": desc, "labels": kw.pop("labels", ["スター起票"]), **kw}


DESC = "送信者：Bybit\n件名：強制決済\n日付：2026-07-10\n要件：残高を確認。※期限は経過済み。\nhttps://mail.google.com/mail/u/0/#all/abc\n起票元：スター付きメール"


class CleanupBulkTests(unittest.TestCase):
    def test_parse(self):
        p = b.parse_description(DESC)
        self.assertEqual(p["sender"], "Bybit")
        self.assertEqual(p["mail_date"], "2026-07-10")
        self.assertTrue(p["gmail_url"].startswith("https://mail.google.com/"))

    def test_suggest(self):
        self.assertEqual(b.suggest("残高を確認", b.parse_description(DESC))[0], "close")
        promo = b.parse_description("送信者：X\n件名：セミナーのご案内\n要件：イベント案内。")
        self.assertEqual(b.suggest("内容を確認", promo)[0], "drop")
        money = b.parse_description("送信者：X\n件名：Re\n要件：入金されたか確認する。")
        self.assertEqual(b.suggest("着金を確認", money)[0], "keep")

    def test_snapshot_filters(self):
        tasks = [
            task(1, "A", DESC, due={"date": "2026-11-16"}),
            task(2, "B", DESC, due={"date": "2026-11-20"}),  # 日を変えた → まだ出さない
            task(3, "C", DESC, labels=["他"]),
            task(4, "D", DESC, due={"date": "2026-11-17"}),  # 残すで保留
            task(5, "E", DESC, parent_id="1"),
            task(6, "F", DESC, checked=True),
        ]
        s = b.build_snapshot(tasks=tasks, held={"4"}, today=TODAY, now=NOW)
        self.assertEqual([c["id"] for c in s["cards"]], ["1"])
        self.assertEqual(s["cards"][0]["age_days"], 130)

    # ---- 判断とやる事を分ける ----
    def test_ai_side(self):
        self.assertTrue(b.is_ai_side(task(1, "🤖 調べる")))
        self.assertTrue(b.is_ai_side(task(2, "A", labels=["要Jarvis連携"])))
        self.assertTrue(b.is_ai_side(task(3, "A", labels=["AIへ", "やる事"])))
        self.assertTrue(b.is_ai_side(task(4, "A", "担当：ジャービス\n要件：x")))
        self.assertFalse(b.is_ai_side(task(5, "A", "担当：松野\n要件：x")))
        cards = [{"id": "1"}, {"id": "2"}, {"id": "5"}]
        by_id = {"1": task(1, "🤖 x"), "2": task(2, "B"), "5": task(5, "C", labels=["要Jarvis連携"])}
        kept, n = b.split_ai_side(cards, by_id)
        self.assertEqual([c["id"] for c in kept], ["2"])
        self.assertEqual(n, 2)

    def test_next_step_text(self):
        d = b.with_next_step("送信者：X\n要件：y", "返信する")
        self.assertEqual(d.splitlines()[0], "次の一手: 返信する")
        self.assertEqual(b.next_step_of(d), "返信する")
        d2 = b.with_next_step(d, "電話する")  # 二重にしない
        self.assertEqual(d2.splitlines()[0], "次の一手: 電話する")
        self.assertEqual(d2.count("次の一手:"), 1)
        self.assertEqual(b.with_next_step("", "x"), "次の一手: x")

    def test_action_items_and_not_in_judgement(self):
        tasks = [
            task(1, "A", DESC, labels=["スター起票", "やる事"], due={"date": "2026-11-18"}),
            task(2, "B", "次の一手: 電話\n要件：z", labels=["やる事", "AIへ"], due={"date": "2026-11-17"}),
            task(3, "C", DESC, labels=["やる事"], checked=True),
        ]
        acts = b.action_items(tasks)
        self.assertEqual([a["id"] for a in acts], ["2", "1"])
        self.assertEqual(acts[0]["who"], "ai")
        self.assertEqual(acts[0]["next_step"], "電話")
        held = {str(t["id"]) for t in tasks if b.has_action_label(t)}  # snapshot() が held に足す
        s = b.build_snapshot(tasks=tasks, held=held, today=TODAY, now=NOW)
        self.assertEqual(s["cards"], [])

    def test_recheck_only_after_two_windows(self):
        t = task(1, "A", "次の一手: 電話", labels=["やる事"], due={"date": "2026-11-10"})
        rec = {"1": {"payload": {"due": "2026-11-10", "window_days": 3}}}
        # 期日 11/10 + 1回分3日 = 11/13 を過ぎたら（2回過ぎた）
        self.assertEqual(len(b.recheck_cards([t], rec, today=date(2026, 11, 14))), 1)
        self.assertEqual(b.recheck_cards([t], rec, today=date(2026, 11, 13)), [])  # まだ1回目の延長内
        self.assertEqual(b.recheck_cards([t], rec, today=date(2026, 11, 10)), [])
        # 日を変えていた（記録の期日と違う）なら手付かずではない
        moved = task(1, "A", "", labels=["やる事"], due={"date": "2026-11-20"})
        self.assertEqual(b.recheck_cards([moved], rec, today=date(2026, 12, 30)), [])
        # やる事ラベルが無い・期日なしは戻さない
        self.assertEqual(b.recheck_cards([task(2, "B", labels=["他"], due={"date": "2026-11-01"})], {}, today=TODAY), [])
        self.assertEqual(b.recheck_cards([task(3, "C", labels=["やる事"])], {}, today=TODAY), [])
        c = b.recheck_cards([t], rec, today=date(2026, 11, 14))[0]
        self.assertEqual(c["origin"], "recheck")
        self.assertEqual(c["next_step"], "電話")

    def test_apply_keep_to_action_and_close_only(self):
        calls = []

        class Fake:
            @staticmethod
            def todoist(path, method="GET", body=None):
                calls.append((method, path, body))
                if path.startswith("comments?"):
                    return {"results": []}
                if method == "GET":
                    return {"labels": ["スター起票", "AIへ"], "description": "要件：y"}
                return {}

        orig = b._io
        b._io = lambda: Fake
        try:
            row = {"target_id": "9", "action": "keep_to_action", "payload": {"due": "2026-12-14", "next_step": "返信する", "who": "self"}}
            self.assertEqual(b.apply_one(row, dry=False), "ok")
            post = [c for c in calls if c[0] == "POST"][0]
            self.assertEqual(post[1], "tasks/9")
            self.assertIn("やる事", post[2]["labels"])
            self.assertNotIn("AIへ", post[2]["labels"])  # 自分に切り替えたら外す
            self.assertEqual(post[2]["due_date"], "2026-12-14")
            self.assertTrue(post[2]["description"].startswith("次の一手: 返信する"))
            calls.clear()
            b.apply_one({**row, "payload": {**row["payload"], "who": "ai"}}, dry=False)
            self.assertIn("AIへ", [c for c in calls if c[0] == "POST"][0][2]["labels"])
            calls.clear()
            # やめる（close_only）は削除せず完了
            self.assertEqual(b.apply_one({"target_id": "9", "action": "drop", "payload": {"close_only": True}}, dry=False), "ok")
            self.assertEqual([(m, p.split("?")[0]) for m, p, _ in calls],
                             [("GET", "comments"), ("POST", "comments"), ("POST", "tasks/9/close")])
            self.assertFalse(any(c[0] == "DELETE" for c in calls))
        finally:
            b._io = orig

    def test_close_leak_keeps_parent_with_open_child(self):
        calls = []
        kids = [{"id": "c1", "parent_id": "9"}]

        class Fake:
            @staticmethod
            def todoist(path, method="GET", body=None):
                calls.append((method, path))
                if path.startswith("comments?"):
                    return {"results": []}
                return {"results": kids} if method == "GET" else {}

        orig = b._io
        b._io = lambda: Fake
        try:
            row = {"target_id": "9", "action": "close", "payload": {"origin": "close_leak"}}
            self.assertEqual(b.apply_one(row, dry=False), "has_children")
            self.assertFalse([c for c in calls if c[0] == "POST"])
            kids.clear()
            self.assertEqual(b.apply_one(row, dry=False), "ok")
            self.assertIn(("POST", "tasks/9/close"), calls)
        finally:
            b._io = orig

    def test_owner_answer_comment_then_close_without_duplicate(self):
        comments, calls, fail = [], [], {"post": True}

        class Fake:
            @staticmethod
            def permalink(channel, ts):
                return f"https://example.slack.com/archives/{channel}/p{ts.replace('.', '')}"

            @staticmethod
            def todoist(path, method="GET", body=None):
                calls.append((method, path.split("?")[0]))
                if path.startswith("comments?"):
                    return {"results": list(comments), "next_cursor": None}
                if path == "comments":
                    if fail["post"]:
                        raise OSError("down")
                    comments.append({"content": body["content"]})
                return {}

        row = {"id": 2936, "target_id": "9", "action": "close", "decided_at": "2026-12-29T23:15:00+00:00",
               "payload": {"origin": "318_watch", "bulk": True, "ask_id": "wa-0000000000000001",
                           "ref": "slack:T0AAA:D0BBB::1797990046.573099"}}
        orig = b._io
        b._io = lambda: Fake
        try:
            self.assertTrue(b.apply_one(row, dry=False).startswith("failed"))  # 書けなければ閉じない
            self.assertNotIn(("POST", "tasks/9/close"), calls)
            fail["post"] = False
            self.assertEqual(b.apply_one(row, dry=False), "ok")
            self.assertLess(calls.index(("POST", "comments")), calls.index(("POST", "tasks/9/close")))
            self.assertEqual(comments[0]["content"], "【完了】本人回答（済み）・2026-12-30 08:15 JST・参照 wa-0000000000000001 "
                             "https://example.slack.com/archives/D0BBB/p1797990046573099")
            self.assertEqual(b.apply_one(row, dry=False), "ok")  # 閉じるのに失敗した後のやり直し
            self.assertEqual(len(comments), 1)
            # /313/bulk の「やめる」は owner_decisions の番号で
            b.apply_one({"id": 2940, "target_id": "9", "action": "drop", "decided_at": "2026-12-30T01:00:00+00:00",
                         "payload": {"origin": "318", "bulk": True, "close_only": True}}, dry=False)
            self.assertEqual(comments[1]["content"], "【完了】本人回答（やめる）・2026-12-30 10:00 JST・参照 owner_decisions #2940")
            # 317 と 318 はこの1行を人のコメントとして扱わない
            import jarvis_todoist_318_triage as tr
            import jarvis_todoist_webhook_handle as hook

            self.assertTrue(hook.is_agent_comment(comments[0]["content"]))
            self.assertTrue(tr._ignored_comment(comments[0]))
        finally:
            b._io = orig


if __name__ == "__main__":
    unittest.main()
