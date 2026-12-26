"""jarvis_deal_stage の規則（飛び級・冪等・後戻り・backfill の対応表）と、デッキ側の段階表。
Supabase には触れない（_rest を差し替える）。"""
from __future__ import annotations

import io
import json
import os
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


class FakeRes:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b""


class Webhook(unittest.TestCase):
    """DEAL_STAGE_WEBHOOK_URL への通知（アイテム501）。ネットには出ない（urlopen を差し替え）。"""

    URL = "https://example.invalid/hook"

    def setUp(self):
        self.sent: list = []

        def urlopen(req, timeout=None):
            self.sent.append((json.loads(req.data), timeout))
            return FakeRes()

        self.urlopen = urlopen

    def run_set(self, from_stage, to, *, url=URL, urlopen=None, safe=False, **kw):
        db = FakeDb(from_stage)
        env = {"DEAL_STAGE_WEBHOOK_URL": url} if url else {}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(ds, "_rest", db), \
                mock.patch.object(ds.urllib.request, "urlopen", urlopen or self.urlopen):
            if not url:
                os.environ.pop("DEAL_STAGE_WEBHOOK_URL", None)
            if safe:
                return ds.safe_set_stage("d1", to, actor="t", **kw), db
            return ds.set_stage("d1", to, actor="t", **kw), db

    def test_notifies_on_late_stages(self):
        for frm, to in [("replied", "viewing"), ("viewing", "offer"), ("offer", "loan"), ("loan", "closing"),
                        ("closing", "offer")]:
            self.sent.clear()
            with self.subTest(frm=frm, to=to):
                self.run_set(frm, to, run_id="R1", decision_id="D1", note="n")
                self.assertEqual(len(self.sent), 1)
                body, timeout = self.sent[0]
                self.assertEqual(body, {"deal_id": "d1", "from": frm, "to": to, "actor": "t", "note": "n",
                                        "run_id": "R1", "decision_id": "D1"})
                self.assertEqual(timeout, 5)

    def test_passed_only_from_late_stages(self):
        for frm in ("viewing", "offer", "loan", "closing"):
            self.sent.clear()
            self.run_set(frm, "passed")
            self.assertEqual(len(self.sent), 1, frm)
        for frm in (None, "candidate", "inquiry", "replied", "researching"):
            self.sent.clear()
            self.run_set(frm, "passed")
            self.assertEqual(self.sent, [], frm)

    def test_early_stages_not_notified(self):
        for frm, to in [(None, "candidate"), ("candidate", "inquiry"), ("inquiry", "replied"),
                        ("replied", "researching"), ("viewing", "researching"), ("passed", "candidate")]:
            self.sent.clear()
            self.run_set(frm, to)
            self.assertEqual(self.sent, [], (frm, to))

    def test_idempotent_not_notified(self):
        r, _ = self.run_set("offer", "offer")
        self.assertFalse(r["changed"])
        self.assertEqual(self.sent, [])

    def test_no_url_does_nothing(self):
        called = []
        r, db = self.run_set("viewing", "offer", url=None, urlopen=lambda *a, **k: called.append(1))
        self.assertTrue(r["changed"])
        self.assertEqual(called, [])
        self.assertEqual(db.deal["stage"], "offer")

    def test_failure_keeps_set_success_and_hides_url(self):
        def boom(req, timeout=None):
            raise ds.urllib.error.URLError("down")

        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            r, db = self.run_set("viewing", "offer", urlopen=boom)
        self.assertTrue(r["changed"])
        self.assertEqual(db.deal["stage"], "offer")
        self.assertEqual(len(db.events), 1)
        lines = err.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertNotIn("example.invalid", err.getvalue())

    def test_via_safe_set_stage(self):
        r, _ = self.run_set("viewing", "offer", safe=True)
        self.assertTrue(r["changed"])
        self.assertEqual(len(self.sent), 1)

    def test_safe_set_stage_failure_still_succeeds(self):
        def boom(req, timeout=None):
            raise TimeoutError()

        with mock.patch.object(sys, "stderr", io.StringIO()):
            r, _ = self.run_set("offer", "loan", safe=True, urlopen=boom)
        self.assertTrue(r["changed"])

    def test_backfill_never_notifies(self):
        # 今の表では backfill は通知対象の段階を出さないが、出しても呼ばないことを見る
        rows = [{"id": "d1", "status": "info", "inquiry_status": None}]

        def rest(method, path, params=None, body=None, prefer=None):
            return rows if method == "GET" else None

        called = []
        with mock.patch.dict(os.environ, {"DEAL_STAGE_WEBHOOK_URL": self.URL}), \
                mock.patch.object(ds, "_rest", rest), \
                mock.patch.object(ds, "backfill_stage", lambda r: "viewing"), \
                mock.patch.object(ds.urllib.request, "urlopen", lambda *a, **k: called.append(1)):
            out = ds.backfill(dry_run=False)
        self.assertEqual(out["filled"], {"viewing": 1})
        self.assertEqual(called, [])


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
