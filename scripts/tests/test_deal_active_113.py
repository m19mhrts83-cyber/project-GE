#!/usr/bin/env python3
"""113 #deal-active 書き込み（実装①）の単体テスト（ネットワーク不要）。"""
from __future__ import annotations

import datetime as dt
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import kurashift_deal_active_113 as m  # noqa: E402

TODAY = dt.date(2026, 11, 6)


def setUpModule():
    # 既存のテストは「SLACK_CHANNEL_PURCHASE が空＝今までどおり」の確認を兼ねる
    p = mock.patch.dict(os.environ, {m.PURCHASE_CHANNEL_ENV: "", "KURASHIFT_SUMMARY_TOKEN": ""})
    p.start()
    unittest.addModuleCleanup(p.stop)


def deal(status="viewing", **sj):
    return {
        "id": "d1",
        "title": "見本 架空町 戸建",
        "status": status,
        "area": "見本市",
        "price_man": 500,
        "updated_at": "2026-11-01T10:00:00+09:00",
        "summary_json": sj,
    }


class FakeTable:
    def __init__(self, sb, name):
        self.sb, self.name, self.filters, self.payload = sb, name, [], None

    def select(self, *_a, **_k):
        return self

    def in_(self, col, vals):
        self.filters.append(("in", col, vals))
        return self

    def eq(self, col, val):
        self.filters.append(("eq", col, val))
        return self

    def order(self, *_a, **_k):
        return self

    def filter(self, col, op, val):
        self.filters.append(("json", col, val))
        return self

    def limit(self, *_a):
        return self

    def range(self, *_a):
        return self

    def update(self, payload):
        self.payload = payload
        return self

    def execute(self):
        class R:
            pass

        r = R()
        if self.payload is not None:
            self.sb.updates.append((self.filters, self.payload))
            r.data = []
            return r
        if self.name == "kurashift_re_deals":
            rows = self.sb.deals
            for kind, col, val in self.filters:
                if kind == "json":  # summary_json->slack_deal_active->>state
                    rows = [x for x in rows if ((x.get("summary_json") or {}).get("slack_deal_active") or {}).get("state") == val]
                    continue
                rows = [x for x in rows if (x.get(col) in val if kind == "in" else x.get(col) == val)]
            r.data = rows
        else:
            r.data = []
        return r


class FakeSB:
    def __init__(self, deals):
        self.deals, self.updates = deals, []

    def table(self, name):
        return FakeTable(self, name)


class FakeSlack:
    def __init__(self, channel="COLD", log=None):
        self.channel, self.calls, self.log = channel, [], [] if log is None else log

    def at(self, channel):
        other = FakeSlack(channel, self.log)
        other.calls = self.calls
        return other

    def post(self, payload, thread_ts=None):
        self.log.append((self.channel, "post", thread_ts))
        self.calls.append(("post", thread_ts, payload))
        return "111.222"

    def update(self, ts, payload):
        self.log.append((self.channel, "update", ts))
        self.calls.append(("update", ts, payload))

    def delete(self, ts):
        self.log.append((self.channel, "delete", ts))
        self.calls.append(("delete", ts, None))

    def replies(self, ts):
        return [{"ts": "r1", "bot_id": "B1"}, {"ts": "r2", "user": "U1"}]


class TargetTests(unittest.TestCase):
    def test_statuses(self):
        self.assertFalse(m.is_target(deal("viewing")))  # 自動昇格の内見候補は写さない
        self.assertFalse(m.is_target(deal("viewing", viewing={"step": "candidate"})))
        self.assertTrue(m.is_target(deal("viewing", viewing={"step": "requested"})))
        self.assertTrue(m.is_target(deal("viewing", viewing={"verdict": "go"})))
        self.assertTrue(m.is_target(deal("viewing", slack_deal_active={"ts": "1.2", "state": "active"})))
        self.assertFalse(m.is_target(deal("viewing", slack_deal_active={"ts": "1.2", "state": "closed"})))
        self.assertTrue(m.is_target(deal("offer")))
        self.assertTrue(m.is_target(deal("loan")))
        self.assertFalse(m.is_target(deal("info")))
        self.assertFalse(m.is_target(deal("passed")))
        self.assertFalse(m.is_target(deal("purchased")))

    def test_pursue_info(self):
        self.assertTrue(m.is_target(deal("info", pursue=True)))
        self.assertTrue(m.is_target(deal("info", pursue_at="2026-11-01")))
        self.assertFalse(m.is_target(deal("info", pursue=True, pursue_exclude=True)))


class StageTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(m.stage_label(deal("viewing")), "内見候補")
        self.assertEqual(m.stage_label(deal("viewing", viewing={"step": "scheduled"})), "内見日確定")
        self.assertEqual(m.stage_label(deal("offer", acquisition={"stage": "offer_submitted"})), "買付提出")
        self.assertEqual(m.stage_label(deal("loan")), "融資")
        self.assertEqual(m.stage_label(deal("info", pursue=True)), "フォロー中")

    def test_parent_has_four_lines_and_link(self):
        text = m.build_parent(deal("viewing"))["blocks"][0]["text"]["text"]
        self.assertIn("段階: 内見候補", text)
        self.assertIn("次の一手:", text)
        self.assertIn("期限:", text)
        self.assertIn("realestate/deals?deal=d1", text)


class PlanTests(unittest.TestCase):
    def test_new_deal_is_posted(self):
        acts = m.plan_actions(deal(), today=TODAY, moved=None)
        self.assertEqual(acts[0]["kind"], "post")
        self.assertEqual(acts[-1]["kind"], "save")

    def test_unchanged_is_noop(self):
        d = deal(slack_deal_active={"ts": "1.1", "stage_key": "viewing:candidate", "last_moved_at": "2026-11-01"})
        moved = m.parse_ts("2026-11-01T10:00:00+09:00")
        self.assertEqual(m.plan_actions(d, today=TODAY, moved=moved), [])

    def test_stage_change_updates_and_replies(self):
        d = deal(viewing={"step": "scheduled"}, slack_deal_active={"ts": "1.1", "stage_key": "viewing:candidate"})
        kinds = [a["kind"] for a in m.plan_actions(d, today=TODAY, moved=None)]
        self.assertEqual(kinds[:2], ["update", "reply"])

    def test_closed_is_left_alone(self):
        d = deal(slack_deal_active={"ts": "1.1", "state": "closed"})
        self.assertEqual(m.plan_actions(d, today=TODAY, moved=None), [])

    def test_checklist_eve_once(self):
        v = {"step": "scheduled", "date": "2026-11-07"}
        d = deal(viewing=v, slack_deal_active={"ts": "1.1", "stage_key": "viewing:scheduled"})
        self.assertIn("checklist", [a["kind"] for a in m.plan_actions(d, today=TODAY, moved=None)])
        d2 = deal(viewing=v, slack_deal_active={"ts": "1.1", "stage_key": "viewing:scheduled", "checklist_sent_for": "2026-11-07"})
        self.assertNotIn("checklist", [a["kind"] for a in m.plan_actions(d2, today=TODAY, moved=None)])

    def test_next_check_is_14_days_after_move(self):
        acts = m.plan_actions(deal(), today=TODAY, moved=m.parse_ts("2026-11-01T10:00:00+09:00"))
        st = m.next_state({}, acts, ts="9.9", today=TODAY)
        self.assertEqual(st["next_check_at"], "2026-11-15")
        self.assertEqual(st["ts"], "9.9")
        self.assertEqual(st["channel"], m.DEAL_ACTIVE_CHANNEL)

    def test_last_moved_takes_latest(self):
        got = m.last_moved_at(deal(), ["2026-11-03T00:00:00Z"], ["2026-11-04T12:00:00+09:00"])
        self.assertEqual(got.astimezone(m.JST).date().isoformat(), "2026-11-04")


