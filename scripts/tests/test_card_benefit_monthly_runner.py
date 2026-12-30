"""launchd/card_benefit_monthly_runner.sh と、月次本体の --check のテスト。

メール（orca）・Zaim・Slack・画面反映には触れない。偽の Python（受けた引数を書くだけ）・偽の .env・一時フォルダで動かす。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "card_benefit_monthly_runner.sh"
INSTALLER = REPO / "launchd" / "install_card_benefit_monthly_launchd.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"

sys.path.insert(0, str(REPO / "scripts"))
import jarvis_614_display as display  # noqa: E402
import jarvis_card_benefit_monthly as m  # noqa: E402
import jarvis_card_benefit_watch as c  # noqa: E402


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(f"DUMMY_TOKEN={SECRET}\n", encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        self.fake_py.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >> "{self.called}"\n'
            f'[ "$DUMMY_TOKEN" = "{SECRET}" ] || exit 99\n'
            'exit "${FAKE_RC:-0}"\n',
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "CARD_BENEFIT_", "SLACK_"))}
        env.update(
            HOME=str(self.d),
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON_MAC=str(self.fake_py),
            JARVIS_CARD_BENEFIT_LOG_DIR=str(self.logs),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        if not self.called.exists():
            return []
        return [s.replace(f"{REPO}/scripts/", "") for s in self.called.read_text(encoding="utf-8").splitlines()]

    def _log(self, d: Path | None = None) -> str:
        files = list((d or self.logs).glob("run_*.log"))
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_no_args_calls_monthly_with_force(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), ["-u jarvis_card_benefit_monthly.py --force"])
        self.assertTrue(self._log().startswith("# start "))
        self.assertTrue(self._log().endswith("# end exit=0\n"))
        self.assertNotIn(SECRET, self._log())

    def test_failure_is_in_log_and_exit_stays_zero(self):
        p = self._run(FAKE_RC="3")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(self._log().endswith("# end exit=3\n"))

    def test_default_python_and_log_dir_are_under_home(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON_MAC="", JARVIS_CARD_BENEFIT_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._calls()), 1)
        self.assertIn("# end exit=0", self._log(self.d / "Library/Logs/jarvis_card_benefit"))

    def test_settings_can_come_from_env_file(self):
        with self.env_file.open("a", encoding="utf-8") as f:
            f.write(f'JARVIS_PYTHON_MAC="{self.fake_py}"\nJARVIS_CARD_BENEFIT_LOG_DIR="{self.logs}"\n')
        self.assertEqual(self._run(JARVIS_PYTHON_MAC="", JARVIS_CARD_BENEFIT_LOG_DIR="").returncode, 0)
        self.assertIn("# end exit=0", self._log())

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text(f"BROKEN=abc leaked-fragment\nDUMMY_TOKEN={SECRET}\n", encoding="utf-8")
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertIn("読めない行がある", self._log())
        self.assertIn("# end exit=0", self._log())
        for f in self.logs.iterdir():
            self.assertNotIn("leaked-fragment", f.read_text(encoding="utf-8"))

    def test_check_only_calls_check_and_writes_no_log(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), ["jarvis_card_benefit_monthly.py --check"])
        self.assertFalse(self.logs.exists())
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_fails_when_something_is_missing(self):
        self.assertEqual(self._run("--check", FAKE_RC="1").returncode, 1)
        p = self._run("--check", JARVIS_PYTHON_MAC=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG Python", p.stdout)
        p = self._run("--check", JARVIS_PRIVATE_ENV_FILE=str(self.d / "none.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG 秘密の .env", p.stdout)

    def test_unknown_argument_never_runs_production(self):
        self.assertEqual(self._run("--dry-run").returncode, 2)
        self.assertEqual(self._calls(), [])


class CheckTests(unittest.TestCase):
    """月次本体の --check。子プロセスを起動したら失敗にする。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.csv = self.d / "zaim-private-name.csv"
        self.csv.write_text("日付,方法,支払元,お店,品目,支出\n2026-11-25,payment,X,s,i,98765\n", encoding="utf-8")
        (self.d / "zaim_learn_csv_index.json").write_text(json.dumps({"csv": str(self.csv)}), encoding="utf-8")
        self.env = {
            "JARVIS_STATE_DIR": str(self.d),
            "JARVIS_614_LOG_DIR": str(self.d / "614_watch"),
            "JARVIS_614_EMERGENCY_DIR": str(self.d / "emergency"),
            "JARVIS_SUPABASE_URL": "https://example.invalid",
            "JARVIS_SUPABASE_SERVICE_ROLE_KEY": SECRET,
            "SLACK_WEBHOOK_AI_TEAM_OPS": SECRET,
        }

    def _check(self, **extra: str) -> tuple[int, str]:
        base = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "SLACK_"))}
        before = sorted(p.name for p in self.d.iterdir())
        out = io.StringIO()
        with mock.patch.dict(os.environ, {**base, **self.env, **extra}, clear=True), mock.patch.object(
            subprocess, "run", side_effect=AssertionError("呼ばない")
        ), mock.patch.object(subprocess, "Popen", side_effect=AssertionError("呼ばない")), mock.patch.object(
            c, "find_orca", return_value="/x/orca"
        ), mock.patch.object(display, "private_env", return_value={}), mock.patch.object(
            m.importlib.util, "find_spec", return_value=object()
        ), contextlib.redirect_stdout(out):
            rc = m.main(["--check"])
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), before, "--check が何か書いた")
        text = out.getvalue()
        for private in (SECRET, "98765", "zaim-private-name"):
            self.assertNotIn(private, text)
        return rc, text

    def test_ok_writes_nothing(self):
        rc, out = self._check()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("NG", out)

    def test_missing_settings_and_csv_are_reported(self):
        self.csv.unlink()
        rc, out = self._check(JARVIS_SUPABASE_URL="", SLACK_WEBHOOK_AI_TEAM_OPS="")
        self.assertEqual(rc, 1)
        self.assertIn("NG Zaim", out)
        self.assertIn("NG 設定 JARVIS_SUPABASE_URL", out)
        self.assertIn("NG 設定 SLACK_WEBHOOK_AI_TEAM_OPS", out)

    def test_broken_state_is_reported_and_kept(self):
        p = self.d / "card_benefit_watch.json"
        p.write_text("{broken", encoding="utf-8")
        rc, out = self._check()
        self.assertEqual(rc, 1)
        self.assertIn("NG state", out)
        self.assertEqual(p.read_text(encoding="utf-8"), "{broken")

    def test_disabled_is_shown(self):
        rc, out = self._check(JARVIS_CARD_BENEFIT_DISABLE="1")
        self.assertEqual(rc, 0)
        self.assertIn("停止中", out)


class FindOrcaTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)

    def _exe(self, name: str) -> Path:
        p = self.d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("#!/bin/sh\n", encoding="utf-8")
        p.chmod(0o755)
        return p

    def _find(self, app: Path, **env: str) -> str | None:
        with mock.patch.dict(os.environ, {"PATH": str(self.d / "empty"), "ORCA_CLI_COMMAND": "", **env}), \
                mock.patch.object(c, "ORCA_APP_CLI", app):
            return c.find_orca()

    def test_falls_back_to_app_when_not_on_path(self):
        app = self._exe("app/orca")
        self.assertEqual(self._find(app), str(app))

    def test_env_then_path_win(self):
        app, on_path, named = self._exe("app/orca"), self._exe("bin/orca"), self._exe("named/my-orca")
        self.assertEqual(self._find(app, PATH=str(on_path.parent)), str(on_path))
        self.assertEqual(self._find(app, PATH=str(on_path.parent), ORCA_CLI_COMMAND=str(named)), str(named))

    def test_none_when_nowhere(self):
        self.assertIsNone(self._find(self.d / "no-app"))


class PusherPythonTests(unittest.TestCase):
    def test_push_uses_configured_python(self):
        done = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": sys.executable}), mock.patch.object(
            display, "private_env", return_value={}
        ), mock.patch.object(display.subprocess, "run", return_value=done) as run:
            self.assertEqual(display.default_pusher(), 0)
        self.assertEqual(run.call_args[0][0][0], sys.executable)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/card_benefit_monthly_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
