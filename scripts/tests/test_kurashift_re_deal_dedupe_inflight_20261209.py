"""dedupe_merge: 敗者に問合せ中の行がある組を既定で除外する（2026-12-09・アイテム373 B）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_re_deal_dedupe_merge as m  # noqa: E402


def deal(did: str, inquiry: str = "none", score: float = 0.0, status: str = "viewing") -> dict:
    return {
        "id": did,
        "title": "テスト物件A",
        "area": "どこか",
        "price_man": 1000,
        "match_score": score,
        "updated_at": "2026-12-01T00:00:00+00:00",
        "status": status,
        "inquiry_status": inquiry,
        "summary_json": {},
        "property_fingerprint": "tp:test|1000|x",
    }


class DedupeInflightTest(unittest.TestCase):
    def setUp(self) -> None:
        # classify_channel は外部モジュールを読むので固定にする
        self._orig = m.classify_channel
        m.classify_channel = lambda d: "not_applicable"

    def tearDown(self) -> None:
        m.classify_channel = self._orig

    def test_group_with_inflight_loser_is_skipped_by_default(self) -> None:
        deals = [deal("w", "has_reply"), deal("l1", "awaiting_reply"), deal("l2")]
        skipped: list = []
        plans = m.plan_merges(deals, skipped=skipped)
        self.assertEqual(plans, [])
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["inflight_loser_ids"], ["l1"])

    def test_old_behavior_when_flag_given(self) -> None:
        deals = [deal("w", "has_reply"), deal("l1", "awaiting_reply"), deal("l2")]
        plans = m.plan_merges(deals, include_inflight_losers=True)
        self.assertEqual(len(plans), 1)
        self.assertEqual({d["id"] for d in plans[0]["losers"]}, {"l1", "l2"})

    def test_group_without_inflight_loser_still_merges(self) -> None:
        deals = [deal("w", "awaiting_reply"), deal("l1"), deal("l2", "draft")]
        skipped: list = []
        plans = m.plan_merges(deals, skipped=skipped)
        self.assertEqual(len(plans), 1)
        self.assertEqual(skipped, [])

    def test_awaiting_first_inquiry_counts_as_inflight(self) -> None:
        deals = [deal("w", "none", score=99, status="passed"), deal("l1", "awaiting_first_inquiry")]
        skipped: list = []
        self.assertEqual(m.plan_merges(deals, skipped=skipped), [])
        self.assertEqual(len(skipped), 1)

    def test_inflight_status_in_summary_json(self) -> None:
        loser = deal("l1")
        loser["inquiry_status"] = None
        loser["summary_json"] = {"inquiry_status": "awaiting_grok"}
        self.assertTrue(m.is_inflight(loser))

    def test_backfill_does_not_touch_skipped_rows(self) -> None:
        deals = [deal("w", "has_reply"), deal("l1", "awaiting_reply")]
        for d in deals:
            d["property_fingerprint"] = None
        skipped: list = []
        plans = m.plan_merges(deals, skipped=skipped)
        n = m.backfill_singletons(None, deals, plans, dry_run=True, skipped=skipped)
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
