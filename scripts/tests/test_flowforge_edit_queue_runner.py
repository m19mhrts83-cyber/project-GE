"""launchd/flowforge_edit_queue_runner.sh と、本体の秘密の読み方のテスト（外へはつながない・送信も更新もしない）。

ランナーは偽の Python（受けた引数・作業場所・環境を書くだけ）・偽の .env・一時の HOME で動かす。
Supabase も Chrome（osascript）も呼ばない。本体の load_env・redact は一時の .env で確かめる。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "flowforge_edit_queue_runner.sh"
INSTALLER = REPO / "launchd" / "install_flowforge_edit_queue_launchd.sh"
PASTE = REPO / "scripts" / "jarvis_flowforge_assistant_paste.py"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-secret-value-0123"
ENV_LINES = (
    "JARVIS_SUPABASE_URL=https://example.invalid\n"
    f'export JARVIS_SUPABASE_SERVICE_ROLE_KEY="{SECRET}"\n'
    "OTHER_KEY=not-for-this-runner\n"
)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FlowforgeEditQueueRunnerTests(unittest.TestCase):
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
            '  echo "other=${OTHER_KEY:-none}"\n'
            '  echo "env_file=${JARVIS_ENV_FILE:-}"\n'
            '  echo "path=$PATH"\n'
            f'}} > "{self.seen}"\n'
            'exit "${FAKE_RC:-0}"\n',
            encoding="utf-8",
        )
        self.fake_py.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "FAKE_", "FLOWFORGE_")) and k != "OTHER_KEY"}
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
    def test_no_args_execs_queue_watch(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), [f"{PASTE} --queue-watch"])
        seen = self._seen()
        self.assertEqual(Path(seen["cwd"]).resolve(), REPO.resolve())
        path = seen["path"].split(":")
        self.assertEqual(path[:3], [str(self.d / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"])

    def test_runner_does_not_read_secrets_itself(self):
        # 秘密は本体が .env から2項目だけ読む。ランナーは source しないので子の環境には入らない
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stderr)
        seen = self._seen()
        self.assertEqual((seen["key"], seen["other"]), ("", "none"))
        self.assertEqual(seen["env_file"], str(self.env_file))  # 場所の指定は本体へそのまま渡る

    def test_exit_code_is_the_scripts(self):
        self.assertEqual(self._run(FAKE_RC="1").returncode, 1)

    def test_default_python_is_selenium_env(self):
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{PASTE} --queue-watch"])

    def test_python_mac_still_works(self):
        p = self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{PASTE} --queue-watch"])

    def test_missing_python_is_127(self):
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 127)
        self.assertIn("Python が見つからない", p.stderr)
        self.assertEqual(self._calls(), [])

    # ---- 確かめる道
    def test_dry_run_is_queue_list(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{PASTE} --queue-list"])

    def test_check_runs_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(self._calls(), [])
        out = p.stdout + p.stderr
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり（秘密の .env", p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: あり（秘密の .env", p.stdout)
        self.assertIn(f"秘密の .env: {self.env_file}", p.stdout)
        self.assertIn(f"OK  Python: {self.fake_py}", p.stdout)
        self.assertIn("OK  本体: scripts/jarvis_flowforge_assistant_paste.py", p.stdout)
        self.assertIn("OK  社員とフローの対応: apps/jarvis-dashboard/data/agentTeam.json", p.stdout)
        self.assertIn("置き場のプロフィール: Default", p.stdout)
        self.assertNotIn(SECRET, out)
        self.assertNotIn("not-for-this-runner", out)
        # Chrome・osascript は macOS の物。どちらもあれば 0（CI の Linux では NG で 1）
        mac = shutil.which("osascript") and Path("/Applications/Google Chrome.app").is_dir()
        self.assertEqual(p.returncode, 0 if mac else 1, p.stdout)

    def test_check_sees_keys_from_environment(self):
        p = self._run("--check", JARVIS_ENV_FILE=str(self.d / "nope.env"),
                      JARVIS_SUPABASE_URL="https://example.invalid", JARVIS_SUPABASE_SERVICE_ROLE_KEY=SECRET)
        self.assertIn("OK  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: あり（環境変数", p.stdout)
        self.assertIn("秘密の .env: 見つからない", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text("JARVIS_SUPABASE_URL=https://example.invalid\nJARVIS_SUPABASE_SERVICE_ROLE_KEY=\n",
                                 encoding="utf-8")
        p = self._run("--check", FAKE_IMPORT_RC="1", FLOWFORGE_CHROME_PROFILE="Profile 9")
        self.assertEqual(p.returncode, 1)
        self.assertIn("OK  設定 JARVIS_SUPABASE_URL: あり", p.stdout)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("NG  Python に supabase が入っている", p.stdout)
        self.assertIn("置き場のプロフィール: Profile 9", p.stdout)
        self.assertEqual(self._calls(), [])

    def test_check_default_env_order_matches_script(self):
        # 指定なし: <リポ>/.env.jarvis_private が無ければ $HOME/git-repos/.env.jarvis_private
        home_env = self.d / "git-repos" / ".env.jarvis_private"
        home_env.parent.mkdir(parents=True)
        home_env.write_text(ENV_LINES, encoding="utf-8")
        p = self._run("--check", JARVIS_ENV_FILE="")
        expected = REPO / ".env.jarvis_private"
        shown = expected if expected.exists() else home_env
        self.assertIn(f"秘密の .env: {shown}", p.stdout)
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
        self.assertIn("画面なし（headless）にはできない", p.stdout)
        self.assertEqual(self._calls(), [])

    def test_installer_still_calls_runner_without_args(self):
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("<string>${RUNNER}</string>\n  </array>", text)
        self.assertIn('RUNNER="${REPO_DIR}/launchd/flowforge_edit_queue_runner.sh"', text)


def _load_paste():
    spec = importlib.util.spec_from_file_location("ff_paste_env", PASTE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LoadEnvTests(unittest.TestCase):
    """本体の load_env: Supabase の2項目だけを読み、値を出さない。場所は JARVIS_ENV_FILE で変えられる。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.ff = _load_paste()
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith("JARVIS_") and k != "OTHER_KEY"}
        clean["HOME"] = str(self.d)
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 既定の1つ目（<リポ>/.env.jarvis_private）も一時の場所へ
        self.ff.REPO = self.d / "repo"

    def _load(self) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.ff.load_env()
        return buf.getvalue()

    def test_explicit_env_file_reads_only_two_keys_silently(self):
        f = self.d / "x.env"
        f.write_text(ENV_LINES, encoding="utf-8")
        os.environ["JARVIS_ENV_FILE"] = str(f)
        self.assertEqual(self._load(), "")
        self.assertEqual(os.environ["JARVIS_SUPABASE_URL"], "https://example.invalid")
        self.assertEqual(os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], SECRET)
        self.assertNotIn("OTHER_KEY", os.environ)

    def test_private_env_file_name_also_works(self):
        f = self.d / "y.env"
        f.write_text(ENV_LINES, encoding="utf-8")
        os.environ["JARVIS_PRIVATE_ENV_FILE"] = str(f)
        self._load()
        self.assertEqual(os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], SECRET)

    def test_explicit_missing_file_does_not_fall_back(self):
        home_env = self.d / "git-repos" / ".env.jarvis_private"
        home_env.parent.mkdir(parents=True)
        home_env.write_text(ENV_LINES, encoding="utf-8")
        os.environ["JARVIS_ENV_FILE"] = str(self.d / "nope.env")
        self._load()
        self.assertNotIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", os.environ)

    def test_default_order_is_unchanged(self):
        self.assertEqual(self.ff.env_file_candidates(),
                         [self.d / "repo" / ".env.jarvis_private", self.d / "git-repos" / ".env.jarvis_private"])
        home_env = self.d / "git-repos" / ".env.jarvis_private"
        home_env.parent.mkdir(parents=True)
        home_env.write_text(ENV_LINES, encoding="utf-8")
        self._load()
        self.assertEqual(os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], SECRET)

    def test_environment_wins_over_file(self):
        f = self.d / "x.env"
        f.write_text(ENV_LINES, encoding="utf-8")
        os.environ.update(JARVIS_ENV_FILE=str(f), JARVIS_SUPABASE_URL="https://env.invalid",
                          JARVIS_SUPABASE_SERVICE_ROLE_KEY="from-env-0123")
        self._load()
        self.assertEqual(os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "from-env-0123")

    def test_missing_keys_stop_with_message_not_value(self):
        os.environ["JARVIS_ENV_FILE"] = str(self.d / "nope.env")
        with self.assertRaises(SystemExit) as cm:
            self.ff.queue_client()
        self.assertEqual(str(cm.exception.code), "JARVIS_SUPABASE_* 未設定")

    def test_redact_hides_key_in_error_text(self):
        os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"] = SECRET
        self.assertEqual(self.ff.redact(f"bad header {SECRET} here"), "bad header *** here")
        os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"] = ""
        self.assertEqual(self.ff.redact("nothing"), "nothing")


if __name__ == "__main__":
    unittest.main()
