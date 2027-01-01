"""launchd/demand_persona_513_runner.sh のテスト（外へはつながない・送信も本番の書き込みもしない）。

偽の Python（受けた引数を書くだけ）・偽の .env・一時の HOME で動かす。Supabase も Slack も呼ばない。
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
RUNNER = REPO / "launchd" / "demand_persona_513_runner.sh"
INSTALLER = REPO / "scripts" / "install_demand_persona_513_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"
HOOK = "https://example.invalid/hook"
ENV_LINES = (
    "JARVIS_SUPABASE_URL=https://example.invalid\n"
    f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
    f"SLACK_WEBHOOK_AI_TEAM_REPORT={HOOK}\n"
    f"SLACK_WEBHOOK_AI_TEAM_OPS={HOOK}\n"
)
SCHEDULE = "jarvis_demand_persona_trial_513.py run --trigger schedule"


def fake_python(path: Path, called: Path) -> None:
    """-c は --check の確かめ（FAKE_IMPORT_RC・FAKE_PICK_DIR）。-u の次が本体。"""
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then\n'
        '  case "$2" in *default_pick_dir*) [ -n "$FAKE_PICK_DIR" ] && echo "$FAKE_PICK_DIR";; esac\n'
        '  exit "${FAKE_IMPORT_RC:-0}"\n'
        "fi\n"
        '[ "$1" = "-u" ] && shift\n'
        's="${1##*/}"; shift\n'
        f'echo "$s${{*:+ $*}}" >> "{called}"\n'
        f'[ "$JARVIS_SUPABASE_SERVICE_ROLE_KEY" = "{SECRET}" ] || exit 99\n'
        'echo "本体の出力"\n'
        'exit "${FAKE_RC:-0}"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class DemandPersona513RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.state = self.d / "state"
        self.pick = self.d / "pick"
        self.pick.mkdir()
        (self.pick / "2026-12-20_見本_S3.md").write_text("---\ntype: s3_supply\n---\n", encoding="utf-8")
        self.fake_py = self.d / "fake_python"
        fake_python(self.fake_py, self.called)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("JARVIS_", "FAKE_", "DEMAND", "SLACK_", "KURASHIFT_"))
        }
        env.update(
            HOME=str(self.d),
            PATH="/usr/bin:/bin",
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
            JARVIS_DEMAND_PERSONA_513_LOG_DIR=str(self.logs),
            DEMAND513_STATE_DIR=str(self.state),
            FAKE_PICK_DIR=str(self.pick),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.logs.glob("run_*.log")))

    # ---- 本番と同じ呼び方（引数なし） ----
    def test_no_args_runs_schedule_once_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), [SCHEDULE])
        log = self._log()
        self.assertIn("本体の出力", log)
        self.assertNotIn("# env:", log)
        self.assertNotIn(SECRET, log)

    def test_exit_code_of_trial_is_returned(self):
        p = self._run(FAKE_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self._calls(), [SCHEDULE])

    def test_dry_run_by_env_and_by_arg(self):
        self.assertEqual(self._run(DEMAND_PERSONA_513_DRY_RUN="1").returncode, 0)
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [SCHEDULE + " --dry-run"] * 2)
        self.assertIn("ログ: ", p.stdout)
        self.assertIn("# dry-run: Slack へ送らない", self._log())

    def test_disabled_runs_nothing(self):
        p = self._run(JARVIS_DEMAND_PERSONA_513_DISABLE="1")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [])
        self.assertIn("disabled", self._log())

    def test_disable_can_be_written_in_env_file(self):
        self.env_file.write_text(ENV_LINES + "JARVIS_DEMAND_PERSONA_513_DISABLE=1\n", encoding="utf-8")
        self.assertEqual(self._run().returncode, 0)
        self.assertEqual(self._calls(), [])

    def test_missing_env_file_stops_before_trial(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("秘密の .env が無い", p.stderr)
        self.assertIn("秘密の .env が無い", self._log())
        self.assertEqual(self._calls(), [])

    def test_missing_keys_are_named_but_trial_still_runs(self):
        # 本体が failed にして #ops へ出す役目なので、ランナーでは止めない（名前だけ残す）
        self.env_file.write_text(
            f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\nSLACK_WEBHOOK_AI_TEAM_REPORT={HOOK}\n", encoding="utf-8"
        )
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [SCHEDULE])
        log = self._log()
        self.assertIn("# env: 未設定 JARVIS_SUPABASE_URL SLACK_WEBHOOK_AI_TEAM_OPS", log)
        self.assertNotIn(SECRET, log)
        self.assertNotIn(HOOK, log)

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [SCHEDULE])
        log = self._log()
        self.assertIn("読めない行がある", log)
        self.assertNotIn("leaked-fragment", log + p.stdout + p.stderr)

    def test_python_order_and_defaults_under_home(self):
        # JARVIS_PYTHON が先、次に JARVIS_PYTHON_MAC
        self.assertEqual(self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py)).returncode, 0)
        # どちらも無ければ $HOME/selenium_env、ログは $HOME/Library/Logs の下
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="", JARVIS_DEMAND_PERSONA_513_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [SCHEDULE] * 2)
        self.assertTrue(list((self.d / "Library" / "Logs" / "jarvis_demand_persona_513").glob("run_*.log")))

    def test_python_falls_back_to_python3_on_path_and_says_so(self):
        # PATH の先頭は $HOME/bin。本物の python3 に届かないよう偽物を置く
        (self.d / "bin").mkdir()
        shutil.copy2(self.fake_py, self.d / "bin" / "python3")
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [SCHEDULE])
        self.assertIn("# python: ", self._log())
        self.assertIn("python3 を使う", self._log())

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON="").returncode, 0)
        self.assertEqual(self._calls(), [SCHEDULE])

    def test_old_logs_are_removed_after_keep_days(self):
        self.logs.mkdir()
        old = self.logs / "run_20000101.log"
        old.write_text("old\n", encoding="utf-8")
        t = time.time() - 5 * 86400
        os.utime(old, (t, t))
        self.assertEqual(self._run(DEMAND_PERSONA_513_LOG_KEEP_DAYS="14").returncode, 0)
        self.assertTrue(old.exists())
        self.assertEqual(self._run(DEMAND_PERSONA_513_LOG_KEEP_DAYS="2").returncode, 0)
        self.assertFalse(old.exists())

    def test_bad_keep_days_stops(self):
        p = self._run(DEMAND_PERSONA_513_LOG_KEEP_DAYS="abc")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), [])

    # ---- --check ----
    def test_check_runs_nothing_writes_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.logs.exists())
        self.assertFalse(self.state.exists())
        for name in ("JARVIS_SUPABASE_URL", "SLACK_WEBHOOK_AI_TEAM_OPS"):
            self.assertIn(f"OK  設定 {name}: あり", p.stdout)
        self.assertIn("*_S3.md 1件", p.stdout)
        self.assertIn("OK  工程: scripts/jarvis_demand_persona_trial_513.py", p.stdout)
        self.assertIn("前回の値なし", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertNotIn(HOOK, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"JARVIS_SUPABASE_URL={SECRET}\n", encoding="utf-8")
        p = self._run("--check", FAKE_PICK_DIR=str(self.d / "no-pick"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("NG  設定 SLACK_WEBHOOK_AI_TEAM_REPORT: 未設定", p.stdout)
        self.assertIn("NG  需給ノートの置き場:", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_empty_pick_dir_and_missing_env_file(self):
        for f in self.pick.iterdir():
            f.unlink()
        p = self._run("--check", JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  秘密の .env:", p.stdout)
        self.assertIn("*_S3.md 0件", p.stdout)

    def test_check_reports_python_problems(self):
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python に supabase と yaml が入っている", p.stdout)
        p = self._run("--check", JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)

    def test_check_shows_disabled(self):
        p = self._run("--check", JARVIS_DEMAND_PERSONA_513_DISABLE="1")
        self.assertIn("JARVIS_DEMAND_PERSONA_513_DISABLE=1", p.stdout)

    def test_mixed_or_unknown_args_never_run_production(self):
        for args in (("--check", "--dry-run"), ("--dry-run", "x"), ("--bogus",)):
            with self.subTest(args):
                self.assertEqual(self._run(*args).returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertEqual(self._calls(), [])


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_called_scripts_exist(self):
        for name in ("jarvis_demand_persona_trial_513.py", "jarvis_kurashift_obsidian_pick_sync.py",
                     "jarvis_slack_webhook_post.py"):
            self.assertTrue((REPO / "scripts" / name).is_file(), name)

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/demand_persona_513_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
