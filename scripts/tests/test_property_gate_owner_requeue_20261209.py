"""114: 本人が B で聞き直すと決めた行（owner_requeue）はふるいにかかわらず B・自動送信なし（アイテム373）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_lib as g  # noqa: E402


def deal(sj_extra: dict) -> dict:
    return {
        "id": "00000000-0000-0000-0000-000000000001",
        "title": "テスト物件",
        "price_man": 900,
        "match_score": 10,
        "inquiry_status": "none",
        "summary_json": {"grok": {"listen_value": "見送り"}, **sj_extra},
    }


class OwnerRequeueTest(unittest.TestCase):
    def setUp(self) -> None:
        p = mock.patch(
            "jarvis_kurashift_re_inquiry_rules.evaluate_inquiry_candidate",
            return_value={"has_to": True},
        )
        p.start()
        self.addCleanup(p.stop)

    def test_without_mark_follows_normal_rules(self) -> None:
        self.assertEqual(g.classify_lane(deal({}))["lane"], "C")

    def test_mark_dict_forces_b_without_auto_send(self) -> None:
        ln = g.classify_lane(
            deal({"owner_requeue": {"active": True, "reason": "聞き直す", "at": "2026-12-09"}})
        )
        self.assertEqual(ln["lane"], "B")
        self.assertEqual(ln["reason_code"], "owner_requeue")
        self.assertFalse(ln.get("auto_send"))

    def test_mark_true_also_works(self) -> None:
        self.assertEqual(g.classify_lane(deal({"owner_requeue": True}))["lane"], "B")

    def test_inactive_mark_ignored(self) -> None:
        self.assertEqual(
            g.classify_lane(deal({"owner_requeue": {"active": False}}))["lane"], "C"
        )


if __name__ == "__main__":
    unittest.main()
