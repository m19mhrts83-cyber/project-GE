"""アイテム520: 613 Zaim鮮度・二重取込の事前チェック。見送り・起こす・読めない の3通り（架空の結果だけ。Zaim・Slack に触れない）。"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_zaim_freshness_613 as z613  # noqa: E402
import precheck_zaim_613 as pc  # noqa: E402

JST = timezone(timedelta(hours=9))


def result(*, stale=1, missing=0, broken=3, stale_ids=("aaaa1111",), type_b=3, same_day=510,
           failures=(), import_verdict="ok", csv_check="ok", bank="fresh", online="fresh", status="partial"):
    problems = []
    if stale or missing:
        problems.append(f"遅れ{stale}・未検出{missing}")
    if broken:
        problems.append(f"連携切れ{broken}")
    return {
        "run_id": "613-20261221-130000", "mode": "dry-run", "status": status,
        "summary": {"csv_rows": 9032, "csv_found": True, "freshness": "stale" if problems else "fresh",
                    "freshness_problems": problems, "csv_check": csv_check, "csv_import_last_run": import_verdict,
                    "dup_type_b": type_b, "dup_same_day_same_amount": same_day, "dup_undecided": type_b + same_day,
                    "failures": list(failures)},
        "steps": [{"step": "freshness", "state": "executed", "bank_sync": bank, "online_accounts": online,
                   "accounts": {"ok": 13, "alive_no_txn": 4, "stale": stale, "missing": missing, "unlinkable": 2},
                   "stale_ids": list(stale_ids), "online_link_broken": broken, "problems": problems,
                   "verdict": "unverified" if "unverified" in (bank, online) else ("stale" if problems else "fresh")}],
    }


class PrecheckZaim613Test(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.state = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def set_prev(self, d):
        (self.state / "latest.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    def run_with(self, cur):
        return pc.run(self.state, trial_fn=lambda _s: copy.deepcopy(cur))

    # ---- 見送り
    def test_same_problems_skip(self):
        self.set_prev(result())
        line, code = self.run_with(result(same_day=520))  # 同日同額の増加では起こさない
        self.assertEqual(code, 1)
        self.assertTrue(line.startswith("seen=9032 new=0 "))
        self.assertIn("link_broken=3", line)

    def test_fewer_problems_skip(self):
        self.set_prev(result())
        self.assertEqual(self.run_with(result(broken=1, stale=0, stale_ids=(), type_b=2))[1], 1)

    def test_disabled_skip(self):
        self.set_prev(result())
        line, code = self.run_with({"run_id": "x", "status": "skipped_disabled", "steps": []})
        self.assertEqual(code, 1)
        self.assertTrue(line.startswith("seen=0 new=0"))

    # ---- 起こす
    def test_wake_cases(self):
        cases = {
            "failures": result(failures=["CSV 読み取り失敗:OSError"], status="failed"),
            "import_failed": result(import_verdict="last_run_failed"),
            "fresh_up:link_broken": result(broken=4),
            "fresh_up:stale": result(stale=2, stale_ids=("aaaa1111", "bbbb2222")),
            "stale_id_new": result(stale_ids=("cccc3333",)),
            "fresh_new:missing": result(missing=1),
            "fresh_new:bank_sync_old": result(bank="old"),
            "fresh_new:csv_lag": result(csv_check="stale"),
            "dup_b_up": result(type_b=4),
            "csv_ng": result(csv_check="ng"),
        }
        for reason, cur in cases.items():
            with self.subTest(reason=reason):
                self.set_prev(result())
                line, code = self.run_with(cur)
                self.assertEqual(code, 0, line)
                self.assertIn(reason, line)
                self.assertRegex(line, r"^seen=\d+ new=[1-9]")

    def test_new_problem_from_clean(self):
        self.set_prev(result(stale=0, broken=0, stale_ids=()))
        line, code = self.run_with(result(stale=0, broken=1, stale_ids=()))
        self.assertEqual(code, 0)
        self.assertIn("fresh_new:link_broken", line)

    # ---- 読めない・形が変わった
    def test_no_prev_wakes(self):
        line, code = self.run_with(result())
        self.assertEqual(code, 0)
        self.assertIn("error=prev", line)
        (self.state / "latest.json").write_text("{壊れ", encoding="utf-8")
        self.assertEqual(self.run_with(result())[1], 0)
        self.set_prev({"run_id": "old"})  # 形が違う前回
        self.assertIn("error=prev", self.run_with(result())[0])

    def test_trial_error_wakes(self):
        self.set_prev(result())

        def boom(_s):
            raise TimeoutError

        line, code = pc.run(self.state, trial_fn=boom)
        self.assertEqual(code, 0)
        self.assertIn("error=trial", line)

    def test_shape_change_wakes(self):
        self.set_prev(result())
        line, code = self.run_with({"run_id": "x", "status": "ok", "summary": {}})
        self.assertEqual(code, 0)
        self.assertIn("error=shape", line)

    def test_unverified_sources_wake(self):
        self.set_prev(result(online="unverified"))
        line, code = self.run_with(result(online="unverified"))  # 前回も読めなくても起こす
        self.assertEqual(code, 0)
        self.assertIn("unverified:freshness", line)
        cur = result()
        cur["summary"].update(csv_found=False, csv_check=None, csv_rows=0)
        self.set_prev(result())
        self.assertIn("unverified:csv", self.run_with(cur)[0])

    # ---- 本物の試運転（架空の元）と組み合わせる: latest.json を上書きする前に前回を読む
    def test_real_trial_prev_read_before_overwrite(self):
        now = datetime(2026, 12, 21, 13, 0, tzinfo=JST)
        src = z613.write_sample(self.state / "sample_input", now)

        def trial(state_dir):
            r = z613.run_trial(src, state_dir, now, {}, trigger=pc.TRIGGER)
            z613.save_run(r, state_dir)  # sample=False 扱いなので latest.json を上書きする
            return r

        line1, code1 = pc.run(self.state, trial_fn=trial)
        self.assertEqual(code1, 0)  # 初回は前回なし
        self.assertIn("error=prev", line1)
        line2, code2 = pc.run(self.state, trial_fn=trial)
        self.assertEqual(code2, 1, line2)  # 2回目は同じ問題だけ
        latest = json.loads((self.state / "latest.json").read_text(encoding="utf-8"))
        n01 = next(s for s in latest["steps"] if s["step"] == "n01")
        self.assertEqual(n01["trigger"], pc.TRIGGER)

    def test_main_prints_last_line(self):
        import contextlib
        import io
        self.set_prev(result())
        orig = pc.run_trial_subprocess
        pc.run_trial_subprocess = lambda _s: result()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = pc.main(["--state-dir", str(self.state)])
        finally:
            pc.run_trial_subprocess = orig
        self.assertEqual(code, 1)
        self.assertRegex(buf.getvalue().strip().splitlines()[-1], r"^seen=9032 new=0 ")


if __name__ == "__main__":
    unittest.main()
