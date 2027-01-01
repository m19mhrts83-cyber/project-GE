"""launchd/etc_rebate_monthly_runner.sh のテスト（ログイン・通信・送信・本番の記録の書き込みなし）。

偽の Python（受けた引数と、本体へ渡った設定の場所を書くだけ）・偽の .env・一時の HOME で動かす。
smile-etc にもダッシュボードにも Slack にもつながない。画面なしで動くかは
scripts/tests/test_jarvis_etc_rebate_fetch.py の HeadlessLocalTests（手元の偽サイト）が見る。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "etc_rebate_monthly_runner.sh"
INSTALLER = REPO / "launchd" / "install_etc_rebate_monthly_launchd.sh"
MORNING = REPO / "scripts" / "jarvis_morning_mac_refresh.py"
SAMPLE = REPO / "config" / "etc_rebate_monthly_runner.example.env"
ZSH = shutil.which("zsh") or "/bin/zsh"
MID = "dummy-id-0000"
SECRET = "dummy-secret-value"
ENV_LINES = f"ETC_MILEAGE_ID={MID}\nETC_MILEAGE_WEB_PASSWORD={SECRET}\n"
PROD = "jarvis_etc_rebate_fetch.py --apply --push"


def fake_python(path: Path, called: Path) -> None:
    """-c は --check の確かめ（FAKE_IMPORT_RC・FAKE_CHROMIUM）。-u の次が本体（FAKE_RC・FAKE_CFG_RC）。"""
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then\n'
        '  case "$2" in *executable_path*) [ -n "$FAKE_CHROMIUM" ] && echo "$FAKE_CHROMIUM";; esac\n'
        '  exit "${FAKE_IMPORT_RC:-0}"\n'
        "fi\n"
        '[ "$1" = "-u" ] && shift\n'
        's="${1##*/}"; shift\n'
        f'echo "$s${{*:+ $*}} env=$JARVIS_ENV_FILE" >> "{called}"\n'
        'if [ "$1" = "--check-config" ]; then\n'
        '  echo \'{"ETC_MILEAGE_ID": "設定あり"}\'\n'
        '  exit "${FAKE_CFG_RC:-0}"\n'
        "fi\n"
        # .env を読んだ値が子に渡っていること（値そのものはログに出さない）
        f'[ "$ETC_MILEAGE_WEB_PASSWORD" = "{SECRET}" ] || echo "no-secret-in-env"\n'
        'echo "本体の出力"\n'
        'exit "${FAKE_RC:-0}"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class EtcRebateMonthlyRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.chromium = self.d / "chromium"
        self.chromium.write_text("", encoding="utf-8")
        self.fake_py = self.d / "fake_python"
        fake_python(self.fake_py, self.called)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("JARVIS_", "FAKE_", "ETC_"))
        }
        env.update(
            HOME=str(self.d),
            PATH=f"{self.d / 'bin'}:/usr/bin:/bin",
            JARVIS_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
            JARVIS_ETC_REBATE_LOG_DIR=str(self.logs),
            FAKE_CHROMIUM=str(self.chromium),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.logs.glob("fetch_*.log")))

    # ---- 本番と同じ呼び方（引数なし） ----
    def test_no_args_runs_apply_push_once_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), [f"{PROD} env={self.env_file}"])
        log = self._log()
        self.assertIn("# start ", log)
        self.assertIn("本体の出力", log)
        self.assertIn("# end exit=0", log)
        self.assertNotIn("# env:", log)
        self.assertNotIn("no-secret-in-env", log)
        self.assertNotIn(SECRET, log)
        self.assertNotIn(MID, log)

    def test_exit_code_of_fetch_is_returned_and_logged(self):
        for code in ("1", "2"):
            with self.subTest(code):
                p = self._run(FAKE_RC=code)
                self.assertEqual(p.returncode, int(code))
                self.assertIn(f"# end exit={code}", self._log())

    def test_dry_run_passes_dry_run_only(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"jarvis_etc_rebate_fetch.py --dry-run env={self.env_file}"])
        self.assertIn("ログ: ", p.stdout)
        self.assertIn("# dry-run:", self._log())

    def test_private_env_file_name_is_also_accepted(self):
        other = self.d / "other.env"
        other.write_text(ENV_LINES, encoding="utf-8")
        self.assertEqual(self._run(JARVIS_ENV_FILE="", JARVIS_PRIVATE_ENV_FILE=str(other)).returncode, 0)
        self.assertEqual(self._calls(), [f"{PROD} env={other}"])

    def test_default_env_file_is_under_repo(self):
        self._run(JARVIS_ENV_FILE="")
        self.assertEqual(self._calls(), [f"{PROD} env={REPO / '.env.jarvis_private'}"])

    def test_missing_env_file_still_runs_and_says_so(self):
        # 本体は環境変数の ID・パスワードでも動くので、ランナーでは止めない（無ければ本体が 2 で終わる）
        nope = self.d / "nope.env"
        p = self._run(JARVIS_ENV_FILE=str(nope))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [f"{PROD} env={nope}"])
        self.assertIn(f"# env: {nope} は無し", self._log())

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(len(self._calls()), 1)
        log = self._log()
        self.assertIn("読めない行がある", log)
        self.assertNotIn("leaked-fragment", log + p.stdout + p.stderr)

    def test_python_order_and_defaults_under_home(self):
        # JARVIS_PYTHON が先、次に JARVIS_PYTHON_MAC
        self.assertEqual(self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py)).returncode, 0)
        # どちらも無ければ $HOME/selenium_env、ログは $HOME/Library/Logs/jarvis_etc_rebate
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="", JARVIS_ETC_REBATE_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._calls()), 2)
        self.assertTrue(list((self.d / "Library" / "Logs" / "jarvis_etc_rebate").glob("fetch_*.log")))

    def test_python_falls_back_to_python3_on_path_and_says_so(self):
        (self.d / "bin").mkdir()
        shutil.copy2(self.fake_py, self.d / "bin" / "python3")
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._calls()), 1)
        self.assertIn("python3 を使う", self._log())

    def test_no_python_at_all_is_127(self):
        # python3 だけ無い PATH（ランナーが使う date・mkdir などは置く）
        tools = self.d / "tools"
        tools.mkdir()
        for name in ("dirname", "date", "mkdir"):
            (tools / name).symlink_to(shutil.which(name))
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"), PATH=str(tools))
        self.assertEqual(p.returncode, 127)
        self.assertEqual(self._calls(), [])
        self.assertIn("# end exit=127", self._log())

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON="").returncode, 0)
        self.assertEqual(len(self._calls()), 1)

    # ---- --check ----
    def test_check_logs_in_nowhere_writes_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        # 本体は --check-config だけ（ログインしない）
        self.assertEqual(self._calls(), [f"jarvis_etc_rebate_fetch.py --check-config env={self.env_file}"])
        self.assertFalse(self.logs.exists())
        for name in ("ETC_MILEAGE_ID", "ETC_MILEAGE_WEB_PASSWORD"):
            self.assertIn(f"OK  設定 {name}: あり", p.stdout)
        self.assertIn("OK  Python に playwright が入っている", p.stdout)
        self.assertIn("OK  Playwright の Chromium: あり", p.stdout)
        self.assertIn("OK  本体の --check-config（終了コード 0", p.stdout)
        self.assertIn("無い・初回に作る", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertNotIn(MID, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"ETC_MILEAGE_ID={MID}\n", encoding="utf-8")
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("OK  設定 ETC_MILEAGE_ID: あり", p.stdout)
        self.assertIn("NG  設定 ETC_MILEAGE_WEB_PASSWORD: 未設定", p.stdout)
        self.assertNotIn(MID, p.stdout + p.stderr)

    def test_check_reports_missing_env_file(self):
        p = self._run("--check", JARVIS_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  秘密の .env:", p.stdout)

    def test_check_reports_python_problems(self):
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python に playwright が入っている", p.stdout)
        p = self._run("--check", FAKE_CHROMIUM=str(self.d / "no-chromium"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Playwright の Chromium: 無い", p.stdout)
        p = self._run("--check", JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)

    def test_check_reports_bad_config_from_fetch(self):
        p = self._run("--check", FAKE_CFG_RC="2")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  本体の --check-config（終了コード 2", p.stdout)

    def test_mixed_or_unknown_args_never_run_production(self):
        for args in (("--check", "--dry-run"), ("--dry-run", "x"), ("--apply",), ("--bogus",)):
            with self.subTest(args):
                self.assertEqual(self._run(*args).returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertIn("失敗時の見え方:", p.stdout)
        self.assertNotIn("set -euo", p.stdout)
        self.assertEqual(self._calls(), [])


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        for path in (RUNNER, SAMPLE):
            self.assertNotIn("/Users/", path.read_text(encoding="utf-8"), path.name)

    def test_sample_has_no_value(self):
        for line in SAMPLE.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                self.fail(f"見本に有効な行がある: {line}")

    def test_called_script_exists(self):
        self.assertTrue((REPO / "scripts" / "jarvis_etc_rebate_fetch.py").is_file())

    def test_callers_still_call_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/etc_rebate_monthly_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)
        self.assertIn('["/bin/zsh", str(ETC_REBATE_RUNNER)]', MORNING.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
