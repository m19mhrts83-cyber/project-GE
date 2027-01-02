"""scripts/jarvis_kurashift_lifeplan.py のテスト。

Supabase・Zaim・Numbers には繋がない（sb_client と subprocess.run は偽物）。CSV・playbook は
一時フォルダに作る架空のものだけ。ブラウザ・画面・ログイン・launchd も使わない。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_lifeplan as lp  # noqa: E402

_SUMMARY = """\
カテゴリ,収入（円）,支出（円）
0.給与,"1,000",0
1.住まい,0,300
10.2こども教育,0,100
B.投資信託,0,200
19.賃貸A,500,200
合計,1500,800
"""

_RAW = """\
日付,カテゴリ,支出
2025-01-05,α.積立,100
2025-02-01,β.食費,300
2024-12-31,β.食費,999
2025-03-01,γ.学び,50
"""

_PLAYBOOK = """\
numbers:
  canonical_path: {numbers}
lifeplan_routine:
  abg_targets:
    alpha_save_pct: 25
    beta_living_pct: 55
    gamma_self_pct: 20
"""


def _result_line(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.startswith("KURASHIFT_RESULT:")]
    assert lines, text
    return json.loads(lines[-1][len("KURASHIFT_RESULT:") :])


class LifeplanTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tax = self.root / "tax"
        self.state = self.root / "state"
        self.numbers = self.root / "plan.numbers"
        self.playbook = self.root / "playbook.yaml"
        self.playbook.write_text(
            _PLAYBOOK.format(numbers=self.numbers), encoding="utf-8"
        )
        self.env = mock.patch.dict(
            os.environ,
            {
                "KURASHIFT_LIFEPLAN_TAX_DIR": str(self.tax),
                "KURASHIFT_PLAYBOOK": str(self.playbook),
                "KURASHIFT_LIFEPLAN_NUMBERS": "",
                "JARVIS_SUPABASE_URL": "",
                "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "",
            },
        )
        self.env.start()
        self.state_patch = mock.patch.object(lp, "STATE", self.state)
        self.state_patch.start()

    def tearDown(self) -> None:
        self.state_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def run_main(self, *argv: str) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lp.main(list(argv))
        self.assertEqual(rc, 0)
        return _result_line(buf.getvalue())


class ConfigTest(unittest.TestCase):
    def test_tax_dir_env_first(self) -> None:
        self.assertEqual(
            lp.tax_dir({"KURASHIFT_LIFEPLAN_TAX_DIR": "/x/tax"}), Path("/x/tax")
        )

    def test_tax_dir_from_onedrive_root(self) -> None:
        self.assertEqual(
            lp.tax_dir({"JARVIS_ONEDRIVE_ROOT": "/od"}), Path("/od") / lp.TAX_DIR_REL
        )

    def test_tax_dir_default_under_home(self) -> None:
        self.assertTrue(str(lp.tax_dir({})).startswith(str(Path.home())))

    def test_no_hardcoded_home_path_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_kurashift_lifeplan.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)

    def test_resolve_python_falls_back_to_current(self) -> None:
        with mock.patch.object(lp.Path, "home", return_value=Path("/nonexistent-home")):
            self.assertEqual(
                lp.resolve_python({"KURASHIFT_LIFEPLAN_PYTHON": "/nope/python"}),
                str(Path(sys.executable)),
            )

    def test_resolve_python_env(self) -> None:
        self.assertEqual(
            lp.resolve_python({"KURASHIFT_LIFEPLAN_PYTHON": sys.executable}),
            sys.executable,
        )

    def test_zaim_headless_env(self) -> None:
        self.assertTrue(lp.zaim_headless_default({"KURASHIFT_LIFEPLAN_ZAIM_HEADLESS": "1"}))
        self.assertFalse(lp.zaim_headless_default({}))

    def test_redact_hides_secret_values(self) -> None:
        env = {"SOME_SERVICE_ROLE_KEY": "abcdef123456", "PLAIN_DIR": "/tmp/abcdefgh"}
        out = lp.redact("x abcdef123456 y /tmp/abcdefgh", env)
        self.assertNotIn("abcdef123456", out)
        self.assertIn("/tmp/abcdefgh", out)


class ClassifyTest(unittest.TestCase):
    def test_buckets(self) -> None:
        self.assertEqual(lp.classify_abg("0.給与"), "income")
        self.assertEqual(lp.classify_abg("α.積立"), "alpha")
        self.assertEqual(lp.classify_abg("β.食費"), "beta")
        self.assertEqual(lp.classify_abg("γ.学び"), "gamma")
        self.assertEqual(lp.classify_abg("19.賃貸A"), "delta_re")
        self.assertEqual(lp.classify_abg("10.2こども教育"), "gamma")
        self.assertEqual(lp.classify_abg("B.投資信託"), "alpha")
        self.assertEqual(lp.classify_abg("1.住まい"), "beta")

    def test_parse_yen(self) -> None:
        self.assertEqual(lp.parse_yen("1,234円"), 1234)
        self.assertEqual(lp.parse_yen(""), 0)
        self.assertEqual(lp.parse_yen("abc"), 0)


class IngestTest(LifeplanTestBase):
    def _put_summary(self, year: int = 2025) -> None:
        d = self.tax / f"{year}年度"
        d.mkdir(parents=True)
        (d / f"Zaim_ライフプラン_サマリー_{year}年度.csv").write_text(_SUMMARY, encoding="utf-8")

    def test_dry_run_writes_nothing(self) -> None:
        self._put_summary()
        with mock.patch.object(lp, "sb_client") as sb:
            res = self.run_main("--step", "ingest_actuals", "--year", "2025", "--dry-run")
        sb.assert_not_called()
        self.assertFalse(self.state.exists())
        m = res["metrics"]
        self.assertEqual(m["income_household_jpy"], 1000)
        self.assertEqual(m["expense_beta_jpy"], 300)
        self.assertEqual(m["expense_gamma_jpy"], 100)
        self.assertEqual(m["expense_alpha_jpy"], 200)
        self.assertEqual(m["re19"]["cf_jpy"], 300)
        self.assertEqual(m["beta_pct"], 30.0)
        self.assertEqual(m["targets"]["alpha_save_pct"], 25)
        self.assertTrue(res["ready_for_revise"])
        self.assertFalse(res["numbers_exists"])

    def test_marks_from_raw_and_ai_is_not_real_estate(self) -> None:
        d = self.tax / "2025年度"
        d.mkdir(parents=True)
        (d / "Zaim_ライフプラン_サマリー_2025年度.csv").write_text(
            "カテゴリ,収入（円）,支出（円）\n0.給与,1000,0\n3C.光熱,0,7\n21F.AI,0,40\n19F.賃貸,0,60\n合計,1000,107\n",
            encoding="utf-8",
        )
        (d / "Zaim.2025年度.csv").write_text(
            "日付,カテゴリ,支出\n2025-01-01,γ.3C.光熱,7\n2025-01-01,δ.21F.AI,40\n2025-01-01,δ.19F.賃貸,60\n",
            encoding="utf-8",
        )
        m = self.run_main("--step", "ingest_actuals", "--year", "2025", "--dry-run")["metrics"]
        self.assertEqual((m["expense_gamma_jpy"], m["expense_beta_jpy"]), (7, 0))
        self.assertEqual((m["expense_delta_re_jpy"], m["re19"]["expense_jpy"]), (100, 60))

    def test_ai_consult_income_is_household_not_real_estate(self) -> None:
        """番号の付け直しの前と後の名前。総収入だけでなく、AI と不動産の内訳まで確かめる"""
        d = self.tax / "2025年度"
        d.mkdir(parents=True)
        for ai, insurance in (
            ("19.5 事業収入(AIコンサル)", "19.6_保険金収入"),
            ("21 事業収入(AIコンサル)", "19.5_保険金収入"),
        ):
            with self.subTest(ai=ai):
                (d / "Zaim_ライフプラン_サマリー_2025年度.csv").write_text(
                    f"カテゴリ,収入（円）,支出（円）\n0.給与,1000,0\n{ai},70,0\n19.1 家賃収入(個人),40,0\n"
                    f"{insurance},3,0\n21F.AIコンサル,0,9\n19F.賃貸,0,60\n合計,1113,69\n",
                    encoding="utf-8",
                )
                m = self.run_main("--step", "ingest_actuals", "--year", "2025", "--dry-run")["metrics"]
                self.assertEqual((m["income_household_jpy"], m["income_ai_consult_jpy"]), (1070, 70))
                self.assertEqual((m["income_delta_re_jpy"], m["expense_delta_re_jpy"]), (43, 69))
                self.assertEqual(
                    sorted(r["category"] for r in m["re19"]["rows"]), sorted(["19.1 家賃収入(個人)", "19F.賃貸", insurance])
                )
                self.assertEqual(m["re19"]["cf_jpy"], -17)

    def test_apply_without_keys_saves_state_only(self) -> None:
        self._put_summary()
        res = self.run_main("--step", "ingest_actuals", "--year", "2025")
        self.assertFalse(res["snapshot_saved"])
        self.assertTrue((self.state / "2025_ingest_actuals.json").is_file())

    def test_snapshot_insert_uses_fake_client(self) -> None:
        self._put_summary()
        fake = mock.MagicMock()
        with mock.patch.object(lp, "sb_client", return_value=fake):
            res = self.run_main("--step", "ingest_actuals", "--year", "2025")
        self.assertTrue(res["snapshot_saved"])
        fake.table.assert_called_with("kurashift_plan_snapshots")

    def test_raw_fallback_filters_year(self) -> None:
        d = self.tax / "2025年度"
        d.mkdir(parents=True)
        (d / "Zaim.2025年度.csv").write_text(_RAW, encoding="utf-8")
        res = self.run_main("--step", "ingest_actuals", "--year", "2025", "--dry-run")
        self.assertEqual(res["metrics"]["expense_beta_jpy"], 300)
        self.assertEqual(res["metrics"]["expense_alpha_jpy"], 100)

    def test_missing_csv(self) -> None:
        res = self.run_main("--step", "ingest_actuals", "--year", "2030", "--dry-run")
        self.assertFalse(res["ready_for_revise"])
        self.assertIsNone(res["metrics"])

    def test_revise_gaps_after_ingest(self) -> None:
        self._put_summary()
        self.run_main("--step", "ingest_actuals", "--year", "2025")
        res = self.run_main("--step", "revise_budget", "--year", "2025", "--dry-run")
        self.assertEqual(res["gaps"]["β"]["delta_pp"], round(30.0 - 55, 1))
        self.assertFalse((self.state / "2025_revise_budget.json").exists())


class PushZaimTest(LifeplanTestBase):
    def test_dry_run_runs_nothing(self) -> None:
        with mock.patch.object(lp.subprocess, "run") as run:
            res = self.run_main("--step", "push_zaim", "--year", "2026", "--dry-run")
        run.assert_not_called()
        self.assertFalse(res["applied"])

    def test_extract_only_without_confirm(self) -> None:
        self.numbers.write_text("x")
        done = mock.MagicMock(returncode=0, stdout="ok", stderr="")
        with mock.patch.object(lp.subprocess, "run", return_value=done) as run:
            res = self.run_main("--step", "push_zaim", "--year", "2026")
        self.assertEqual(run.call_count, 1)
        self.assertIn("--numbers", run.call_args.args[0])
        self.assertFalse(res["live"])

    def test_confirm_apply_passes_headless(self) -> None:
        self.numbers.write_text("x")
        done = mock.MagicMock(returncode=0, stdout="", stderr="")
        with mock.patch.object(lp.subprocess, "run", return_value=done) as run:
            res = self.run_main(
                "--step", "push_zaim", "--year", "2026", "--confirm-apply", "--zaim-headless"
            )
        self.assertEqual(run.call_count, 2)
        apply_cmd = run.call_args_list[1].args[0]
        self.assertIn("--apply", apply_cmd)
        self.assertIn("--headless", apply_cmd)
        self.assertTrue(res["applied"])

    def test_confirm_apply_default_keeps_headed(self) -> None:
        self.numbers.write_text("x")
        done = mock.MagicMock(returncode=0, stdout="", stderr="")
        with mock.patch.object(lp.subprocess, "run", return_value=done) as run:
            self.run_main("--step", "push_zaim", "--year", "2026", "--confirm-apply")
        self.assertNotIn("--headless", run.call_args_list[1].args[0])

    def test_log_redacts_secret(self) -> None:
        self.numbers.write_text("x")
        done = mock.MagicMock(returncode=0, stdout="token=zz9secretzz", stderr="")
        with mock.patch.dict(os.environ, {"FAKE_API_TOKEN": "zz9secretzz"}):
            with mock.patch.object(lp.subprocess, "run", return_value=done):
                res = self.run_main("--step", "push_zaim", "--year", "2026")
        self.assertNotIn("zz9secretzz", res["extract_log"])


class SnapshotTest(LifeplanTestBase):
    def test_targets_from_playbook(self) -> None:
        res = self.run_main("--step", "snapshot", "--year", "2025", "--dry-run")
        self.assertEqual(res["metrics"]["alpha_target_pct"], 25)
        self.assertNotIn("saved", res)

    def test_default_targets_without_playbook(self) -> None:
        with mock.patch.dict(os.environ, {"KURASHIFT_PLAYBOOK": str(self.root / "none.yaml")}):
            res = self.run_main("--step", "snapshot", "--year", "2025", "--dry-run")
        self.assertEqual(res["metrics"]["beta_target_pct"], 60)

    def test_update_century(self) -> None:
        res = self.run_main("--step", "update_century", "--year", "2025")
        self.assertEqual(res["numbers_path"], str(self.numbers))


class WorkerCompatTest(unittest.TestCase):
    def test_worker_commands_parse(self) -> None:
        import jarvis_kurashift_job_worker as w

        for jt in (
            "lifeplan_ingest_actuals",
            "lifeplan_revise_budget",
            "lifeplan_update_century",
            "lifeplan_snapshot",
        ):
            cmd = w.command_for(jt, {"fiscal_year": 2025})
            self.assertEqual(cmd[1], str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"))
        cmd = w.command_for("lifeplan_push_zaim", {"fiscal_year": 2026, "confirm_apply": True})
        self.assertEqual(cmd[2:], ["--step", "push_zaim", "--year", "2026", "--confirm-apply"])
        # 試しは --dry-run を渡す。本番反映の印が一緒に来ても試しを優先する
        for payload in ({"dry_run": True}, {"dry_run": True, "confirm_apply": True}):
            cmd = w.command_for("lifeplan_push_zaim", {"fiscal_year": 2026, **payload})
            self.assertEqual(cmd[2:], ["--step", "push_zaim", "--year", "2026", "--dry-run"])


if __name__ == "__main__":
    unittest.main()
