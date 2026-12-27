#!/usr/bin/env python3
"""S2 の束を使い切ったら次の束を出す（アイテム541 再確認・2026-12-26）の単体テスト。

12/22 の追加バッチは27社（1日12社で約2.25日分）で、12/24 に「未試行0社」になったが、
台帳の未送信が足りて見える・印の取込待ちで停滞判定が保留・週替わり前、のため
12/25 に S2 の束が出なかった。渡した日から ceil(社数/1日の候補数) 日で使い切りとみなして
追加バッチを出す。ネットワーク不要・社名は架空。
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402
from test_vendor_stall_hold_grace_20261130 import LaneHarness, vendor  # noqa: E402

JST = runner.JST
GIVEN = datetime(2026, 12, 22, 0, 1, tzinfo=JST)


def lst_with(size: int, given: datetime = GIVEN) -> dict:
    return {
        "last_refill_at": given.astimezone(timezone.utc).isoformat(),
        "last_batch_id": "2026-W52-r2",
        "last_batch_size": size,
    }


class SpentTests(unittest.TestCase):
    def at(self, y, m, d, h=0, mi=15):
        return datetime(y, m, d, h, mi, tzinfo=JST)

    def test_27_companies_spent_on_third_day_after(self):
        lst = lst_with(27)  # 1日12社 → 3日分（12/22・23・24）
        self.assertEqual(runner.s2_batch_spent(lst, 6, now=self.at(2026, 12, 24, 23, 59)), "")
        self.assertIn("使い切り", runner.s2_batch_spent(lst, 6, now=self.at(2026, 12, 25)))

    def test_full_week_batch_left_to_weekly(self):
        self.assertEqual(runner.s2_batch_spent(lst_with(84), 6, now=self.at(2026, 12, 30)), "")

    def test_small_batch_one_day(self):
        lst = lst_with(5)
        self.assertEqual(runner.s2_batch_spent(lst, 6, now=self.at(2026, 12, 22, 23)), "")
        self.assertTrue(runner.s2_batch_spent(lst, 6, now=self.at(2026, 12, 23)))

    def test_unknown_size_is_not_judged(self):
        lst = lst_with(0)
        lst.pop("last_batch_size")
        self.assertEqual(runner.s2_batch_spent(lst, 6, now=self.at(2026, 12, 30)), "")
        self.assertEqual(runner.s2_batch_spent({}, 6, now=self.at(2026, 12, 30)), "")


class RunLaneSpentTests(LaneHarness):
    LEDGER = [vendor(f"chubu-{i:03d}") for i in range(30)]

    def _run(self, given: datetime, size: int):
        state = {"lanes": {"s2": lst_with(size, given)}}
        r, ev = self.run_lane("s2", self.LEDGER, state, stale=False)
        return state["lanes"]["s2"], r, ev

    def test_spent_batch_gives_next_batch_and_records_size(self):
        # 上限1（1日2社）で5社の束 → 3日分。同じ週の中で3日前に渡した → 今日は追加バッチ
        now = runner.now_jst()
        given = now - timedelta(days=3)
        # 週をまたぐ日は週替わりの束になるが、どちらでも束は1本だけ出る
        lst, r, ev = self._run(given, 5)
        outs = [t for k, t in ev if k == "outbox"]
        self.assertEqual(len(outs), 1)
        self.assertIn("S2", outs[0])
        self.assertGreater(lst["last_batch_size"], 0)
        self.assertNotEqual(lst["last_batch_id"], "2026-W52-r2")

    def test_fresh_batch_gives_nothing(self):
        now = runner.now_jst()
        # 月曜の 0〜13 時は13時間前が前の週になり、週替わりの束が正しく出てしまう。今日の 0 時より前にしない
        given = max(now - timedelta(hours=13), now.replace(hour=0, minute=0, second=0, microsecond=0))
        lst, r, ev = self._run(given, 27)
        self.assertEqual([t for k, t in ev if k == "outbox"], [])
        self.assertEqual(lst["last_batch_size"], 27)


if __name__ == "__main__":
    unittest.main()
