"""launchd/flat_ai_worker_runner.sh のテスト（外へはつながない・送信も更新もしない）。

偽の Python（受けた引数・作業場所・環境を書くだけ）・偽の .env・一時の HOME で動かす。
Supabase も AI CLI も呼ばない。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "flat_ai_worker_runner.sh"
INSTALLER = REPO / "launchd" / "install_flat_ai_worker_launchd.sh"
WORKER = REPO / "scripts" / "jarvis_flat_ai_worker.py"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value"
METERED = "dummy-metered-key"
ENV_LINES = (
    "JARVIS_SUPABASE_URL=https://example.invalid\n"
    f"JARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
    f"ANTHROPIC_API_KEY={METERED}\n"
    f"OPENAI_API_KEY={METERED}\n"
)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FlatAiWorkerRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.seen = self.d / "seen.log"
        self.fake_py = self.d / "fake_python"
        # -c（--check の import 確かめ）は FAKE_IMPORT_RC で返す。-u の次がスクリプト
        self.fake_py.write_text(
            "#!/bin/sh\n"
            '[ "$1" = "-c" ] && exit "${FAKE_IMPORT_RC:-0}"\n'
            '[ "$1" = "-u" ] && shift\n'
            f'echo "$*" >> "{self.called}"\n'
            "{\n"
            '  echo "cwd=$(pwd)"\n'
            '  echo "key=${JARVIS_SUPABASE_SERVICE_ROLE_KEY:-}"\n'
            '  echo "anthropic=${ANTHROPIC_API_KEY:-none}"\n'
            '  echo "openai=${OPENAI_API_KEY:-none}"\n'
            '  echo "gemini=${GEMINI_API_KEY:-none}"\n'
            '  echo "path=$PATH"\n'
            f'}} > "{self.seen}"\n'
            'exit "${FAKE_RC:-0}"\n',
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)
        # AI CLI の偽物（--check は有無だけを見る。呼ばれたら印を残す）
        self.bin = self.d / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.cli_called = self.d / "cli_called"
        for name in ("codex", "agent", "claude"):
            p = self.bin / name
            p.write_text(f'#!/bin/sh\ntouch "{self.cli_called}"\n', encoding="utf-8")
            p.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "FAKE_"))}
        for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
            env.pop(k, None)
        env.update(
            HOME=str(self.d),
            PATH="/usr/bin:/bin",
            JARVIS_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _seen(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in self.seen.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            out[k] = v
        return out

    # ---- 本番（引数なし）は従来どおり
    def test_no_args_execs_worker_without_args(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), [str(WORKER)])
        seen = self._seen()
        self.assertEqual(Path(seen["cwd"]).resolve(), REPO.resolve())
        self.assertEqual(seen["key"], SECRET)  # 秘密は環境変数で子へ渡る
        path = seen["path"].split(":")
        self.assertEqual(path[:3], [str(self.bin), "/opt/homebrew/bin", "/usr/local/bin"])

    def test_metered_keys_are_not_passed(self):
        p = self._run(GEMINI_API_KEY=METERED)
        self.assertEqual(p.returncode, 0, p.stderr)
        seen = self._seen()
        self.assertEqual((seen["anthropic"], seen["openai"], seen["gemini"]), ("none", "none", "none"))

    def test_exit_code_is_the_workers(self):
        self.assertEqual(self._run(FAKE_RC="1").returncode, 1)

    def test_defaults_are_under_home_and_repo(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="", JARVIS_ENV_FILE="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [str(WORKER)])
        # 既定の .env は <リポ>/.env.jarvis_private（CI では無いので本体に鍵は渡らない。それでも止めない＝従来どおり）
        default_env = REPO / ".env.jarvis_private"
        if not default_env.exists():
            self.assertEqual(self._seen()["key"], "")

    def test_python_mac_and_private_env_file_still_work(self):
        p = self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py),
                      JARVIS_ENV_FILE="", JARVIS_PRIVATE_ENV_FILE=str(self.env_file))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._seen()["key"], SECRET)

    def test_python_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'JARVIS_PYTHON="{self.fake_py}"\n', encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON="").returncode, 0)
        self.assertEqual(self._calls(), [str(WORKER)])

    def test_missing_env_file_does_not_stop(self):
        p = self._run(JARVIS_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [str(WORKER)])
        self.assertEqual(self._seen()["key"], "")

    def test_missing_python_is_127(self):
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 127)
        self.assertIn("Python が見つからない", p.stderr)
        self.assertEqual(self._calls(), [])

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [str(WORKER)])
        self.assertIn("読めない行がある", p.stderr)
        self.assertNotIn("leaked-fragment", p.stdout + p.stderr)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    # ---- 確かめる道
    def test_dry_run_passes_once_dry_run(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{WORKER} --once --dry-run"])

    def test_check_runs_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.cli_called.exists())
        self.assertIn("OK  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: あり", p.stdout)
        self.assertIn(f"AI CLI claude: {self.bin / 'claude'}", p.stdout)
        self.assertIn("OK  本体: scripts/jarvis_flat_ai_worker.py", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertNotIn(METERED, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text(f"JARVIS_SUPABASE_URL={SECRET}\n", encoding="utf-8")
        shutil.rmtree(self.bin)
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  Python に supabase が入っている", p.stdout)
        # PATH の前に足す固定の置き場（/opt/homebrew/bin 等）と ChatGPT.app の codex は手元の Mac にあると見つかる
        host = [Path(d, n) for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin")
                for n in ("codex", "agent", "cursor-agent", "claude")]
        host.append(Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"))
        if not any(os.access(h, os.X_OK) for h in host):
            self.assertIn("NG  AI CLI が1つ以上ある", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_with_other_args_and_unknown_args_are_2(self):
        self.assertEqual(self._run("--check", "--dry-run").returncode, 2)
        p = self._run("--nope")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_shows_usage(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertIn("--check", p.stdout)
        self.assertEqual(self._calls(), [])

    def test_installer_still_calls_runner_without_args(self):
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("<string>${RUNNER}</string>\n  </array>", text)
        self.assertIn('RUNNER="${REPO_DIR}/launchd/flat_ai_worker_runner.sh"', text)


if __name__ == "__main__":
    unittest.main()
