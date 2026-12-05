"""物件問合せの送信経路を 114→511 の1本にそろえた件（2026-12-05）。

見本データだけを使う（物件名・取引先名・金額は書かない）。DB は偽物、送信はしない。
"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_kurashift_re_inquiry_rules as rules  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402


class FakeQuery:
    def __init__(self, sb, table):
        self.sb = sb
        self.table = table
        self.op = "select"
        self.filters = []

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(("eq", k, v))
        return self

    def neq(self, k, v):
        self.filters.append(("neq", k, v))
        return self

    def in_(self, k, v):
        self.filters.append(("in", k, v))
        return self

    def gte(self, k, v):
        self.filters.append(("gte", k, v))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def insert(self, row):
        self.op = "insert"
        self.sb.inserts.append((self.table, row))
        return self

    def update(self, row):
        self.op = "update"
        self.sb.updates.append((self.table, row))
        return self

    def execute(self):
        class R:
            pass

        r = R()
        if self.op == "insert":
            r.data = [{"id": "job-new"}]
        elif self.op == "update":
            r.data = []
        elif self.table == "kurashift_jobs":
            if any(f[1] == "created_at" for f in self.filters):
                r.data = [{"id": f"j{i}", "status": "succeeded"} for i in range(self.sb.today_jobs)]
            else:
                r.data = []
        elif self.table == "kurashift_re_deals":
            r.data = list(self.sb.deals)
        else:
            r.data = []
        return r


class FakeSB:
    def __init__(self, deals=None, today_jobs=0):
        self.deals = deals or []
        self.today_jobs = today_jobs
        self.inserts = []
        self.updates = []

    def table(self, name):
        return FakeQuery(self, name)


def sample_deal(deal_id="d-1", *, source="mail", listen="聞く", score=8.0):
    """ふるい（2026-12-05）に全部合う架空の戸建。"""
    return {
        "id": deal_id,
        "title": "見本物件",
        "source": source,
        "status": "info",
        "inquiry_status": "none",
        "match_score": score,
        "structure": "戸建",
        "price_man": 400,
        "yield_pct": 14,
        "summary_json": {
            "grok": {
                "listen_value": listen,
                "location": "愛知県見本市",
                "hazard_flood": "0.5〜3.0m帯",
                "land_appraisal_man": "500",
            }
        },
    }


ACTIVE_TRIAL = {
    "active": True, "trial_id": "trial-test", "reason": "",
    "auto_daily_cap": 3, "auto_weekly_cap": 10,
}


def setUpModule():
    import jarvis_inquiry_sieve as sieve

    global _TRIAL_PATCH
    _TRIAL_PATCH = mock.patch.object(sieve, "trial_status", return_value=ACTIVE_TRIAL)
    _TRIAL_PATCH.start()


def tearDownModule():
    _TRIAL_PATCH.stop()


TIER3_EV = {"tier3": True, "tier3_eligible": True, "has_to": True, "badges": []}


class StopSwitchTest(unittest.TestCase):
    def test_env_stops(self):
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: "1"}):
            self.assertTrue(rules.inquiry_send_stop_reason({}))

    def test_config_stops(self):
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: ""}):
            self.assertEqual(
                rules.inquiry_send_stop_reason({rules.SEND_STOP_KEY: True}),
                "config:inquiry_send_stop",
            )
            self.assertEqual(rules.inquiry_send_stop_reason({rules.SEND_STOP_KEY: False}), "")

    def test_repo_config_has_the_one_line_and_is_off(self):
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: ""}):
            cfg = rules.load_config()
            self.assertIn(rules.SEND_STOP_KEY, cfg)
            self.assertEqual(rules.inquiry_send_stop_reason(), "")

    def test_unreadable_config_fails_closed(self):
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: ""}), mock.patch.object(
            rules, "CONFIG_PATH", Path("/nonexistent/inquiry.yaml")
        ):
            self.assertEqual(rules.inquiry_send_stop_reason(), "config_missing")


class OrcaLaneTest(unittest.TestCase):
    def test_is_orca_source(self):
        self.assertTrue(rules.is_orca_source({"source": "orca"}))
        self.assertTrue(rules.is_orca_source({"summary_json": {"research_source": "orca"}}))
        self.assertFalse(rules.is_orca_source({"source": "mail_grok"}))

    def test_orca_is_always_b_even_if_tier3(self):
        with mock.patch.object(rules, "evaluate_inquiry_candidate", return_value=TIER3_EV):
            normal = lib.classify_lane(sample_deal())
            orca = lib.classify_lane(sample_deal(source="orca"))
        self.assertEqual(normal["lane"], "A")
        self.assertTrue(normal.get("auto_send"))
        self.assertEqual(orca["lane"], "B")
        self.assertFalse(orca.get("auto_send"))


class Enqueue511Test(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_stop_blocks_all_sources(self):
        sb = FakeSB()
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: "1"}):
            for auto in (True, False):
                r = lib.enqueue_inquiry_job(sb, sample_deal(), source="t", auto=auto)
                self.assertEqual(r.get("skipped"), "send_stopped")
        self.assertEqual(sb.inserts, [])
        self.assertEqual(sb.updates, [])

    def test_auto_refuses_orca(self):
        sb = FakeSB()
        r = lib.enqueue_inquiry_job(sb, sample_deal(source="orca"), source="t", auto=True)
        self.assertEqual(r.get("skipped"), "orca_requires_b")
        self.assertEqual(sb.inserts, [])

    def test_daily_cap_counts_all_routes_for_auto(self):
        sb = FakeSB(today_jobs=5)
        with mock.patch.object(lib, "daily_send_cap", return_value=5):
            r = lib.enqueue_inquiry_job(sb, sample_deal(), source="t", auto=True)
            self.assertEqual(r.get("skipped"), "daily_cap")
            # 人の Yes（B）は上限で止めない
            human = lib.enqueue_inquiry_job(sb, sample_deal(), source="t", dry_run=True)
            self.assertTrue(human.get("dry_run"))
        sb2 = FakeSB(today_jobs=4)
        with mock.patch.object(lib, "daily_send_cap", return_value=5):
            r2 = lib.enqueue_inquiry_job(sb2, sample_deal(), source="t", dry_run=True, auto=True)
        self.assertTrue(r2.get("dry_run"))
        self.assertEqual(sb.inserts + sb2.inserts, [])


class Tier3NoDirectSendTest(unittest.TestCase):
    def _run(self, argv, deals, env_stop=""):
        import jarvis_kurashift_re_tier3_auto_send as t3

        sb = FakeSB(deals=deals)
        boom = mock.Mock(side_effect=AssertionError("direct send must not happen"))
        fake_inquiry = mock.MagicMock()
        fake_inquiry.send_inquiry = boom
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: env_stop}), mock.patch.object(
            t3, "sb_client", return_value=sb
        ), mock.patch.object(
            rules, "evaluate_inquiry_candidate", return_value=TIER3_EV
        ), mock.patch.object(
            t3, "evaluate_inquiry_candidate", return_value=TIER3_EV
        ), mock.patch.object(
            rules, "deal_vendor_key", side_effect=lambda d: f"vendor:{d.get('id')}"
        ), mock.patch.object(lib, "daily_send_cap", return_value=5), mock.patch.dict(
            sys.modules, {"jarvis_kurashift_re_inquiry": fake_inquiry}
        ), mock.patch.object(
            t3, "send_line_notification", side_effect=AssertionError("no LINE in test")
        ), mock.patch.object(sys, "argv", ["t3", *argv]), redirect_stdout(buf):
            rc = t3.main()
        boom.assert_not_called()
        return rc, buf.getvalue(), sb

    def test_dry_run_routes_through_114_without_sending(self):
        deals = [sample_deal("d-a"), sample_deal("d-orca", source="orca")]
        rc, out, sb = self._run(["--i-confirm-send", "--dry-run-send"], deals)
        self.assertEqual(rc, 0)
        self.assertIn('"direct_send": 0', out)
        self.assertIn("lane=A", out)
        self.assertIn("lane=B", out)  # orca は必ず B
        self.assertIn("511 へ（dry-run）", out)
        self.assertEqual(sb.inserts, [])

    def test_stop_sends_nothing(self):
        rc, out, sb = self._run(["--i-confirm-send"], [sample_deal()], env_stop="1")
        self.assertEqual(rc, 0)
        self.assertIn("send_stopped", out)
        self.assertEqual(sb.inserts, [])
        self.assertEqual(sb.updates, [])

    def test_script_no_longer_imports_send_inquiry(self):
        src = (SCRIPTS / "jarvis_kurashift_re_tier3_auto_send.py").read_text(encoding="utf-8")
        self.assertNotIn("send_inquiry", src)


class WorkerHoldsJobsWhenStoppedTest(unittest.TestCase):
    def test_inquiry_job_is_not_claimed(self):
        import jarvis_kurashift_job_worker as w

        sb = FakeSB()
        row = {"id": "job-1", "job_type": "re_deal_inquiry_send", "payload": {"deal_id": "d-1"}}
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: "1"}), mock.patch.object(
            w, "load_allowed", return_value={"re_deal_inquiry_send"}
        ), mock.patch.object(w, "claim_job", side_effect=AssertionError("must not claim")):
            self.assertEqual(w.run_one(sb, row, dry_run=False), "send_stopped")
        self.assertEqual(sb.updates, [])


class SendInquiryFinalGateTest(unittest.TestCase):
    def test_send_inquiry_refuses_when_stopped(self):
        try:
            import jarvis_kurashift_re_inquiry as inq
        except ImportError as e:  # Google ライブラリが無い環境
            self.skipTest(str(e))
        deal = sample_deal()
        preview = {"to": "agent@example.com", "subject": "s", "body": "b", "inquiry_channel": "agent_email"}
        with mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: "1"}), mock.patch.object(
            inq, "get_deal", return_value=deal
        ), mock.patch.object(inq, "build_preview", return_value=preview), mock.patch.object(
            inq, "default_from_account", return_value="estate"
        ), mock.patch.object(
            inq, "gmail_for_account", side_effect=AssertionError("gmail must not be called")
        ), mock.patch.object(
            inq, "_run_inquiry_311_gate", side_effect=AssertionError("must stop before 311")
        ), redirect_stdout(io.StringIO()):
            r = inq.send_inquiry(
                FakeSB(), "d-1", to_email="agent@example.com", subject=None, body=None,
                confirm=True, dry_run=False,
            )
        self.assertEqual(r.get("error"), "send_stopped")


if __name__ == "__main__":
    unittest.main()