class RunTests(unittest.TestCase):
    def test_apply_saves_ts_without_touching_updated_at(self):
        sb = FakeSB([deal("viewing", viewing={"step": "requested"}), deal("passed") | {"id": "d2"}])
        slack = FakeSlack()
        c = m.run(sb, slack, today=TODAY, apply=True, only=None)
        self.assertEqual(c["posted"], 1)
        self.assertEqual(len(sb.updates), 1)
        payload = sb.updates[0][1]
        self.assertNotIn("updated_at", payload)
        self.assertEqual(payload["summary_json"]["slack_deal_active"]["ts"], "111.222")

    def test_dry_run_writes_nothing(self):
        sb = FakeSB([deal("viewing", viewing={"step": "requested"})])
        m.run(sb, FakeSlack(), today=TODAY, apply=False, only=None)
        self.assertEqual(sb.updates, [])

    def test_max_posts_defers(self):
        sb = FakeSB([deal("viewing", viewing={"step": "requested"}) | {"id": f"d{i}"} for i in range(3)])
        c = m.run(sb, FakeSlack(), today=TODAY, apply=False, only=None, max_posts=2)
        self.assertEqual(c["posted"], 2)
        self.assertEqual(c["deferred"], 1)


class AskTests(unittest.TestCase):
    def test_sig_matches_ts_side(self):
        # apps/jarvis-dashboard/tests/dealActive113.test.mjs と同じ値
        v = m.d113_value("s3cret", "pass", "11111111-2222-3333-4444-555555555555")
        self.assertEqual(v, "d113:pass:11111111-2222-3333-4444-555555555555:52900d74dc")

    def test_due_rules(self):
        self.assertTrue(m.is_due(deal(slack_deal_active={"ts": "1", "next_check_at": "2026-11-06"}), TODAY))
        self.assertFalse(m.is_due(deal(slack_deal_active={"ts": "1", "next_check_at": "2026-11-07"}), TODAY))
        self.assertFalse(m.is_due(deal(slack_deal_active={"ts": "1", "next_check_at": "2026-11-01", "state": "closed"}), TODAY))
        self.assertFalse(m.is_due(deal(slack_deal_active={"next_check_at": "2026-11-01"}), TODAY))

    def test_card_has_four_buttons_per_deal(self):
        d = deal(slack_deal_active={"ts": "1", "last_moved_at": "2026-10-20"})
        card = m.build_ask_card([d], TODAY, "s3cret")
        acts = [b for b in card["blocks"] if b["type"] == "actions"]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["block_id"], "d113_d1")
        self.assertEqual([e["action_id"] for e in acts[0]["elements"]], ["d113_continue", "d113_hold", "d113_pass", "d113_done"])
        self.assertIn("17日動きなし", card["blocks"][2]["text"]["text"])

    def test_asked_state_rechecks_next_week(self):
        st = m.asked_state({"ts": "1", "asked_count": 1}, TODAY, "9.9")
        self.assertEqual(st["state"], "needs_check")
        self.assertEqual(st["asked_count"], 2)
        self.assertEqual(st["next_check_at"], "2026-11-13")
        self.assertEqual(st["ask_card_ts"], "9.9")

    def test_sync_never_shortens_button_extension(self):
        acts = [{"kind": "save", "stage_key": "viewing:candidate", "last_moved_at": "2026-11-06"}]
        st = m.next_state({"ts": "1", "state": "hold", "next_check_at": "2026-12-06"}, acts, ts=None, today=TODAY)
        self.assertEqual(st["next_check_at"], "2026-12-06")
        self.assertEqual(st["state"], "hold")

    def test_run_ask_posts_one_card_and_saves(self):
        due = deal(slack_deal_active={"ts": "1", "next_check_at": "2026-11-01", "last_moved_at": "2026-10-20"})
        sb = FakeSB([due, deal() | {"id": "d2"}])
        slack = FakeSlack()
        c = m.run_ask(sb, slack, today=TODAY, apply=True, secret="s3cret")
        self.assertEqual(c["asked"], 1)
        self.assertEqual(len(slack.calls), 1)
        self.assertEqual(len(sb.updates), 1)


