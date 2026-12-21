"""launchd/freshness_watch_runner.sh のテスト（外へはつながない・本物の Slack や Supabase に触らない）。

偽の Python（受けたスクリプト名と引数・環境変数の有無を書き、スクリプトごとに決めた終了コードで終わる）と
偽の .env で動かす。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "freshness_watch_runner.sh"
INSTALLER = REPO / "scripts" / "install_freshness_watch_launchd.sh"
# Mac は /bin/zsh、CI（Ubuntu）は apt の zsh
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("FRESHNESS_WATCH", "JARVIS_PRIVATE", "JARVIS_PYTHON", "DUMMY_SECRET", "FAKE_EXIT")
ORDER = [
    "jarvis_freshness_watch.py --post",
    "jarvis_stall_watch_315b.py --post",
    "jarvis_ai_usage_snapshot.py --push",
    "jarvis_ai_usage_watch.py --post",
]


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FreshnessWatchRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.logdir = self.d / "ai_usage_logs"
        self.fake_py = self.d / "fake_python"
        # FAKE_EXIT_<スクリプト名の先頭語> で終了コードを変える（例: FAKE_EXIT_jarvis_stall_watch_315b=2）
        self.fake_py.write_text(
            "#!/bin/sh\n"
            'name=$(basename "$1" .py); shift\n'
            f'echo "call=$name.py $*" >> "{self.log}"\n'
            f'[ -n "$DUMMY_SECRET_KEY" ] && echo "key=set" >> "{self.log}"\n'
            f'echo "cwd=$(pwd)" >> "{self.log}"\n'
            'echo "stdout-of-$name"\n'
            'eval "code=\\${FAKE_EXIT_$name:-0}"\n'
            'exit "$code"\n',
            encoding="utf-8",
        )
        os.chmod(self.fake_py, 0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else {
            "JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
            "FRESHNESS_WATCH_PYTHON": str(self.fake_py),
            "FRESHNESS_WATCH_AI_USAGE_LOG_DIR": str(self.logdir),
        })
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER)], env=env, capture_output=True, text=True, timeout=30)

    def _lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def _calls(self) -> list[str]:
        return [ln[len("call="):] for ln in self._lines() if ln.startswith("call=")]

    def test_runs_four_scripts_in_order_like_before(self):
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), ORDER)
        lines = self._lines()
        self.assertEqual(lines.count("key=set"), 4)  # .env の中身が環境変数として渡る
        for cwd in (ln[len("cwd="):] for ln in lines if ln.startswith("cwd=")):
            self.assertEqual(Path(cwd).resolve(), REPO.resolve())  # リポ直下で動く（従来どおり）
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)

    def test_outputs_go_where_they_went_before(self):
        p = self._run()
        self.assertIn("stdout-of-jarvis_freshness_watch", p.stdout)
        self.assertIn("stdout-of-jarvis_stall_watch_315b", p.stdout)
        self.assertNotIn("stdout-of-jarvis_ai_usage_snapshot", p.stdout)  # 写しの出力は捨てる
        self.assertNotIn("stdout-of-jarvis_ai_usage_watch", p.stdout)  # 見張りはログへ
        self.assertIn("stdout-of-jarvis_ai_usage_watch", (self.logdir / "watch.log").read_text(encoding="utf-8"))

    def test_first_failure_wins_and_rest_still_run(self):
        p = self._run(FAKE_EXIT_jarvis_freshness_watch="1", FAKE_EXIT_jarvis_stall_watch_315b="2")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self._calls(), ORDER)

    def test_stall_watch_code_used_when_freshness_ok(self):
        p = self._run(FAKE_EXIT_jarvis_stall_watch_315b="2")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), ORDER)

    def test_ai_usage_failures_do_not_change_result(self):
        p = self._run(FAKE_EXIT_jarvis_ai_usage_snapshot="5", FAKE_EXIT_jarvis_ai_usage_watch="6")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("# ai_usage_snapshot exit=5 (continue)", p.stderr)
        self.assertIn("# ai_usage_watch exit=6 (continue", p.stderr)
        self.assertEqual(self._calls(), ORDER)

    def test_python_from_env_file(self):
        self.env_file.write_text(f"FRESHNESS_WATCH_PYTHON={self.fake_py}\n", encoding="utf-8")
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
                            "FRESHNESS_WATCH_AI_USAGE_LOG_DIR": str(self.logdir)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), ORDER)

    def test_legacy_jarvis_python_still_works(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file), "JARVIS_PYTHON": str(self.fake_py),
                            "FRESHNESS_WATCH_AI_USAGE_LOG_DIR": str(self.logdir)})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), ORDER)

    def test_missing_env_file_still_runs(self):
        p = self._run(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("key=set", self._lines())

    def test_missing_python_stops_clearly(self):
        p = self._run(FRESHNESS_WATCH_PYTHON=str(self.d / "no_python"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("Python が見つからない", p.stderr)
        self.assertFalse(self.log.exists())

    def test_dry_run_does_not_start_python_and_defaults_are_under_home(self):
        p = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.d / "nope.env"), "HOME": str(self.d)},
                      FRESHNESS_WATCH_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.log.exists())
        self.assertIn(f"cmd: {self.d}/selenium_env/venv/bin/python ", p.stdout)
        for c in ORDER:
            self.assertIn(c, p.stdout)
        self.assertIn(f">> {self.d}/Library/Logs/jarvis_ai_usage/watch.log", p.stdout)
        self.assertIn("無し", p.stdout)
        self.assertFalse((self.d / "Library").exists())  # dry-run はログ置き場も作らない

    def test_dry_run_does_not_print_secret(self):
        p = self._run(FRESHNESS_WATCH_RUNNER_DRY_RUN="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("読込済み", p.stdout)
        self.assertNotIn("dummy-secret-value", p.stdout + p.stderr)
        self.assertNotIn("leaked-by-source", p.stdout + p.stderr)


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_no_mail_address_in_runner(self):
        self.assertNotRegex(RUNNER.read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.[\w.]+")

    def test_no_browser_automation_in_runner(self):
        src = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("cursor_usage_fetch.py --", src)  # Chrome 取得は呼ばない
        self.assertNotRegex(src, r"(?m)^[^#]*webdriver")

    def test_installer_still_calls_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/freshness_watch_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)


if __name__ == "__main__":
    unittest.main()
