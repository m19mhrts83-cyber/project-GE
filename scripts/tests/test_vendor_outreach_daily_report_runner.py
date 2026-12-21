"""launchd/vendor_outreach_daily_report_runner.sh のテスト（本物の Supabase・Slack・Chrome・launchctl には触れない・外部送信なし）。

偽の Python（受けた引数・環境変数の有無・作業場所を書き、FAKE_EXIT の終了コードで終わる）と
偽の .env・一時のログ置き場で動かす。ネット待ちは VENDOR_DAILY_REPORT_NET_WAIT_TRIES=0 で飛ばす。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "vendor_outreach_daily_report_runner.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("VENDOR_DAILY_REPORT", "JARVIS_VENDOR", "JARVIS_PRIVATE", "JARVIS_PYTHON", "JARVIS_SUPABASE",
        "DUMMY_SECRET", "FAKE_EXIT")


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        f'echo "args=$*" >> "{log}"\n'
        f'[ -n "$DUMMY_SECRET_KEY" ] && echo "key=set" >> "{log}"\n'
        f'echo "backend=$JARVIS_VENDOR_LEDGER_BACKEND" >> "{log}"\n'
        f'echo "cwd=$(pwd)" >> "{log}"\n'
        'echo "fake-python-output"\n'
        'exit "${FAKE_EXIT:-0}"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class VendorDailyReportRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        self.log_dir = self.d / "logs"
        _fake_python(self.fake_py, self.log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else {
            "VENDOR_DAILY_REPORT_ENV_FILE": str(self.env_file),
            "VENDOR_DAILY_REPORT_PYTHON": str(self.fake_py),
            "VENDOR_DAILY_REPORT_LOG_DIR": str(self.log_dir),
        })
        env.setdefault("VENDOR_DAILY_REPORT_NET_WAIT_TRIES", "0")
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=30)

    def _lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def _get(self, key: str) -> list[str]:
        return [ln[len(key) + 1:] for ln in self._lines() if ln.startswith(key + "=")]

    def _run_log(self, log_dir: Path | None = None) -> str:
        logs = sorted((log_dir or self.log_dir).glob("run_*.log"))
        self.assertEqual(len(logs), 1, logs)
        return logs[0].read_text(encoding="utf-8")

    def test_default_command_same_as_before(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self._get("args")
        self.assertEqual(len(args), 1)
        self.assertTrue(args[0].endswith("scripts/jarvis_vendor_outreach_daily_report.py"), args[0])
        self.assertIn("key=set", self._lines())
        self.assertEqual(self._get("backend"), ["supabase"])
        self.assertEqual(Path(self._get("cwd")[0]).resolve(), REPO.resolve())
        self.assertEqual(p.stdout, "")
        body = self._run_log()
        self.assertIn("========", body)
        self.assertIn("fake-python-output", body)
        for out in (p.stdout + p.stderr, body):
            self.assertNotIn("leaked-by-source", out)
            self.assertNotIn("dummy-secret-value", out)

    def test_post_flag_kept(self):
        p = self._run(JARVIS_VENDOR_DAILY_REPORT_POST="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._get("args")[0].endswith("jarvis_vendor_outreach_daily_report.py --post"))

    def test_args_are_passed_through(self):
        p = self._run("--no-pdf", "--date", "2026-12-21")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self._get("args")[0].endswith("daily_report.py --no-pdf --date 2026-12-21"))

    def test_backend_override(self):
        p = self._run(JARVIS_VENDOR_LEDGER_BACKEND="yaml")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._get("backend"), ["yaml"])

    def test_disable_by_env_stops_before_python(self):
        p = self._run(JARVIS_VENDOR_DAILY_REPORT_DISABLE="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn("disabled", self._run_log())

    def test_disable_in_env_file_stops_before_python(self):
        self.env_file.write_text("JARVIS_VENDOR_DAILY_REPORT_DISABLE=1\n", encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn("disabled", self._run_log())

    def test_python_from_env_file(self):
        self.env_file.write_text(f"VENDOR_DAILY_REPORT_PYTHON={self.fake_py}\n", encoding="utf-8")
        p = self._run(base={"VENDOR_DAILY_REPORT_ENV_FILE": str(self.env_file),
                            "VENDOR_DAILY_REPORT_LOG_DIR": str(self.log_dir)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_legacy_jarvis_python_still_works(self):
        p = self._run(base={
            "VENDOR_DAILY_REPORT_ENV_FILE": str(self.env_file),
            "VENDOR_DAILY_REPORT_LOG_DIR": str(self.log_dir),
            "JARVIS_PYTHON": str(self.fake_py),
        })
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_shared_env_file_name_works(self):
        p = self._run(base={
            "JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
            "VENDOR_DAILY_REPORT_PYTHON": str(self.fake_py),
            "VENDOR_DAILY_REPORT_LOG_DIR": str(self.log_dir),
        })
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("key=set", self._lines())

    def test_defaults_are_under_home(self):
        _fake_python(self.d / "selenium_env" / "venv" / "bin" / "python", self.log)
        p = self._run(base={"VENDOR_DAILY_REPORT_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._get("args")), 1)
        self.assertIn("fake-python-output",
                      self._run_log(self.d / "Library" / "Logs" / "jarvis_vendor_outreach_daily"))

    def test_python_exit_code_is_kept_and_logs_pruned(self):
        old = self.log_dir / "run_20000101.log"
        self.log_dir.mkdir(parents=True)
        old.write_text("old\n", encoding="utf-8")
        t = time.time() - 30 * 86400
        os.utime(old, (t, t))
        p = self._run(FAKE_EXIT="2")
        self.assertEqual(p.returncode, 2)
        self.assertFalse(old.exists())
        self.assertIn("fake-python-output", self._run_log())

    def test_keep_days_configurable(self):
        old = self.log_dir / "run_20000101.log"
        self.log_dir.mkdir(parents=True)
        old.write_text("old\n", encoding="utf-8")
        t = time.time() - 30 * 86400
        os.utime(old, (t, t))
        p = self._run(VENDOR_DAILY_REPORT_LOG_KEEP_DAYS="60")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(old.exists())

    def test_network_wait_gives_up_and_still_runs(self):
        # 繋がらない宛先（予約済みの .invalid）に1回だけ試し、待たずにそのまま実行する
        p = self._run(VENDOR_DAILY_REPORT_NET_WAIT_TRIES="1", JARVIS_NET_WAIT_STEP_SEC="0",
                      JARVIS_SUPABASE_URL="http://unreachable.invalid")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("network not ready", self._run_log())
        self.assertEqual(len(self._get("args")), 1)

    def test_missing_env_file_still_runs(self):
        p = self._run(VENDOR_DAILY_REPORT_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self._lines())

    def test_missing_python_falls_back_to_python3(self):
        p = self._run(VENDOR_DAILY_REPORT_PYTHON=str(self.d / "no_python"), VENDOR_DAILY_REPORT_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertRegex(p.stdout, r"cmd: \S*python3 \S*jarvis_vendor_outreach_daily_report\.py\n")

    def test_dry_run_does_not_start_python_or_write_log(self):
        p = self._run(VENDOR_DAILY_REPORT_RUNNER_DRY_RUN="1", VENDOR_DAILY_REPORT_NET_WAIT_TRIES="18")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.log_dir.exists())
        self.assertIn(f"cmd: {self.fake_py} ", p.stdout)
        self.assertIn("読込済み", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)

    def test_dry_run_reports_missing_env(self):
        p = self._run(VENDOR_DAILY_REPORT_ENV_FILE=str(self.d / "nope.env"), VENDOR_DAILY_REPORT_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("無し", p.stdout)


class RunnerFileTests(unittest.TestCase):
    def test_zsh_syntax(self):
        if not Path(ZSH).exists():
            self.skipTest("zsh が無い")
        p = subprocess.run([ZSH, "-n", str(RUNNER)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_no_mail_address_in_runner_or_example(self):
        for f in (RUNNER, REPO / "config" / "vendor_outreach_daily_report_runner.example.env"):
            self.assertNotRegex(f.read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.[\w.]+", f)

    def test_example_has_no_values_for_secrets(self):
        body = (REPO / "config" / "vendor_outreach_daily_report_runner.example.env").read_text(encoding="utf-8")
        for ln in body.splitlines():
            if any(k in ln for k in ("SERVICE_ROLE_KEY=", "SUPABASE_URL=", "SLACK_BOT_TOKEN=")):
                self.assertTrue(ln.rstrip().endswith("="), ln)

    def test_no_gui_automation_in_runner(self):
        body = RUNNER.read_text(encoding="utf-8").lower().split("set -euo pipefail", 1)[1]
        self.assertNotIn("osascript", body)
        self.assertNotIn("selenium", body.replace("selenium_env", ""))

    def test_report_script_has_no_selenium_and_pdf_is_headless(self):
        src = (REPO / "scripts" / "jarvis_vendor_outreach_daily_report.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"^\s*(import|from)\s+selenium", "Selenium を使うなら画面なしの確認を足す")
        self.assertIn("--headless=new", src)


if __name__ == "__main__":
    unittest.main()
