"""Orca 自動実行の回数台帳（automation_runs_ledger）。重複除き・月の集計・orca の探し方。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import automation_runs_ledger as led  # noqa: E402

# 2026-12-01 00:00 JST = 2026-11-30 15:00 UTC
DEC1_JST_MS = 1_796_050_800_000


def run(rid, aid, status, t, num=1):
    return {"id": rid, "automationId": aid, "runNumber": num, "scheduledFor": t, "createdAt": t + 1000,
            "status": status, "trigger": "scheduled",
            "precheckResult": {"stdout": "本文は記録しない", "exitCode": 1}, "error": "x"}


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "a" / "runs.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_dedupes_and_drops_body(self):
        names = {"A": "判断ボタン"}
        rows = [led.to_row(run("r1", "A", "skipped_precheck", DEC1_JST_MS), names),
                led.to_row(run("r2", "A", "completed", DEC1_JST_MS), names)]
        self.assertEqual(len(led.append_new(self.path, rows)), 2)
        self.assertEqual(len(led.append_new(self.path, rows)), 0)
        saved = led.read_ledger(self.path)
        self.assertEqual([r["run_id"] for r in saved], ["r1", "r2"])
        self.assertEqual(set(saved[0]), set(led.FIELDS))
        self.assertNotIn("本文", self.path.read_text(encoding="utf-8"))

    def test_report_month_boundary_in_jst(self):
        rows = [
            {"run_id": "a", "automation_id": "A", "name": "甲", "scheduledFor": DEC1_JST_MS - 1, "status": "completed"},
            {"run_id": "b", "automation_id": "A", "name": "甲", "scheduledFor": DEC1_JST_MS, "status": "skipped_precheck"},
            {"run_id": "c", "automation_id": "A", "name": "甲", "scheduledFor": DEC1_JST_MS + 5, "status": "completed"},
            {"run_id": "d", "automation_id": "B", "name": "乙", "scheduledFor": None, "createdAt": DEC1_JST_MS + 9,
             "status": "failed"},
        ]
        rep = led.build_report(rows, "2026-12")
        self.assertEqual((rep["total"], rep["skipped_precheck"], rep["completed"], rep["other"]), (3, 1, 1, 1))
        self.assertEqual(rep["by_automation"][0]["name"], "甲")
        self.assertEqual(led.build_report(rows, "2026-11")["total"], 1)

    def test_report_counts_number_gaps_as_skipped(self):
        # Orca 1.4.322 は見送りを新しい 10 回しか残さない。番号 2〜4 は 11 月、6〜9 は 12 月の抜け
        five = 5 * 60_000
        rows = [led.to_row(run(f"r{n}", "A", st, DEC1_JST_MS + (n - 5) * five, n), {"A": "甲"})
                for n, st in ((1, "completed"), (5, "skipped_precheck"), (10, "completed"))]
        rows.append(led.to_row(run("b7", "B", "completed", DEC1_JST_MS, 7), {"B": "乙"}))  # 他の自動実行とは混ぜない
        rep = led.build_report(rows, "2026-12")
        self.assertEqual((rep["total"], rep["skipped_precheck"], rep["completed"], rep["inferred"]), (7, 5, 2, 4))
        nov = led.build_report(rows, "2026-11")
        self.assertEqual((nov["skipped_precheck"], nov["completed"], nov["inferred"]), (3, 1, 3))

    def test_collect_exit_code_and_summary(self):
        rows = [led.to_row(run("r1", "A", "skipped_precheck", DEC1_JST_MS), {})]
        with patch.object(led, "find_orca", return_value="orca"), \
                patch.object(led, "fetch_rows", return_value=(rows, [])):
            out = io.StringIO()
            with redirect_stdout(out):
                code = led.main(["--ledger", str(self.path), "collect"])
            self.assertEqual(code, 1)
            self.assertIn("新しく1件（見送り 1・完了 0・その他 0）", out.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(led.main(["--ledger", str(self.path), "collect", "--exit0"]), 0)

    def test_collect_failure_keeps_exit1(self):
        with patch.object(led, "find_orca", side_effect=SystemExit("無い")), redirect_stdout(io.StringIO()):
            self.assertEqual(led.main(["--ledger", str(self.path), "collect"]), 1)
        self.assertFalse(self.path.exists())

    def test_find_orca_order(self):
        app = Path(self.tmp.name) / "orca"
        app.write_text("")
        self.assertEqual(led.find_orca({"ORCA_CLI_COMMAND": "/x/orca", "PATH": ""}, lambda *a, **k: "/p/orca", app),
                         "/x/orca")
        self.assertEqual(led.find_orca({"PATH": "/p"}, lambda *a, **k: "/p/orca", app), "/p/orca")
        self.assertEqual(led.find_orca({"PATH": "/usr/bin"}, lambda *a, **k: None, app), str(app))
        with self.assertRaises(SystemExit):
            led.find_orca({}, lambda *a, **k: None, Path(self.tmp.name) / "none")

    def test_report_json_cli(self):
        led.append_new(self.path, [led.to_row(run("r1", "A", "completed", DEC1_JST_MS), {"A": "甲"})])
        out = io.StringIO()
        with redirect_stdout(out):
            led.main(["--ledger", str(self.path), "report", "--month", "2026-12", "--json"])
        self.assertEqual(json.loads(out.getvalue())["completed"], 1)


if __name__ == "__main__":
    unittest.main()