class LifecycleTests(unittest.TestCase):
    def test_dormant_after_two_asks_and_30_days(self):
        st = {"ts": "1", "stage_key": "viewing:candidate", "state": "needs_check", "asked_count": 2, "last_moved_at": "2026-10-01"}
        moved = m.parse_ts("2026-10-01T10:00:00+09:00")
        kinds = [a["kind"] for a in m.plan_actions(deal(slack_deal_active=st), today=TODAY, moved=moved)]
        self.assertIn("dormant", kinds)
        st1 = dict(st, asked_count=1)
        kinds1 = [a["kind"] for a in m.plan_actions(deal(slack_deal_active=st1), today=TODAY, moved=moved)]
        self.assertNotIn("dormant", kinds1)

    def test_dormant_wakes_on_move(self):
        st = {"ts": "1", "stage_key": "viewing:candidate", "state": "dormant", "last_moved_at": "2026-10-01"}
        acts = m.plan_actions(deal(slack_deal_active=st), today=TODAY, moved=m.parse_ts("2026-11-05T10:00:00+09:00"))
        self.assertEqual([a["kind"] for a in acts][:2], ["update", "reply"])
        self.assertEqual(m.next_state(st, acts, ts=None, today=TODAY)["state"], "active")

    def test_user_owned_thread_is_never_rewritten(self):
        st = {"ts": "1", "stage_key": "viewing:candidate", "posted_by": "user"}
        d = deal(viewing={"step": "scheduled"}, slack_deal_active=st)
        kinds = [a["kind"] for a in m.plan_actions(d, today=TODAY, moved=None)]
        self.assertNotIn("update", kinds)
        self.assertIn("reply", kinds)

    def test_closed_shows_then_deletes_after_7_days(self):
        st = {"ts": "1", "state": "closed", "closed_at": "2026-11-01", "closed_reason": "pass"}
        self.assertEqual(m.plan_closed(deal(slack_deal_active=st), dt.date(2026, 11, 2)), ["show_closed"])
        st2 = dict(st, closed_shown=True)
        self.assertEqual(m.plan_closed(deal(slack_deal_active=st2), dt.date(2026, 11, 7)), [])
        self.assertEqual(m.plan_closed(deal(slack_deal_active=st2), dt.date(2026, 11, 8)), ["delete"])
        self.assertEqual(m.plan_closed(deal(slack_deal_active=dict(st2, deleted_at="2026-11-08")), dt.date(2026, 11, 9)), [])

    def test_user_owned_closed_is_kept(self):
        st = {"ts": "1", "state": "closed", "closed_at": "2026-11-01", "closed_shown": True, "posted_by": "user"}
        self.assertEqual(m.plan_closed(deal(slack_deal_active=st), dt.date(2026, 11, 20)), [])

    def test_run_closed_deletes_only_bot_messages(self):
        st = {"ts": "1", "state": "closed", "closed_at": "2026-10-01", "closed_shown": True}
        sb = FakeSB([deal("passed", slack_deal_active=st)])
        slack = FakeSlack()
        c = m.run_closed(sb, slack, today=TODAY, apply=True)
        self.assertEqual(c["deleted"], 1)
        self.assertEqual([x[1] for x in slack.calls if x[0] == "delete"], ["r1", "1"])
        self.assertEqual(sb.updates[0][1]["summary_json"]["slack_deal_active"]["deleted_at"], TODAY.isoformat())


