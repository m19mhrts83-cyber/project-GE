#!/usr/bin/env python3
"""516 S2: GHA の見守りも日報メール取込の時刻を見る（2026-12-29）。

GHA は Mac の取込状態ファイルを持たないため、取込前（夜）の実行で前日の送信を
「送信が止まっています」と赤にしていた。取込は時刻を sync_meta に置き、見守りはそれを読む。
値はすべて架空。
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
    today_value = date(2026, 12, 29)

    @classmethod
    def today(cls):  # type: ignore[override]
        return cls.today_value


def q(**kw):
    base = {
        "needs_refill": False, "contacted_today": 0, "contacted_7d": 2,
        "last_contacted": "2026-12-24", "total": 100, "queue_ready": 10,
        "pending_discovered": 50, "daily_limit": 6, "followup": 0, "by_status": {},
    }
    base.update(kw)
    return base


class SharedCutoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.missing = Path(self.tmp.name) / "nope.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _cutoff(self, shared, *, local=None, now):
        path = self.missing
        if local is not None:
            path = Path(self.tmp.name) / "state.json"
            path.write_text(json.dumps({"last_run_at": local}), encoding="utf-8")
        with mock.patch.object(runner, "MARK_IMPORT_STATE_PATH", path), \
             mock.patch.object(runner, "fetch_shared_mark_import_last_run", return_value=shared):
            return runner.mark_import_cutoff(now=now)

    def test_gha_without_local_file_uses_shared_time(self):
        # 12/28 05:03 JST の取込 → 12/27 まで反映済み。見守りは 12/29 02:22 JST
        now = datetime(2026, 12, 28, 17, 22, tzinfo=timezone.utc)
        self.assertEqual(
            self._cutoff("2026-12-27T20:03:00+00:00", now=now), date(2026, 12, 27)
        )

    def test_newer_of_local_and_shared(self):
        now = datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc)
        got = self._cutoff(
            "2026-12-28T20:03:00+00:00", local="2026-12-27T20:03:00+00:00", now=now
        )
        self.assertEqual(got, date(2026, 12, 28))

    def test_unreadable_shared_keeps_old_behavior(self):
        now = datetime(2026, 12, 28, 17, 22, tzinfo=timezone.utc)
        self.assertIsNone(self._cutoff(None, now=now))

    def test_stale_shared_import_is_none(self):
        now = datetime(2026, 12, 28, 17, 22, tzinfo=timezone.utc)
        self.assertIsNone(self._cutoff("2026-12-25T20:03:00+00:00", now=now))

    def test_explicit_path_does_not_read_shared(self):
        with mock.patch.object(runner, "fetch_shared_mark_import_last_run") as f:
            runner.mark_import_cutoff(path=self.missing)
        f.assert_not_called()


@mock.patch.object(runner, "date", FakeDate)
class Incident20261229Tests(unittest.TestCase):
    def test_not_red_while_previous_day_sends_wait_for_import(self):
        # 台帳の最終は 12/26(土)。12/28(月)の送信は 12/29 朝の取込待ち
        # （S2 を暦日で数えても平日で数えても、取込済みの日までなら止まりにならない日付）
        qq = q(last_contacted="2026-12-26")
        ops, _ = runner.should_ops_alert(
            q=qq, lst={}, bridge_ok=True, threshold_days=2, lane="s2",
            import_cutoff=date(2026, 12, 27),
        )
        self.assertFalse(ops)
        pending = runner.stale_marks_import_pending(
            qq, threshold_days=2, lane="s2", import_cutoff=date(2026, 12, 27)
        )
        self.assertIn("取込待ち", pending)

    def test_still_red_without_import_info(self):
        ops, _ = runner.should_ops_alert(
            q=q(), lst={}, bridge_ok=True, threshold_days=2, lane="s2", import_cutoff=None
        )
        self.assertTrue(ops)


class RememberImportTests(unittest.TestCase):
    def test_pushes_last_run_at(self):
        with mock.patch.object(runner, "push_sync_meta") as push:
            runner.remember_mark_import("2026-12-28T20:03:00+00:00")
        push.assert_called_once_with(
            "vendor_mark_import", {"last_run_at": "2026-12-28T20:03:00+00:00"}, dry_run=False
        )

    def test_empty_is_noop(self):
        with mock.patch.object(runner, "push_sync_meta") as push:
            runner.remember_mark_import("")
        push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
