#!/usr/bin/env python3
"""516 S2 stale_marks: 日報メール取込（--mark）の遅れで赤を出さない（2026-12-22）。

送信は当日 9:30 のパックに --mark 行が出るが、台帳へは翌朝の取込（jarvis_grok_bucho_mail_apply.py）で入る。
取込の後に出た送信を「送信なし」と数えない。取込が走っていて本当に mark が無いときは従来どおり赤。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402


class FakeDate(date):
    today_value = date(2026, 12, 22)

    @classmethod
    def today(cls):  # type: ignore[override]
        return cls.today_value


def q(**kw):
    base = {
        "needs_refill": False, "contacted_today": 0, "contacted_7d": 5,
        "last_contacted": "2026-12-18", "total": 100, "queue_ready": 10,
        "pending_discovered": 50, "daily_limit": 3, "followup": 0, "by_status": {},
    }
    base.update(kw)
    return base


def write_state(d: Path, last_run_at: str | None) -> Path:
    p = d / "grok_bucho_mail_apply.json"
    p.write_text(json.dumps({"processed_ids": [], "last_run_at": last_run_at}), encoding="utf-8")
    return p


class MarkImportCutoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cutoff_is_day_before_import_jst(self):
        # 12/21 05:03 JST の取込 → 12/20 までが反映済み
        p = write_state(self.dir, "2026-12-20T20:03:24+00:00")
        now = datetime(2026, 12, 21, 15, 1, tzinfo=timezone.utc)  # 12/22 00:01 JST
        self.assertEqual(runner.mark_import_cutoff(path=p, now=now), date(2026, 12, 20))

    def test_missing_or_broken_state_is_none(self):
        now = datetime(2026, 12, 21, 15, 1, tzinfo=timezone.utc)
        self.assertIsNone(runner.mark_import_cutoff(path=self.dir / "nope.json", now=now))
        bad = self.dir / "bad.json"
        bad.write_text("{", encoding="utf-8")
        self.assertIsNone(runner.mark_import_cutoff(path=bad, now=now))
        self.assertIsNone(runner.mark_import_cutoff(path=write_state(self.dir, None), now=now))

    def test_old_import_means_import_not_running(self):
        p = write_state(self.dir, "2026-12-18T20:03:00+00:00")
        now = datetime(2026, 12, 21, 15, 1, tzinfo=timezone.utc)
        self.assertIsNone(runner.mark_import_cutoff(path=p, now=now))


@mock.patch.object(runner, "date", FakeDate)
class StaleMarksImportLagTests(unittest.TestCase):
    """閾値の上書き（stale_marks_business_days=2）で動く S2 の実運用と同じ条件。"""

    def test_incident_20261222_not_stale_while_import_pending(self):
        # 12/22(火) 00:01: 台帳の最終は 12/19(土)。12/21 の送信は 12/21 05:03 の取込の後
        # （12/29〜 S2 は土日も数えるので、土曜の送信で日付を置き直した）
        qq = q(last_contacted="2026-12-19")
        self.assertTrue(runner.stale_marks_reason(qq, threshold_days=2, lane="s2"))
        cutoff = date(2026, 12, 20)
        self.assertEqual(
            runner.stale_marks_reason(qq, threshold_days=2, lane="s2", import_cutoff=cutoff), ""
        )
        pending = runner.stale_marks_import_pending(
            qq, threshold_days=2, lane="s2", import_cutoff=cutoff
        )
        self.assertIn("取込待ち", pending)
        self.assertIn("12/21以降", pending)
        ops, _ = runner.should_ops_alert(
            q=qq, lst={}, bridge_ok=True, threshold_days=2, lane="s2", import_cutoff=cutoff
        )
        self.assertFalse(ops)

    def test_truly_stalled_with_import_running_is_red(self):
        # 取込は 12/22 朝に走った（12/21 まで反映済み）のに 12/17 以降 mark なし → 赤
        qq = q(last_contacted="2026-12-17")
        cutoff = date(2026, 12, 21)
        self.assertTrue(
            runner.stale_marks_reason(qq, threshold_days=2, lane="s2", import_cutoff=cutoff)
        )
        self.assertEqual(
            runner.stale_marks_import_pending(qq, threshold_days=2, lane="s2", import_cutoff=cutoff),
            "",
        )
        ops, reason = runner.should_ops_alert(
            q=qq, lst={}, bridge_ok=True, threshold_days=2, lane="s2", import_cutoff=cutoff
        )
        self.assertTrue(ops)
        self.assertIn("4日", reason)

    def test_no_import_info_keeps_old_behavior(self):
        qq = q()
        ops, _ = runner.should_ops_alert(
            q=qq, lst={}, bridge_ok=True, threshold_days=2, lane="s2", import_cutoff=None
        )
        self.assertTrue(ops)

    def test_cutoff_after_today_is_ignored(self):
        qq = q(last_contacted="2026-12-18")
        self.assertTrue(
            runner.stale_marks_reason(
                qq, threshold_days=2, lane="s2", import_cutoff=date(2026, 12, 30)
            )
        )


class HealthRedGapImportLagTests(unittest.TestCase):
    def test_red_gap_waits_for_import(self):
        today = date(2026, 12, 22)  # 火
        # 最終 12/13(日) → 今日までは9日（赤の境目は8日）、取込済み 12/20 までなら7日
        # （12/29〜 S2 は土日も数える）
        qq = q(last_contacted="2026-12-13")
        h, _ = runner.health_rating("s2", qq, today=today)
        self.assertEqual(h, "red")
        h2, why = runner.health_rating("s2", qq, today=today, import_cutoff=date(2026, 12, 20))
        self.assertEqual(h2, "yellow")
        self.assertIn("取込待ち", why)

    def test_red_gap_still_red_after_import(self):
        today = date(2026, 12, 22)
        qq = q(last_contacted="2026-12-09")
        h, _ = runner.health_rating("s2", qq, today=today, import_cutoff=date(2026, 12, 21))
        self.assertEqual(h, "red")


if __name__ == "__main__":
    unittest.main()