class LinkManualTests(unittest.TestCase):
    def test_pick_newest_links_latest_duplicate(self):
        import tempfile

        a = deal("viewing") | {"id": "old", "created_at": "2026-10-01T00:00:00Z"}
        b = deal("viewing") | {"id": "new", "created_at": "2026-10-20T00:00:00Z"}
        sb = FakeSB([a, b])
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            f.write('threads:\n  - label: x\n    ts: "1.2"\n    match: ["架空町"]\n    pick: newest\n')
        c = m.run_link_manual(sb, today=TODAY, apply=True, path=f.name)
        self.assertEqual(c["linked"], 1)
        self.assertIn(("eq", "id", "new"), sb.updates[0][0])

    def test_price_narrows_match(self):
        a = deal("viewing") | {"id": "a", "price_man": 500}
        b = deal("viewing") | {"id": "b", "price_man": 980}
        self.assertEqual([d["id"] for d in m.match_manual({"match": ["架空町"]}, [a, b])], ["a", "b"])
        self.assertEqual([d["id"] for d in m.match_manual({"match": ["架空町"], "price_man": 500}, [a, b])], ["a"])

    def test_example_is_empty(self):
        import yaml

        with open(m.MANUAL_LINKS_EXAMPLE, encoding="utf-8") as f:
            self.assertEqual(yaml.safe_load(f), {"threads": []})

    def test_real_file_ts_format_if_present(self):
        import yaml

        path = m.manual_links_path() if not os.environ.get("DEAL_ACTIVE_MANUAL_PATH") else None
        if path is None:
            self.skipTest("非公開の設定がこの環境に無い")
        with open(path, encoding="utf-8") as f:
            entries = (yaml.safe_load(f) or {}).get("threads") or []
        for e in entries:
            self.assertRegex(str(e["ts"]), r"^\d{10}\.\d{6}$")

    def test_missing_config_runs_empty(self):
        import tempfile

        sb = FakeSB([deal("viewing")])
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"DEAL_ACTIVE_MANUAL_PATH": "", "PRIVATE_DATA_REPO_DIR": d}), \
                mock.patch.object(m, "REPO_ROOT", d):
            self.assertIsNone(m.manual_links_path())
            c = m.run_link_manual(sb, today=TODAY, apply=True)
        self.assertEqual(c, {"linked": 0, "already": 0, "unmatched": 0, "ambiguous": 0})
        self.assertEqual(sb.updates, [])

    def test_env_path_used_and_missing_env_file_stops(self):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            f.write("threads: []\n")
        try:
            with mock.patch.dict(os.environ, {"DEAL_ACTIVE_MANUAL_PATH": f.name}):
                self.assertEqual(m.manual_links_path(), f.name)
        finally:
            os.unlink(f.name)
        with mock.patch.dict(os.environ, {"DEAL_ACTIVE_MANUAL_PATH": f.name}):
            with self.assertRaises(FileNotFoundError):
                m.manual_links_path()

    def test_link_only_unique_match(self):
        import tempfile, os

        cfg = "threads:\n  - {label: a, ts: '1.1', match: ['架空町']}\n  - {label: b, ts: '2.2', match: ['市']}\n  - {label: c, ts: '3.3', skip: true}\n"
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            f.write(cfg)
        try:
            d1 = deal("viewing") | {"id": "d1", "title": "見本市架空町 戸建"}
            d2 = deal("viewing") | {"id": "d2", "title": "例示市仮町 戸建"}
            sb = FakeSB([d1, d2])
            c = m.run_link_manual(sb, today=TODAY, apply=True, path=f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(c["linked"], 1)
        self.assertEqual(c["ambiguous"], 1)
        st = sb.updates[0][1]["summary_json"]["slack_deal_active"]
        self.assertEqual(st["posted_by"], "user")
        self.assertEqual(st["next_check_at"], TODAY.isoformat())


BUY = "C0NEWTEST1"


class MetaSB(FakeSB):
    """席（sync_meta）も覚える偽の DB。書いた案件はその場で反映する。"""

    def __init__(self, deals):
        super().__init__(deals)
        self.meta = {}

    def table(self, name):
        from test_purchase_route_20261229 import Q

        return Q(self, name) if name == "sync_meta" else super().table(name)

    def state(self, i):
        for filters, payload in self.updates:
            for d in self.deals:
                if ("eq", "id", d["id"]) in filters:
                    d.update(payload)
        self.updates = []
        return next(d for d in self.deals if d["id"] == i)["summary_json"].get(m.SJ_KEY)


class PurchaseChannelTests(unittest.TestCase):
    """アイテム740 PR4: 保存した channel＋ts の組で動かし、新しい物だけ #物件購入 に1物件1本。"""

    def setUp(self):
        import jarvis_purchase_route as route

        self.new_posts, self.board = [], None
        env = {m.PURCHASE_CHANNEL_ENV: BUY, "SLACK_OWNER_USER_ID": "UOWNER"}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(route, "slack_post", self.parent),
                  mock.patch.object(m.time, "sleep"), mock.patch.object(m, "fetch_board", lambda: self.board)):
            p.start()
            self.addCleanup(p.stop)

    def parent(self, ch, thread_ts, text, blocks, agent=""):
        self.new_posts.append((ch, thread_ts, agent, blocks[0]["text"]["text"]))
        return f"{len(self.new_posts)}.5"

    def off(self):
        return mock.patch.dict(os.environ, {m.PURCHASE_CHANNEL_ENV: ""})

    def sync(self, sb, **kw):
        slack = FakeSlack()
        return m.run(sb, slack, today=TODAY, apply=kw.pop("apply", True), only=None, **kw), slack

    def replied(self, i="r", **kw):
        return deal("viewing") | {"id": i, "inquiry_status": "has_reply"} | kw

    def test_replied_deals_only_when_channel_is_set(self):
        d = self.replied()
        self.assertTrue(m.is_target(d))
        self.assertEqual((m.stage_label(d), m.stage_key(d)), ("返事あり", "viewing:replied"))
        self.assertTrue(m.is_target(self.replied(status="info")))
        self.assertFalse(m.is_target(self.replied(status="passed")))
        self.assertFalse(m.is_target(self.replied(summary_json={"pursue_exclude": True})))
        self.assertFalse(m.is_target(self.replied(summary_json={"property_gate": {"decision": "no"}})))
        with self.off():
            self.assertFalse(m.is_target(d))
            self.assertEqual(m.stage_key(d), "viewing:candidate")

    def test_new_thread_opens_once_in_purchase_channel(self):
        sb = MetaSB([self.replied()])
        c, slack = self.sync(sb)
        self.assertEqual((c["posted"], c["error"], slack.calls), (1, 0, []))
        ch, thread, agent, text = self.new_posts[0]
        self.assertEqual((ch, thread, agent), (BUY, "", "113"))
        self.assertIn("期限: 期限なし", text)
        st = sb.state("r")
        self.assertEqual((st["channel"], st["ts"]), (BUY, "1.5"))
        # 記録が消えても、席があるので2本目は立たない
        sb.deals[0]["summary_json"] = {}
        c, slack = self.sync(sb)
        self.assertEqual((len(self.new_posts), c.get("joined")), (1, 1))
        self.assertEqual(slack.log, [(BUY, "update", "1.5")])

    def test_dry_run_takes_no_seat(self):
        sb = MetaSB([self.replied()])
        self.sync(sb, apply=False)
        self.assertEqual((sb.meta, sb.updates, self.new_posts), ({}, [], []))

    def test_old_thread_stays_in_its_channel(self):
        d = deal("viewing", viewing={"step": "scheduled"}, slack_deal_active={"ts": "1.1", "channel": "COLD", "stage_key": "viewing:requested"})
        sb = MetaSB([d])
        _, slack = self.sync(sb)
        self.assertEqual(slack.log, [("COLD", "update", "1.1"), ("COLD", "post", "1.1")])
        self.assertEqual((self.new_posts, sb.state("d1")["channel"]), ([], "COLD"))

    def test_saved_channel_is_used_even_when_variable_is_empty(self):
        d = deal("viewing", viewing={"step": "scheduled"}, slack_deal_active={"ts": "7.7", "channel": BUY, "stage_key": "viewing:requested"})
        with self.off():
            _, slack = self.sync(MetaSB([d]))
        self.assertEqual({x[0] for x in slack.log}, {BUY})

    def test_seat_taken_by_another_job_waits(self):
        import jarvis_purchase_thread as pt

        sb = MetaSB([self.replied()])
        pt.claim_thread(sb, "r")
        c, _ = self.sync(sb)
        self.assertEqual((c["deferred"], c["error"], self.new_posts), (1, 0, []))

    def test_human_parent_is_not_rewritten(self):
        url = {"listing_url": "https://portal.example.com/kodate/1"}
        old = deal("viewing", **url, slack_deal_active={"ts": "5.5", "channel": BUY, "state": "closed", "posted_by": "user", "closed_shown": True}) | {"id": "a"}
        new = deal("offer", **url) | {"id": "b"}
        sb = MetaSB([old, new])
        c, slack = self.sync(sb)
        self.assertEqual((c["joined"], slack.log, self.new_posts), (1, [], []))
        self.assertEqual((sb.state("b")["ts"], sb.state("b")["posted_by"]), ("5.5", "user"))

    def test_one_row_per_property(self):
        url = {"listing_url": "https://portal.example.com/kodate/1"}

        def go(*rows):
            import jarvis_purchase_thread as pt

            return [d["id"] for d in m.one_per_property([r for r in rows if m.is_target(r)], pt.group_deals(rows))]

        a, b = self.replied("a", summary_json=dict(url)), self.replied("b", summary_json=dict(url))
        self.assertEqual(len(go(a, b)), 1)
        offer = deal("offer", **url) | {"id": "z"}
        self.assertEqual(go(a, offer), ["z"])
        live = self.replied("l", summary_json={**url, m.SJ_KEY: {"ts": "1.1", "state": "active"}})
        self.assertEqual(go(a, live), ["l"])
        # 閉じた・見送った物件は、返事だけでは開き直さない。買付に進めた時は開く
        closed = deal("viewing", **url, slack_deal_active={"ts": "1.1", "state": "closed"}) | {"id": "c"}
        passed = deal("passed", **url) | {"id": "p"}
        self.assertEqual((go(a, closed), go(a, passed), go(offer, closed)), ([], [], ["z"]))

    def test_parent_uses_star_board_and_follows_changes(self):
        sb = MetaSB([self.replied()])
        self.board = {"r": {"text": "机上の確認をする", "owner": "ワムウ", "due": "2026-11-09"}}
        self.sync(sb)
        text = self.new_posts[0][3]
        for want in ("担当: ワムウ", "次の一手: 机上の確認をする", "期限: 2026-11-09"):
            self.assertIn(want, text)
        sb.state("r")
        _, slack = self.sync(sb)
        self.assertEqual(slack.log, [])
        self.board = {"r": {"text": "鍵の番号は 4649", "owner": "松野さん", "due": None}}
        _, slack = self.sync(sb)
        self.assertEqual(slack.log, [(BUY, "update", "1.5")])  # 知らせは出さず親だけ直す
        body = slack.calls[0][2]["blocks"][0]["text"]["text"]
        self.assertIn("期限なし", body)
        self.assertNotIn("4649", body)
        sb.state("r")
        self.board = None  # 読めない日は書き直さない
        self.assertEqual(self.sync(sb)[1].log, [])

    def test_monday_card_goes_into_each_property_thread(self):
        def due(i, ch):
            return deal(slack_deal_active={"ts": f"{i}.1", "channel": ch, "next_check_at": "2026-11-01", "last_moved_at": "2026-10-20"}) | {"id": f"d{i}"}

        sb = MetaSB([due(1, "COLD"), due(2, "COLD"), due(3, BUY), due(4, BUY)])
        slack = FakeSlack()
        c = m.run_ask(sb, slack, today=TODAY, apply=True, secret="s", stall_line="見回り: 見本")
        self.assertEqual((c, len(sb.updates)), ({"asked": 4, "error": 0}, 4))
        self.assertEqual(slack.log, [("COLD", "post", None), (BUY, "post", "3.1"), (BUY, "post", "4.1")])
        heads = [x[2]["blocks"][0]["text"]["text"] for x in slack.calls]
        self.assertIn("見回り: 見本", heads[0])
        self.assertNotIn("UOWNER", heads[0])
        self.assertTrue(heads[1].startswith("<@UOWNER> *【松野さんへ・判断】*"))
        self.assertEqual(sum(b["type"] == "actions" for b in slack.calls[1][2]["blocks"]), 1)

    def test_closed_is_kept_in_purchase_channel(self):
        st = {"ts": "1.1", "channel": BUY, "state": "closed", "closed_at": "2026-10-01", "closed_reason": "pass"}
        sb = MetaSB([deal("passed", slack_deal_active=st)])
        slack = FakeSlack()
        with self.off():  # 変数を空に戻しても消さない
            c = m.run_closed(sb, slack, today=TODAY, apply=True)
        self.assertEqual((c["closed_shown"], c["deleted"]), (1, 0))
        text = slack.calls[0][2]["blocks"][0]["text"]["text"]
        self.assertIn("クローズ（見送り", text)
        self.assertNotIn("消えます", text)

    def test_closed_row_does_not_cover_a_live_thread(self):
        st = {"ts": "1.1", "channel": BUY, "closed_at": "2026-10-01"}
        sb = MetaSB([deal("viewing", slack_deal_active={**st, "state": "closed"}) | {"id": "a"},
                     deal("offer", slack_deal_active={**st, "state": "active"}) | {"id": "b"}])
        slack = FakeSlack()
        m.run_closed(sb, slack, today=TODAY, apply=True)
        self.assertEqual(slack.calls, [])


