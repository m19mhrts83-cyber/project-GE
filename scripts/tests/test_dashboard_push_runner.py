"""launchd/dashboard_push_runner.sh の設定・引数・dry-run・--check のテスト（外へはつながない・送信も更新もしない）。

偽の Python（受けた引数を書くだけ）・偽の .env・一時の HOME で動かす。Supabase・Slack・Vpass・Orca は呼ばない。
push が落ちた日も点検まで届くことは test_dashboard_push_runner_814.py が見る。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "dashboard_push_runner.sh"
INSTALLER = REPO / "launchd" / "install_dashboard_push_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
TIMEOUT = Path("/usr/bin/timeout")
SECRET = "dummy-secret-value"
ENV_LINES = "JARVIS_SUPABASE_URL=https://example.invalid\n" f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
STEPS = [
    "jarvis_card_debit_watch.py",
    "jarvis_westudy_weekly_check.py",
    "jarvis_situation_watch.py",
    "jarvis_dashboard_push.py",
    "jarvis_ai_usage_snapshot.py",
    "jarvis_ai_token_kpi.py",
    "jarvis_ui_cycle_814.py",
    "jarvis_ui_cycle_814_815.py",
]


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class DashboardPushRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.seen = self.d / "seen.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        # 1 つ目がスクリプト。-c（--check の import 確かめ）は FAKE_IMPORT_RC で返す。
        # 鍵が .env から届いていなければ 99 で落ちる。届いた設定は seen.log に（鍵の値は書かない）
        self.fake_py.write_text(
            "#!/bin/sh\n"
            '[ "$1" = "-c" ] && exit "${FAKE_IMPORT_RC:-0}"\n'
            's="${1##*/}"; shift\n'
            f'echo "$s${{*:+ $*}}" >> "{self.called}"\n'
            f'echo "$s headless=${{VPASS_PAYMENT_HEADLESS:-}} path1=${{PATH%%:*}}" >> "{self.seen}"\n'
            f'[ "$JARVIS_SUPABASE_SERVICE_ROLE_KEY" = "{SECRET}" ] || exit 99\n'
            'case "$s" in "$FAKE_FAIL") exit 3;; esac\n'
            "exit 0\n",
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "FAKE_", "DASH_PUSH_", "VPASS_"))}
        env.update(
            HOME=str(self.d),
            PATH="/usr/bin:/bin",
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON_MAC=str(self.fake_py),
            JARVIS_DASHBOARD_LOG_DIR=str(self.logs),
            JARVIS_ORCA_BIN_DIR=str(self.d / "orca_bin"),
            FAKE_FAIL="none",
        )
        env.update(extra)
        return subprocess.run([ZSH, "-f", str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _names(self) -> list[str]:
        return [c.split()[0] for c in self._calls()]

    def _seen(self, step: str) -> str:
        return next(x for x in self.seen.read_text(encoding="utf-8").splitlines() if x.startswith(step + " "))

    def _log(self, logs: Path | None = None) -> str:
        found = list((logs or self.logs).glob("push_*.log"))
        self.assertEqual(len(found), 1, found)
        return found[0].read_text(encoding="utf-8")

    # --- 本番の形（偽の子で） ---
    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_no_args_runs_all_steps_in_order_with_same_args(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._names(), STEPS)
        calls = self._calls()
        self.assertEqual(calls[0], "jarvis_card_debit_watch.py --fetch-vpass-if-pending")
        self.assertEqual(calls[1], "jarvis_westudy_weekly_check.py --mark-checked")
        self.assertEqual(calls[3], "jarvis_dashboard_push.py")
        self.assertEqual(calls[7], "jarvis_ui_cycle_814_815.py --agent 815 --post --push-rc 0")
        log = self._log()
        self.assertTrue(log.startswith("# start "))
        self.assertTrue(log.endswith("# end exit=0\n"))
        self.assertIn(f"--current-log {self.logs}/push_", calls[6])
        # Orca の置き場は 6 の時だけ PATH の先頭に入る
        self.assertEqual(self._seen("jarvis_ai_token_kpi.py").split("path1=")[1], str(self.d / "orca_bin"))
        self.assertEqual(self._seen("jarvis_dashboard_push.py").split("path1=")[1], "/usr/bin")

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_push_failure_returns_push_rc_and_skips_usage_snapshot(self):
        p = self._run(FAKE_FAIL="jarvis_dashboard_push.py")
        self.assertEqual(p.returncode, 3)
        self.assertNotIn("jarvis_ai_usage_snapshot.py", self._names())
        self.assertIn("jarvis_ui_cycle_814_815.py --agent 815 --post --push-rc 3", self._calls())
        self.assertIn("# end exit=3", self._log())

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_other_failure_continues(self):
        p = self._run(FAKE_FAIL="jarvis_card_debit_watch.py")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._names(), STEPS)
        self.assertIn("# card_debit_watch exit=3 (continue)", self._log())

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_fetch_vpass_can_be_turned_off(self):
        self.assertEqual(self._run(DASH_PUSH_FETCH_VPASS="0").returncode, 0)
        self.assertEqual(self._calls()[0], "jarvis_card_debit_watch.py")

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_headless_setting_in_env_file_reaches_card_debit_watch(self):
        self.env_file.write_text(ENV_LINES + "VPASS_PAYMENT_HEADLESS=1\n", encoding="utf-8")
        self.assertEqual(self._run().returncode, 0)
        self.assertIn("headless=1 ", self._seen("jarvis_card_debit_watch.py"))

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_defaults_are_under_home(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON_MAC="", JARVIS_DASHBOARD_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._names(), STEPS)
        self.assertIn("# end exit=0", self._log(self.d / "Library" / "Logs" / "jarvis_dashboard"))

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON_MAC="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON_MAC="").returncode, 0)
        self.assertEqual(self._names(), STEPS)

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_missing_env_file_still_runs(self):
        # 従来どおり .env が無くても止まらない（子は鍵が無いので偽物が 99 で落ちる＝push の失敗として返る）
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 99)
        self.assertEqual(self._names(), [s for s in STEPS if s != "jarvis_ai_usage_snapshot.py"])

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._names(), STEPS)
        log = self._log()
        self.assertIn("# env: 読めない行がある", log)
        for out in (p.stdout, p.stderr, log):
            self.assertNotIn("leaked-fragment", out)

    @unittest.skipUnless(TIMEOUT.exists(), "/usr/bin/timeout が無い")
    def test_secret_never_written_to_log(self):
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertNotIn(SECRET, p.stdout + p.stderr + self._log())

    # --- 確かめるだけの形 ---
    def test_dry_run_runs_nothing_and_shows_plan(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.logs.exists())
        self.assertIn("jarvis_card_debit_watch.py --fetch-vpass-if-pending", p.stdout)
        for s in STEPS:
            self.assertIn(s, p.stdout)  # >/dev/null の付いた工程も表示される
        self.assertIn("上限 2400s", p.stdout)
        self.assertIn("Vpass の画面: 画面あり（既定）", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_dry_run_reflects_settings(self):
        p = self._run("--dry-run", DASH_PUSH_LIMIT_SEC="5", VPASS_PAYMENT_HEADLESS="yes", JARVIS_UI_CYCLE_DISABLE="1")
        self.assertEqual(p.returncode, 0)
        self.assertIn("上限 5s", p.stdout)
        self.assertIn("Vpass の画面: 画面なし", p.stdout)
        self.assertNotIn("jarvis_ui_cycle_814", p.stdout)
        p = self._run("--dry-run", DASH_PUSH_FETCH_VPASS="0")
        self.assertIn("Vpass の画面: 開かない", p.stdout)
        self.assertNotIn("--fetch-vpass-if-pending", p.stdout)

    def test_check_runs_nothing_and_prints_no_secret(self):
        p = self._run("--check", DASH_PUSH_TIMEOUT_BIN="/bin/sh", VPASS_ID="x", VPASS_PASSWORD=SECRET)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.logs.exists())
        for s in STEPS:
            self.assertIn(f"OK  工程: {s}", p.stdout)
        self.assertIn("OK  設定 VPASS_PASSWORD: あり", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"JARVIS_SUPABASE_URL={SECRET}\n", encoding="utf-8")
        p = self._run("--check", DASH_PUSH_TIMEOUT_BIN=str(self.d / "no_timeout"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  設定 VPASS_ID: 未設定", p.stdout)
        self.assertIn("NG  時間の上限の timeout:", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_skips_vpass_when_turned_off(self):
        p = self._run("--check", DASH_PUSH_FETCH_VPASS="0", DASH_PUSH_TIMEOUT_BIN="/bin/sh")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertNotIn("VPASS_ID", p.stdout)
        self.assertNotIn("playwright", p.stdout)

    def test_check_reports_python_problems(self):
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python に supabase が入っている", p.stdout)
        p = self._run("--check", JARVIS_PYTHON_MAC=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)

    def test_check_warns_when_log_dir_is_not_default(self):
        p = self._run("--check")
        self.assertIn("7・8 の点検は既定の置き場", p.stdout)

    def test_bad_args_never_run_production(self):
        for args in (("--check", "--dry-run"), ("--dry-run", "x"), ("--bogus",)):
            p = self._run(*args)
            self.assertEqual(p.returncode, 2, args)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.logs.exists())

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertIn("失敗時の見方:", p.stdout)
        self.assertEqual(self._calls(), [])


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_steps_exist(self):
        for s in STEPS:
            self.assertTrue((REPO / "scripts" / s).is_file(), s)

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/dashboard_push_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
