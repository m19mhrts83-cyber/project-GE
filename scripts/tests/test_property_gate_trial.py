"""114 戸建試行。架空の判定入力だけで、送信・Slack・本番DBは使わない。"""
from datetime import date, datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_property_gate_trial as trial
import jarvis_property_gate_lib as lib
import jarvis_property_gate_114 as scan
from test_inquiry_send_single_route_20261205 import FakeSB


def fixture():
    return dict(id="sample", area="愛知県", structure="戸建", price_man=500, yield_pct=13,
                summary_json=dict(grok=dict(city_planning="市街化区域", rebuildable=True,
                                            hazard_flood="0.5m以上3m未満", land100_ratio="100%")))


class TrialTest(unittest.TestCase):
    legacy = {"eval": {"has_to": True, "inquiry_channel": "agent_email"}, "lane": "B"}

    def test_sieve(self):
        for changes, expected in [
            ({}, "A"), ({"yield_pct": "0.13"}, "A"), ({"price_man": 501}, "B"),
            ({"price_man": 501, "yield_pct": 12}, "C"), ({"structure": "1棟"}, "B"),
            ({"land100_ratio": "不明"}, "B"), ({"source": "orca"}, "B"),
            ({"hazard_flood": "3m"}, "B"), ({"hazard_flood": "13m未満"}, "B"),
            ({"hazard_inland": "3m"}, "B"), ({"city_planning": "市街化調整区域"}, "B"),
            ({"rebuildable": False}, "B"), ({"area": "東京都"}, "B"),
            ({"inquiry_sent_at": "済"}, "C"), ({"yield_pct": "13%前後・未確認"}, "B"),
        ]:
            with self.subTest(changes=changes), patch.object(trial, "trial_mode", return_value="preview"):
                self.assertEqual(trial.classify_trial({**fixture(), **changes}, self.legacy)["lane"], expected)

    def test_imported_report_and_older_snippet(self):
        from jarvis_kurashift_property_mail_match import parse_grok_report

        report = """## 物件
- 種別: 戸建
- 所在: 三重県
- 都市計画: 市街化区域
- 再建築可否: 可
- 価格_万: 500
## 収支・利回り
- 表面利回り_%: 13
## 土地評価
- 土地値100%_比率: 100%
## ハザード
- 洪水: なし
- 高潮: なし
- 内水: なし
"""
        grok = parse_grok_report(report)
        deal = {"area": "市内", "summary_json": {"grok": grok, "snippet": report}}
        with patch.object(trial, "trial_mode", return_value="preview"):
            self.assertEqual(trial.classify_trial(deal, self.legacy)["lane"], "A")
            for key in ("city_planning", "rebuildability", "property_type", "表面利回り_%"):
                del grok[key]
            self.assertEqual(trial.classify_trial(deal, self.legacy)["lane"], "A")
            del grok["land100_ratio"]
            grok["land_ratio"] = "1.1"  # 評価倍率だけでは土地値は出せない
            self.assertEqual(trial.classify_trial(deal, self.legacy)["lane"], "B")

    def test_dates_and_default(self):
        for day, expected in [(4, "outside"), (5, "preview"), (18, "preview"), (19, "outside")]:
            self.assertEqual(trial.trial_mode(date(2026, 12, day)), expected)
        with patch.object(trial, "trial_mode", return_value="outside"):
            self.assertEqual(trial.classify_trial(fixture(), self.legacy)["lane"], "B")
        with patch.object(trial, "load_config", return_value={}):
            self.assertEqual(trial.trial_mode(), "outside")

    def test_real_scan_with_default_off(self):
        sb = FakeSB()
        with patch.object(scan, "classify_lane", return_value=self.legacy), patch.object(
                trial, "trial_mode", return_value="preview"):
            out = scan.process_deal(sb, fixture(), st={}, post=True, dry_run=False, force=False)
        self.assertIn("送るはずだった", out["trial_result"])
        self.assertEqual((sb.inserts, sb.updates), ([], []))

    def test_common_quota_and_stop(self):
        for counts, expected in [([3, 3], "daily_cap"), ([1, 10], "weekly_cap"), ([2, 9], "trial_preview")]:
            with patch.object(lib, "count_inquiry_jobs", side_effect=counts), patch.object(
                    trial, "trial_mode", return_value="preview"):
                self.assertEqual(lib.enqueue_inquiry_job(FakeSB(), fixture(), source=trial.SOURCE, auto=True)["skipped"], expected)
        with patch.dict("os.environ", {"JARVIS_INQUIRY_SEND_STOP": "1"}):
            self.assertEqual(lib.enqueue_inquiry_job(FakeSB(), fixture(), source=trial.SOURCE, auto=True)["skipped"], "send_stopped")

    def test_report_only_after_send_and_retry_failed_notification(self):
        sb, st = MagicMock(), {}
        receipts = sb.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value
        receipts.execute.return_value.data = [
            {"deal_id": "draft", "gmail_id": None},
            {"deal_id": "sent", "gmail_id": "sample"},
        ]
        with patch.object(scan, "post_slack", side_effect=[{"ok": False}, {"ok": True}]) as slack, patch.object(scan, "save_state"):
            for _ in range(3):
                scan.report_trial_sends(sb, st)
        self.assertEqual(slack.call_count, 2)
        self.assertEqual(slack.call_args.args[0], "report")
        self.assertTrue(st["deals"]["sent"]["trial_reported"])

    def test_live_reservation_uses_existing_511_job(self):
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.in_.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        sb.rpc.return_value.execute.return_value.data = {"ok": True, "job_id": "sample"}
        with patch.object(trial, "trial_mode", return_value="live"), patch.object(lib, "count_inquiry_jobs", return_value=0):
            result = lib.enqueue_inquiry_job(sb, fixture(), source=trial.SOURCE, auto=True)
        args = sb.rpc.call_args.args[1]
        self.assertEqual(result["job_id"], "sample")
        self.assertEqual((args["p_day"], args["p_week"]), (3, 10))
        self.assertEqual(args["p_payload"]["confirm_source"], trial.SOURCE)
        self.assertTrue({"to", "body", "subject"}.isdisjoint(args["p_payload"]))

    def test_jst_week_starts_on_monday(self):
        with patch.object(lib, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 6, 23, 59, tzinfo=trial.JST)
            self.assertTrue(lib._period_start_utc_iso(True).startswith("2026-11-29T15:00"))
            clock.now.return_value = datetime(2026, 12, 7, tzinfo=trial.JST)
            self.assertTrue(lib._period_start_utc_iso(True).startswith("2026-12-06T15:00"))