class BoardTests(unittest.TestCase):
    def read(self, body):
        import io
        import json

        with mock.patch.dict(os.environ, {"KURASHIFT_SUMMARY_TOKEN": "x"}), \
                mock.patch.object(m.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(body).encode())):
            return m.fetch_board()

    def test_reads_moving_then_board_and_none_when_unreadable(self):
        nxt = {"text": "架空", "owner": "ワムウ", "due": None}
        board = {"active": [{"memberIds": ["a", "b"], "next": nxt}]}
        self.assertEqual(self.read({"board": board}), {"a": nxt, "b": nxt})
        self.assertEqual(self.read({"board": board, "moving": {"c": nxt}}), {"c": nxt})
        self.assertIsNone(self.read({"error": "x"}))
        self.assertIsNone(m.fetch_board())


class RelinkTests(unittest.TestCase):
    def relink(self, sb, entries, **kw):
        import tempfile

        import yaml

        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            yaml.safe_dump({"threads": entries}, f, allow_unicode=True)
        self.addCleanup(os.unlink, f.name)
        return m.run_link_manual(sb, today=TODAY, apply=kw.pop("apply", True), path=f.name, relink=kw.pop("relink", True))

    ENTRY = {"label": "x", "ts": "1234567890.123456", "channel": BUY, "match": ["架空町"]}

    def test_moves_the_record_and_keeps_the_rest(self):
        old = {"ts": "1.1", "channel": "COLD", "state": "hold", "asked_count": 1, "stage_key": "viewing:requested", "next_check_at": "2026-12-01"}
        sb = MetaSB([deal(slack_deal_active=old)])
        self.assertEqual(self.relink(sb, [self.ENTRY], apply=False)["relinked"], 1)
        self.assertEqual(sb.updates, [])
        self.assertEqual(self.relink(sb, [self.ENTRY])["relinked"], 1)
        st = sb.state("d1")
        self.assertEqual((st["channel"], st["ts"], st["posted_by"]), (BUY, self.ENTRY["ts"], "user"))
        self.assertEqual((st["state"], st["asked_count"], st["next_check_at"]), ("hold", 1, "2026-12-01"))
        self.assertEqual(st["relinked_from"], {"channel": "COLD", "ts": "1.1", "posted_by": None})
        self.assertEqual((self.relink(sb, [self.ENTRY])["already"], sb.updates), (1, []))

    def test_skips_rows_without_channel_and_closed_deals(self):
        sb = MetaSB([deal(slack_deal_active={"ts": "1.1", "state": "closed"})])
        no_ch = {k: v for k, v in self.ENTRY.items() if k != "channel"}
        c = self.relink(sb, [no_ch, self.ENTRY, {**self.ENTRY, "channel": "#x"}])
        self.assertEqual((c["no_channel"], c["closed"], c["bad"], sb.updates), (1, 1, 1, []))

    def test_new_link_uses_channel_and_defaults_to_old(self):
        for entry, want in ((self.ENTRY, BUY), ({**self.ENTRY, "channel": None}, m.DEAL_ACTIVE_CHANNEL)):
            sb = MetaSB([deal()])
            self.assertEqual(self.relink(sb, [entry], relink=False)["linked"], 1)
            self.assertEqual(sb.state("d1")["channel"], want)

    def test_main_relink_never_touches_slack(self):
        with mock.patch.object(m, "sb_client"), mock.patch.object(m, "Slack") as slack, \
                mock.patch.object(m, "run") as run, \
                mock.patch.object(m, "run_link_manual", return_value={"unmatched": 0, "ambiguous": 0, "bad": 0}) as link:
            self.assertEqual(m.main(["--relink"]), 0)
        self.assertEqual((link.call_args.kwargs["relink"], link.call_args.kwargs["apply"]), (True, False))
        slack.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
