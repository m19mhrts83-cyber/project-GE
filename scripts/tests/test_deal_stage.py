"""jarvis_deal_stage の規則（飛び級・冪等・後戻り・backfill の対応表）と、デッキ側の段階表。
Supabase には触れない（_rest を差し替える）。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_deal_stage as ds  # noqa: E402
import request_deck_export as deck  # noqa: E402


class FakeDb:
    """kurashift_re_deals の1行と events を持つだけの偽 REST。"""

    def __init__(self, stage=None):
        self.deal = {"id": "d1", "stage": stage, "stage_updated_at": None}
        self.events: list[dict] = []
        self.fail_events = False

    def __call__(self, method, path, params=None, body=None, prefer=None):
        if method == "GET":
            return [dict(self.deal)]
        if path == "kurashift_re_deal_stage_events":
            if self.fail_events:
                raise ds.StageError("HTTP 500")
            self.events.append(body)
            return None
        if method == "PATCH":
            self.deal.update(body)
            return None
        raise AssertionError((method, path))


class NeedsNote(unittest.TestCase):
    def test_jump_two_or_more_ahead(self):
        self.assertTrue(ds.needs_note("candidate", "researching"))  # 3つ先
        self.assertTrue(ds.needs_note("replied", "viewing"))  # 2つ先
        self.assertTrue(ds.needs_note("viewing", "loan"))
        self.assertTrue(ds.needs_note("candidate", "closing"))

    def test_one_step_back_and_passed_free(self):
        self.assertFalse(ds.needs_note("candidate", "inquiry"))
        self.assertFalse(ds.needs_note("viewing", "inquiry"))  # 後戻り
        self.assertFalse(ds.needs_note("offer", "candidate"))
        self.assertFalse(ds.needs_note("closing", "passed"))
        self.assertFalse(ds.needs_note("candidate", "passed"))

    def test_first_write_free(self):
        self.assertFalse(ds.needs_note(None, "viewing"))
        self.assertFalse(ds.needs_note("passed", "candidate"))


class SetStage(unittest.TestCase):
    def run_set(self, db, to, **kw):
        with mock.patch.object(ds, "_rest", db):
            return ds.set_stage("d1", to, actor="t", **kw)

    def test_idempotent(self):
        db = FakeDb("inquiry")
        r = self.run_set(db, "inquiry")
        self.assertFalse(r["changed"])
        self.assertEqual(db.events, [])

    def test_jump_requires_note(self):
        db = FakeDb("candidate")
        with self.assertRaises(ds.StageError):
            self.run_set(db, "viewing")
        self.assertEqual(db.events, [])
        r = self.run_set(db, "viewing", note="内見を決めた")
        self.assertTrue(r["changed"])
        self.assertEqual(db.deal["stage"], "viewing")
        self.assertEqual(db.events[0]["from_stage"], "candidate")
        self.assertEqual(db.events[0]["note"], "内見を決めた")

    def test_back_and_passed_without_note(self):
        db = FakeDb("offer")
        self.assertTrue(self.run_set(db, "inquiry")["changed"])
        self.assertTrue(self.run_set(db, "passed")["changed"])
        self.assertEqual([e["to_stage"] for e in db.events], ["inquiry", "passed"])

    def test_unknown_stage_rejected(self):
        with self.assertRaises(ds.StageError):
            self.run_set(FakeDb(), "bogus")

    def test_event_failure_leaves_deal_untouched(self):
        db = FakeDb("candidate")
        db.fail_events = True
        with self.assertRaises(ds.StageError):
            self.run_set(db, "inquiry")
        self.assertEqual(db.deal["stage"], "candidate")


class SafeSetStage(unittest.TestCase):
    def test_swallows_errors(self):
        with mock.patch.object(ds, "_rest", side_effect=ds.StageError("boom")):
            self.assertIsNone(ds.safe_set_stage("d1", "inquiry", actor="t"))

    def test_none_deal_is_noop(self):
        self.assertIsNone(ds.safe_set_stage(None, "inquiry", actor="t"))

    def test_does_not_move_back_when_ahead(self):
        db = FakeDb("viewing")
        with mock.patch.object(ds, "_rest", db):
            r = ds.safe_set_stage("d1", "replied", actor="t", only_if_null_or_before=True)
        self.assertEqual(r["reason"], "already_ahead")
        self.assertEqual(db.events, [])

    def test_auto_jump_gets_auto_note(self):
        db = FakeDb("candidate")
        with mock.patch.object(ds, "_rest", db):
            r = ds.safe_set_stage("d1", "replied", actor="bot", only_if_null_or_before=True)
        self.assertTrue(r["changed"])
        self.assertEqual(db.events[0]["note"], "auto:bot")

    def test_passed_is_not_reopened_by_auto(self):
        db = FakeDb("passed")
        with mock.patch.object(ds, "_rest", db):
            r = ds.safe_set_stage("d1", "inquiry", actor="bot")
        self.assertFalse(r["changed"])

    def test_passed_always_written(self):
        db = FakeDb("loan")
        with mock.patch.object(ds, "_rest", db):
            r = ds.safe_set_stage("d1", "passed", actor="bot", only_if_null_or_before=True)
        self.assertTrue(r["changed"])


class Backfill(unittest.TestCase):
    CASES = [
        ({"status": "passed", "inquiry_status": "has_reply"}, "passed"),
        ({"status": "archived", "inquiry_status": "has_reply"}, None),
        ({"status": "info", "inquiry_status": "awaiting_first_inquiry"}, "candidate"),
        ({"status": "info", "inquiry_status": "awaiting_grok"}, "researching"),
        ({"status": "viewing", "inquiry_status": "awaiting_reply"}, "inquiry"),
        ({"status": "viewing", "inquiry_status": "sent"}, "inquiry"),
        ({"status": "viewing", "inquiry_status": "sending"}, "inquiry"),
        ({"status": "viewing", "inquiry_status": "has_reply"}, "replied"),
        ({"status": "info", "inquiry_status": "none", "owner_handed_on": "2026-12-01"}, "candidate"),
        ({"status": "viewing", "inquiry_status": "none"}, None),  # 動いていない viewing
        ({"status": "info", "inquiry_status": None}, None),
    ]

    def test_table(self):
        for row, want in self.CASES:
            with self.subTest(row=row):
                self.assertEqual(ds.backfill_stage(row), want)

    def test_matches_deck_provisional_table(self):
        # 第1弾の仮決め（deck の DEAL_INQUIRY）と同じ段階に落ちる
        label = {v["stage"]: k for k, v in deck.DEAL_STAGE.items()}
        for inq, meta in deck.DEAL_INQUIRY.items():
            self.assertEqual(ds.INQUIRY_TO_STAGE[inq], label[meta["stage"]], inq)

    def test_dry_run_counts_and_writes_nothing(self):
        rows = [dict(r, id=f"d{i}") for i, (r, _) in enumerate(self.CASES)]
        calls = []

        def rest(method, path, params=None, body=None, prefer=None):
            calls.append(method)
            return rows

        with mock.patch.object(ds, "_rest", rest):
            out = ds.backfill(dry_run=True)
        self.assertEqual(calls, ["GET"])
        self.assertEqual(out["filled"], {"passed": 1, "candidate": 2, "researching": 1, "inquiry": 3, "replied": 1})
        self.assertEqual(out["left_null"], 3)


class DeckSide(unittest.TestCase):
    def test_stage_wins_over_inquiry(self):
        self.assertEqual(deck.deal_stage("sent", "viewing"), {"stage": "内見", "next": "owner"})
        self.assertEqual(deck.deal_stage("has_reply", None)["stage"], "返事あり")  # null は仮決め
        self.assertEqual(deck.deal_stage("none", "loan")["next"], "other")
        self.assertEqual(deck.deal_stage(None, "offer")["next"], "owner")

    def test_every_stage_has_an_entry_except_passed(self):
        self.assertEqual(set(deck.DEAL_STAGE), set(ds.STAGES) - {"passed"})

    def test_days_and_stale(self):
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        ts = (now - timedelta(days=14, hours=1)).isoformat()
        self.assertEqual(deck.days_in_stage(ts, now), 14)
        self.assertEqual(deck.days_in_stage(None, now), None)
        self.assertEqual(deck.days_in_stage("garbage", now), None)
        self.assertEqual(deck.STALE_DAYS, 14)


if __name__ == "__main__":
    unittest.main()
