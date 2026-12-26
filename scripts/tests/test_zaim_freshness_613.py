"""613 Zaim鮮度・二重取込係（試運転）: 架空の入力と一時フォルダだけ。Zaim・Supabase・Slack には触れない。"""
import csv
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_zaim_freshness_613 as m  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=JST)
HEAD = m.SAMPLE_CSV[0]


def row(date="2026-12-18", pay="カードX", amt="1000", shop="店A", item="", memo="", cat="食費", setting="集計に含める", transfer="0"):
    return [date, "payment", cat, "", pay, "-", item, memo, shop, "JPY", "0", amt, transfer, "0", setting]


class Base(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.state = self.tmp / "state"
        self.state.mkdir()

    def write_csv(self, rows):
        p = self.tmp / "z.csv"
        with p.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([HEAD] + rows)
        return p

    def src(self, csv_path, *, bank=True, online=True, age_h=1, ok=True):
        iso = (NOW - timedelta(hours=age_h)).strftime("%Y-%m-%dT%H:%M:%S%z")
        d = self.tmp / "src"
        d.mkdir(exist_ok=True)
        if bank:
            (d / "b.json").write_text(json.dumps({"updated_at": iso, "ok": [{"id": "1"}], "stale": [], "missing": [],
                                                  "alive_no_txn": [], "unlinkable": []}))
        if online:
            (d / "o.json").write_text(json.dumps({"fetched_at": iso, "status": "ok", "accounts": [{"account": "x"}]}))
        (d / "c.json").write_text(json.dumps({"last_ok": ok, "last_success_at": iso, "csv_path": str(csv_path)}))
        return {"bank_sync": d / "b.json", "online": d / "o.json", "csv_weekly": d / "c.json", "csv": None}

    def run_it(self, src, env=None, **kw):
        return m.run_trial(src, self.state, NOW, env or {}, **kw)


class DupCandidates(Base):
    def test_type_b_and_same_day(self):
        rows = [row(), row(item="牛乳"),
                row(date="2026-12-19", shop="店B", amt="500"), row(date="2026-12-19", shop="店C", amt="500"),
                row(date="2026-12-19", amt="300", cat="交通"), row(date="2026-12-19", amt="300", cat="交通")]
        c = m.find_dup_candidates([dict(zip(HEAD, r)) for r in rows])
        self.assertEqual((len(c["type_b"]), len(c["same_day_same_amount"])), (1, 1))

    def test_excluded_transfer_and_zero_ignored(self):
        rows = [row(setting="集計に含めない"), row(setting="集計に含めない", item="x"),
                row(transfer="100"), row(transfer="100", item="y"), row(amt="0"), row(amt="0")]
        c = m.find_dup_candidates([dict(zip(HEAD, r)) for r in rows])
        self.assertEqual((c["type_b"], c["same_day_same_amount"]), ([], []))

    def test_output_has_no_names(self):
        rows = [row(shop="秘密の店"), row(shop="秘密の店", item="a")]
        c = m.find_dup_candidates([dict(zip(HEAD, r)) for r in rows])
        self.assertNotIn("秘密", json.dumps(c, ensure_ascii=False))


class Trial(Base):
    def test_all_fresh_ok(self):
        r = self.run_it(self.src(self.write_csv([row(date="2026-12-20")])))
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["freshness"], "fresh")
        self.assertEqual(r["summary"]["dup_undecided"], 0)

    def test_old_cache_is_stale_not_ok(self):
        r = self.run_it(self.src(self.write_csv([row(date="2026-12-20")]), age_h=200))
        self.assertEqual(r["summary"]["freshness"], "stale")
        self.assertEqual(r["status"], "partial")

    def test_unreadable_source_is_unverified_not_fresh(self):
        r = self.run_it(self.src(self.write_csv([row()]), bank=False))
        self.assertEqual(r["summary"]["freshness"], "unverified")
        self.assertNotEqual(r["status"], "ok")

    def test_last_import_failed_not_ok(self):
        r = self.run_it(self.src(self.write_csv([row(date="2026-12-20")]), ok=False))
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["summary"]["csv_import_last_run"], "last_run_failed")

    def test_missing_csv_unverified(self):
        r = self.run_it(self.src(self.tmp / "none.csv"))
        self.assertFalse(r["summary"]["csv_found"])
        self.assertTrue(any(s["step"] == "n06" and s["state"] == "skipped" for s in r["steps"]))

    def test_missing_columns_ng(self):
        p = self.tmp / "bad.csv"
        p.write_text("日付,支出\n2026-12-20,100\n", encoding="utf-8")
        r = self.run_it(self.src(p))
        self.assertEqual(r["summary"]["csv_check"], "ng")

    def test_row_drop_vs_previous_is_ng(self):
        (self.state / "latest.json").write_text(json.dumps({"summary": {"csv_rows": 100}}))
        r = self.run_it(self.src(self.write_csv([row(date="2026-12-20")])))
        self.assertEqual(r["summary"]["csv_check"], "ng")

    def test_disable_switch_does_nothing(self):
        r = self.run_it(self.src(self.write_csv([row()])), env={"JARVIS_ZAIM_FRESHNESS_613_DISABLE": "1"})
        self.assertEqual(r["status"], "skipped_disabled")

    def test_dry_run_does_not_touch_production_state(self):
        s = self.src(self.write_csv([row(item="a"), row()]))
        before = {k: v.read_bytes() for k, v in s.items() if v}
        r = self.run_it(s)
        m.save_run(r, self.state)
        self.assertEqual(before, {k: v.read_bytes() for k, v in s.items() if v})
        self.assertTrue((self.state / "daily_log.jsonl").is_file())
        self.assertTrue(all(st["state"] == "not_run" for st in r["steps"] if st["step"] in ("n19", "n22", "n23", "n24")))

    def test_sample_mode_end_to_end(self):
        src = m.write_sample(self.tmp / "smp", NOW)
        r = self.run_it(src, sample=True)
        self.assertEqual(r["summary"]["dup_type_b"], 1)
        m.save_run(r, self.state)
        self.assertFalse((self.state / "latest.json").exists())

    def test_cli_has_no_apply(self):
        with self.assertRaises(SystemExit):
            m.main(["trial", "--apply"])


if __name__ == "__main__":
    unittest.main()
