"""ふるい試しの見直し: 「送らなければよかった」の印と --trial-summary（2026-12-05）。

架空データだけを使う。DB は偽物、送信も本番書き込みもしない。
"""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_property_gate_lib as lib  # noqa: E402


class Q:
    def __init__(self, sb, table):
        self.sb, self.table, self.op, self.f = sb, table, "select", []

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.f.append((k, v))
        return self

    def in_(self, k, v):
        self.f.append((k, tuple(v)))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def update(self, row):
        self.op = "update"
        self.row = row
        return self

    def execute(self):
        class R:
            data: list = []

        r = R()
        if self.op == "update":
            did = dict(self.f).get("id")
            self.sb.updates.append((did, self.row))
            r.data = []
        elif self.table == "kurashift_jobs":
            r.data = list(self.sb.jobs)
        elif self.table == "kurashift_re_deals":
            f = dict(self.f)
            ids = f.get("id")
            if isinstance(ids, tuple):
                r.data = [d for d in self.sb.deals if d["id"] in ids]
            else:
                r.data = [d for d in self.sb.deals if d["id"] == ids]
        return r


class SB:
    def __init__(self, deals=(), jobs=()):
        self.deals, self.jobs, self.updates = list(deals), list(jobs), []

    def table(self, name):
        return Q(self, name)


def trial_deal(did, *, replied=False, regret=False, trial_id="trial-test"):
    gate = {"decision": "yes", "auto": True, "trial_id": trial_id, "reason_code": "sieve_pass"}
    if regret:
        gate["trial_regret"] = True
    return {
        "id": did,
        "title": "見本",
        "inquiry_status": "has_reply" if replied else "awaiting_reply",
        "summary_json": {"property_gate": gate},
    }


def job(did, status="succeeded", trial_id="trial-test"):
    return {"id": f"j-{did}", "status": status,
            "payload": {"deal_id": did, "trial_id": trial_id, "auto": True}}


class RegretMarkTest(unittest.TestCase):
    def test_mark_sets_fields_only_in_property_gate(self):
        sb = SB([trial_deal("d1")])
        r = lib.mark_trial_regret(sb, "d1", reason="利回りの前提が違った", by="100こんぶ隊長")
        self.assertTrue(r["ok"])
        did, row = sb.updates[0]
        self.assertEqual(did, "d1")
        self.assertEqual(set(row), {"summary_json", "updated_at"})  # 送信の状態には触れない
        gate = row["summary_json"]["property_gate"]
        self.assertTrue(gate["trial_regret"])
        self.assertEqual(gate["trial_regret_reason"], "利回りの前提が違った")
        self.assertEqual(gate["trial_regret_by"], "100こんぶ隊長")
        self.assertEqual(gate["trial_id"], "trial-test")

    def test_reason_required(self):
        sb = SB([trial_deal("d1")])
        self.assertEqual(lib.mark_trial_regret(sb, "d1", reason=" ", by="x")["error"], "reason_missing")
        self.assertEqual(sb.updates, [])

    def test_only_trial_auto_send(self):
        d = trial_deal("d1")
        d["summary_json"]["property_gate"].pop("trial_id")
        sb = SB([d])
        r = lib.mark_trial_regret(sb, "d1", reason="r", by="x")
        self.assertEqual(r["error"], "not_trial_auto_send")
        self.assertEqual(sb.updates, [])

    def test_not_found(self):
        self.assertEqual(lib.mark_trial_regret(SB(), "nope", reason="r", by="x")["error"], "deal_not_found")

    def test_dry_run_writes_nothing(self):
        sb = SB([trial_deal("d1")])
        r = lib.mark_trial_regret(sb, "d1", reason="r", by="x", dry_run=True)
        self.assertTrue(r["dry_run"] and r["trial_regret"])
        self.assertEqual(sb.updates, [])

    def test_undo(self):
        sb = SB([trial_deal("d1", regret=True)])
        r = lib.mark_trial_regret(sb, "d1", reason="", by="x", undo=True)
        self.assertFalse(r["trial_regret"])
        self.assertNotIn("trial_regret", sb.updates[0][1]["summary_json"]["property_gate"])


class TrialSummaryTest(unittest.TestCase):
    def test_counts(self):
        deals = [
            trial_deal("d1", replied=True),
            trial_deal("d2", regret=True),
            trial_deal("d3", replied=True, regret=True),
            trial_deal("d4"),
            trial_deal("other", trial_id="old-trial"),
        ]
        jobs = [job("d1"), job("d2"), job("d3"), job("d4"), job("d5", status="queued"),
                job("other", trial_id="old-trial")]
        r = lib.trial_summary(SB(deals, jobs), "trial-test")
        self.assertEqual(r["queued"], 5)
        self.assertEqual(r["by_status"], {"succeeded": 4, "queued": 1})
        self.assertEqual(r["sent"], 4)
        self.assertEqual(r["replied"], 2)
        self.assertEqual(r["reply_rate"], 0.5)
        self.assertEqual(r["regret"], 2)
        self.assertEqual(sorted(r["regret_deal_ids"]), ["d2", "d3"])

    def test_empty(self):
        r = lib.trial_summary(SB(), "trial-test")
        self.assertEqual((r["sent"], r["reply_rate"], r["regret"]), (0, None, 0))


class CliTest(unittest.TestCase):
    def run_cli(self, argv, sb):
        import jarvis_property_gate_114 as g

        buf = io.StringIO()
        with mock.patch.object(g, "sb_client", return_value=sb), \
                mock.patch.object(g, "os_disabled", return_value=False), \
                mock.patch.object(g, "load_state", return_value={"deals": {}}), \
                mock.patch.object(sys, "argv", ["gate114", *argv]), redirect_stdout(buf):
            rc = g.main()
        line = [x for x in buf.getvalue().splitlines() if x.startswith("KURASHIFT_RESULT:")][-1]
        return rc, json.loads(line.split(":", 1)[1])

    def test_cli_trial_regret(self):
        sb = SB([trial_deal("d1")])
        rc, r = self.run_cli(["--trial-regret", "d1", "--reason", "相場より高かった", "--by", "100"], sb)
        self.assertEqual((rc, r["trial_regret"]), (0, True))
        self.assertEqual(len(sb.updates), 1)

    def test_cli_trial_regret_dry_run_and_missing_reason(self):
        sb = SB([trial_deal("d1")])
        rc, r = self.run_cli(["--trial-regret", "d1", "--reason", "r", "--dry-run"], sb)
        self.assertTrue(r["dry_run"])
        rc2, r2 = self.run_cli(["--trial-regret", "d1"], sb)
        self.assertEqual((rc2, r2["error"]), (1, "reason_missing"))
        self.assertEqual(sb.updates, [])

    def test_cli_trial_summary(self):
        import jarvis_inquiry_sieve as sieve

        sb = SB([trial_deal("d1", replied=True, regret=True)], [job("d1")])
        with mock.patch.object(sieve, "trial_status", return_value={"active": True, "trial_id": "trial-test"}):
            rc, r = self.run_cli(["--trial-summary"], sb)
        self.assertEqual((rc, r["sent"], r["reply_rate"], r["regret"]), (0, 1, 1.0, 1))


if __name__ == "__main__":
    unittest.main()
