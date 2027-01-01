"""launchd/family_journal_weekly_runner.sh と本体の設定読込のテスト（通信・取込・Notion・送信・本番の記録の書き込みなし）。

ランナーは偽の Python（受けた引数と、子へ渡った設定を書くだけ）・偽の .env・一時の HOME で動かす。
本体（scripts/jarvis_family_journal_weekly.py）は一時の vault と架空の Journal で --check-config・--dry-run を動かし、
Notion の呼び出し・取込・記録の書き込みは止めておく（呼ばれたら失敗）。
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_family_journal_weekly as family  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "family_journal_weekly_runner.sh"
INSTALLER = REPO / "launchd" / "install_family_journal_weekly_launchd.sh"
MORNING = REPO / "scripts" / "jarvis_morning_mac_refresh.py"
SAMPLE = REPO / "config" / "family_journal_weekly_runner.example.env"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-notion-token-value"
ENV_LINES = f"NOTION_API_TOKEN={SECRET}\n"
PROD = "jarvis_family_journal_weekly.py --pull --apply --auto"


def fake_python(path: Path, called: Path) -> None:
    """-c は --check の確かめ（FAKE_IMPORT_RC）。-u の次が本体（FAKE_RC・FAKE_CFG_RC）。"""
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then exit "${FAKE_IMPORT_RC:-0}"; fi\n'
        '[ "$1" = "-u" ] && shift\n'
        's="${1##*/}"; shift\n'
        f'echo "$s${{*:+ $*}} py=$JARVIS_PYTHON" >> "{called}"\n'
        'if [ "$1" = "--check-config" ]; then\n'
        '  echo \'{"NOTION_API_TOKEN": "設定あり"}\'\n'
        '  exit "${FAKE_CFG_RC:-0}"\n'
        "fi\n"
        # .env を読んだ値が子に渡っていること（値そのものはログに出さない）
        f'[ "$NOTION_API_TOKEN" = "{SECRET}" ] || echo "no-secret-in-env"\n'
        'echo "本体の出力"\n'
        'exit "${FAKE_RC:-0}"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FamilyJournalWeeklyRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        self.called = self.d / "called.log"
        self.logs = self.d / "logs"
        self.fake_py = self.d / "fake_python"
        fake_python(self.fake_py, self.called)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("JARVIS_", "FAKE_", "NOTION_"))
        }
        env.update(
            HOME=str(self.d),
            PATH=f"{self.d / 'bin'}:/usr/bin:/bin",
            JARVIS_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
            JARVIS_FAMILY_JOURNAL_LOG_DIR=str(self.logs),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.logs.glob("weekly_*.log")))

    # ---- 本番と同じ呼び方（引数なし） ----
    def test_no_args_runs_pull_apply_auto_once_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        # 本体の --pull にも同じ Python が渡る
        self.assertEqual(self._calls(), [f"{PROD} py={self.fake_py}"])
        log = self._log()
        self.assertIn("# start ", log)
        self.assertIn("本体の出力", log)
        self.assertIn("# end exit=0", log)
        self.assertNotIn("# env:", log)
        self.assertNotIn("no-secret-in-env", log)
        self.assertNotIn(SECRET, log)

    def test_exit_code_of_weekly_is_returned_and_logged(self):
        # 以前は失敗すると「# end exit=」が残らなかった
        for code in ("1", "2"):
            with self.subTest(code):
                p = self._run(FAKE_RC=code)
                self.assertEqual(p.returncode, int(code))
                self.assertIn(f"# end exit={code}", self._log())

    def test_dry_run_passes_dry_run_only(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"jarvis_family_journal_weekly.py --dry-run py={self.fake_py}"])
        self.assertIn("ログ: ", p.stdout)
        self.assertIn("# dry-run:", self._log())

    def test_private_env_file_name_is_also_accepted(self):
        other = self.d / "other.env"
        other.write_text(ENV_LINES, encoding="utf-8")
        self.assertEqual(self._run(JARVIS_ENV_FILE="", JARVIS_PRIVATE_ENV_FILE=str(other)).returncode, 0)
        self.assertEqual(len(self._calls()), 1)
        self.assertNotIn("no-secret-in-env", self._log())

    def test_missing_env_file_still_runs_and_says_so(self):
        # 本体は環境変数の NOTION_API_TOKEN でも動くので、ランナーでは止めない（無ければ本体が 2 で終わる）
        nope = self.d / "nope.env"
        p = self._run(JARVIS_ENV_FILE=str(nope), NOTION_API_TOKEN=SECRET)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [f"{PROD} py={self.fake_py}"])
        self.assertIn(f"# env: {nope} は無し", self._log())
        self.assertNotIn("no-secret-in-env", self._log())

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(len(self._calls()), 1)
        log = self._log()
        self.assertIn("読めない行がある", log)
        self.assertNotIn("leaked-fragment", log + p.stdout + p.stderr)
        # 以前のように .env のエラー文を別ログへ書かない
        self.assertFalse((self.logs / "env_source.err.log").exists())

    def test_python_order_and_defaults_under_home(self):
        # JARVIS_PYTHON が先、次に JARVIS_PYTHON_MAC
        self.assertEqual(self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py)).returncode, 0)
        # どちらも無ければ $HOME/selenium_env、ログは $HOME/Library/Logs/jarvis_family_journal（従来どおり）
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="", JARVIS_FAMILY_JOURNAL_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls()[-1], f"{PROD} py={py}")
        self.assertTrue(list((self.d / "Library" / "Logs" / "jarvis_family_journal").glob("weekly_*.log")))

    def test_python_falls_back_to_python3_on_path_and_says_so(self):
        (self.d / "bin").mkdir()
        shutil.copy2(self.fake_py, self.d / "bin" / "python3")
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{PROD} py={self.d / 'bin' / 'python3'}"])
        self.assertIn("python3 を使う", self._log())

    def test_no_python_at_all_is_127(self):
        # python3 だけ無い PATH（ランナーが使う dirname・date・mkdir は置く）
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
    def test_check_touches_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        # 本体は --check-config だけ（取込・Notion なし）
        self.assertEqual(self._calls(), [f"jarvis_family_journal_weekly.py --check-config py={self.fake_py}"])
        self.assertFalse(self.logs.exists())
        self.assertIn("OK  設定 NOTION_API_TOKEN: あり", p.stdout)
        self.assertIn("OK  Python に PyYAML が入っている", p.stdout)
        self.assertIn("OK  Python に requests が入っている", p.stdout)
        self.assertIn("OK  本体の --check-config（終了コード 0", p.stdout)
        self.assertIn("無い・初回に作る", p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text("OTHER=1\n", encoding="utf-8")
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 NOTION_API_TOKEN: 未設定", p.stdout)

    def test_check_reports_missing_env_file(self):
        p = self._run("--check", JARVIS_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  秘密の .env:", p.stdout)

    def test_check_reports_python_problems(self):
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python に PyYAML が入っている", p.stdout)
        self.assertIn("NG  Python に requests が入っている", p.stdout)
        p = self._run("--check", JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)

    def test_check_reports_bad_config_from_weekly(self):
        p = self._run("--check", FAKE_CFG_RC="2")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  本体の --check-config（終了コード 2", p.stdout)

    def test_mixed_or_unknown_args_never_run_production(self):
        for args in (("--check", "--dry-run"), ("--dry-run", "x"), ("--apply",), ("--force",), ("--bogus",)):
            with self.subTest(args):
                self.assertEqual(self._run(*args).returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        for word in ("使い方:", "画面:", "秘密の読み方:", "失敗時の見え方:"):
            self.assertIn(word, p.stdout)
        self.assertNotIn("set -euo", p.stdout)
        self.assertEqual(self._calls(), [])


class WeeklySettingsTests(unittest.TestCase):
    """本体の設定の読み方（環境変数・既定）と --check-config・--dry-run が何も書かないこと。中身は架空。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.vault = self.d / "vault"
        self.journal = self.vault / "01_Journaling" / "★Journal" / "2030-01"
        self.journal.mkdir(parents=True)
        (self.journal / "2030-01-09.md").write_text("架空の記録。睡眠は足りた。\n", encoding="utf-8")
        self.state = self.d / "state" / "family_journal_weekly.json"
        for target in ("_req", "pull_journal", "upsert_week_page", "save_state", "_save_yaml"):
            p = patch.object(family, target, side_effect=AssertionError(f"{target} を呼んだ"))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(family, "STATE_PATH", self.state)
        p.start()
        self.addCleanup(p.stop)

    def _env(self, **kv: str):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "NOTION_"))}
        clean.update(HOME=str(self.d), **kv)
        return patch.dict(os.environ, clean, clear=True)

    def _main(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with patch.object(sys, "argv", ["jarvis_family_journal_weekly.py", *argv]), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = family.main()
        return rc, buf.getvalue()

    def test_vault_default_and_env(self):
        with self._env(), patch.object(Path, "home", return_value=self.d):
            self.assertEqual(family.vault_root(), self.d / "Documents" / "500_Obsidian_r1")
        with self._env(JARVIS_OBSIDIAN_VAULT=str(self.vault)):
            self.assertEqual(family.vault_root(), self.vault)
        with self._env(JARVIS_OBSIDIAN_VAULT="  "), patch.object(Path, "home", return_value=self.d):
            self.assertEqual(family.vault_root(), self.d / "Documents" / "500_Obsidian_r1")

    def test_pull_python_order(self):
        with self._env(JARVIS_PYTHON="/x/py", JARVIS_PYTHON_MAC="/y/py"):
            self.assertEqual(family.pull_python(), Path("/x/py"))
        with self._env(JARVIS_PYTHON_MAC="/y/py"):
            self.assertEqual(family.pull_python(), Path("/y/py"))
        with self._env(), patch.object(Path, "home", return_value=self.d):
            # selenium_env が無ければ今の Python
            self.assertEqual(family.pull_python(), Path(sys.executable))
            py = self.d / "selenium_env" / "venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text("", encoding="utf-8")
            self.assertEqual(family.pull_python(), py)

    def test_check_config_ok_and_no_secret(self):
        with self._env(NOTION_API_TOKEN=SECRET, JARVIS_OBSIDIAN_VAULT=str(self.vault)), \
                patch.object(family, "_load_yaml", return_value={"coaching_hub_page_id": "dummy"}):
            rc, out = self._main("--check-config")
        self.assertEqual(rc, 0, out)
        self.assertIn('"NOTION_API_TOKEN": "設定あり"', out)
        self.assertIn("（あり）", out)
        self.assertIn("値は読まない", out)
        self.assertNotIn(SECRET, out)
        self.assertFalse(self.state.exists())

    def test_check_config_reports_missing(self):
        for env, cfg, word in (
            ({"JARVIS_OBSIDIAN_VAULT": str(self.vault)}, {"coaching_hub_page_id": "x"}, "未設定"),
            ({"NOTION_API_TOKEN": SECRET, "JARVIS_OBSIDIAN_VAULT": str(self.d / "no")}, {"coaching_hub_page_id": "x"}, "（無い）"),
            ({"NOTION_API_TOKEN": SECRET, "JARVIS_OBSIDIAN_VAULT": str(self.vault)}, {}, "に無い"),
        ):
            with self.subTest(word), self._env(**env), patch.object(family, "_load_yaml", return_value=cfg):
                rc, out = self._main("--check-config")
                self.assertEqual(rc, 2)
                self.assertIn(word, out)

    def test_check_config_reads_real_yaml_without_network(self):
        # リポの config/notion_family_coaching.yaml を読むだけ（中身は出さない）
        with self._env(NOTION_API_TOKEN=SECRET, JARVIS_OBSIDIAN_VAULT=str(self.vault)):
            rc, out = self._main("--check-config")
        self.assertEqual(rc, 0, out)
        self.assertIn("notion_family_coaching.yaml にあり", out)

    def test_dry_run_reads_vault_from_env_and_writes_nothing(self):
        root = self.vault / "01_Journaling" / "★Journal"
        end = datetime(2030, 1, 11, tzinfo=family.JST)
        with self._env(JARVIS_OBSIDIAN_VAULT=str(self.vault)), \
                patch.object(family, "JOURNAL_ROOT", family.vault_root() / family.JOURNAL_REL):
            self.assertEqual(family.JOURNAL_ROOT, root)
            rc, out = self._main("--dry-run", "--end", end.strftime("%Y-%m-%d"))
        self.assertEqual(rc, 0)
        self.assertIn("架空の記録", out)
        self.assertIn("1日", out)
        self.assertFalse(self.state.exists())



class PullJournalTests(unittest.TestCase):
    def test_pull_journal_survives_missing_python(self):
        # 取込の Python が無くても落ちずに続ける（存在しない Python なので取込も通信も起きない）
        with tempfile.TemporaryDirectory() as d, \
                patch.dict(os.environ, {"JARVIS_PYTHON": str(Path(d) / "no-python")}), \
                contextlib.redirect_stdout(io.StringIO()):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                family.pull_journal()
        self.assertIn("起動できない", err.getvalue())


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        for path in (RUNNER, SAMPLE):
            self.assertNotIn("/Users/", path.read_text(encoding="utf-8"), path.name)

    def test_sample_has_no_value(self):
        for line in SAMPLE.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                self.fail(f"見本に有効な行がある: {line}")

    def test_called_scripts_exist(self):
        self.assertTrue((REPO / "scripts" / "jarvis_family_journal_weekly.py").is_file())
        self.assertTrue(family.OGD_PULL.is_file())

    def test_callers_still_call_runner_without_args(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/family_journal_weekly_runner.sh"', src)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)
        morning = MORNING.read_text(encoding="utf-8")
        self.assertIn('["/bin/zsh", str(FAMILY_JOURNAL_RUNNER)]', morning)
        # 朝の取りこぼしが読む記録の場所と本体の記録の場所が同じ
        self.assertIn('FAMILY_JOURNAL_STATE = REPO / ".jarvis_state" / "family_journal_weekly.json"', morning)
        self.assertEqual(family.STATE_PATH, REPO / ".jarvis_state" / "family_journal_weekly.json")


if __name__ == "__main__":
    unittest.main()
