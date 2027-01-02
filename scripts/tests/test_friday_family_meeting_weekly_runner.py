"""launchd/friday_family_meeting_weekly_runner.sh と本体の --check-config のテスト（通信・送信・ブラウザ・本番の記録の書き込みなし）。

ランナーは偽の Python（受けた引数と、子へ渡った設定を書くだけ）・偽の .env・一時の HOME で動かす。
本体（scripts/friday_family_meeting_weekly.py）は設定ファイルの場所と道具の有無を一時の物へ差し替えて
--check-config だけを動かす。Genspark・Notion・NotebookLM・Slack・記録の書き込みは止めておく（呼ばれたら失敗）。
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
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import friday_family_meeting_weekly as weekly  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "friday_family_meeting_weekly_runner.sh"
INSTALLER = REPO / "launchd" / "install_friday_family_meeting_weekly_launchd.sh"
SAMPLE = REPO / "config" / "friday_family_meeting_weekly_runner.example.env"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-notion-token-value"
GSK_SECRET = "dummy-gsk-key-value"
ENV_LINES = f"NOTION_API_TOKEN={SECRET}\nGSK_API_KEY={GSK_SECRET}\n"
BODY = "friday_family_meeting_weekly.py"


def fake_python(path: Path, called: Path) -> None:
    """-u の次が本体。受けた引数と PATH を書く（FAKE_RC・FAKE_CFG_RC で終了コードを変える）。"""
    path.write_text(
        "#!/bin/sh\n"
        '[ "$1" = "-u" ] && shift\n'
        's="${1##*/}"; shift\n'
        f'echo "$s${{*:+ $*}}" >> "{called}"\n'
        f'echo "PATH=$PATH" >> "{called}.path"\n'
        'if [ "$1" = "--check-config" ]; then\n'
        '  echo \'{"ok": true, "ng": []}\'\n'
        '  exit "${FAKE_CFG_RC:-0}"\n'
        "fi\n"
        # .env を読んだ値が子に渡っていること（値そのものはログに出さない）
        f'[ "$NOTION_API_TOKEN" = "{SECRET}" ] || echo "no-secret-in-env"\n'
        f'[ "$GSK_API_KEY" = "{GSK_SECRET}" ] || echo "no-gsk-in-env"\n'
        'echo "本体の出力"\n'
        'exit "${FAKE_RC:-0}"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class FridayFamilyMeetingRunnerTests(unittest.TestCase):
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
        # gsk の偽物（--check が PATH で探す）
        self.bin = self.d / "bin"
        self.bin.mkdir()
        gsk = self.bin / "gsk"
        gsk.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gsk.chmod(0o755)

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("JARVIS_", "FAKE_", "NOTION_", "GSK_", "FRIDAY_", "SLACK_"))
        }
        env.update(
            HOME=str(self.d),
            PATH="/usr/bin:/bin",
            JARVIS_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
            FRIDAY_FAMILY_MEETING_LOG_DIR=str(self.logs),
            FRIDAY_FAMILY_MEETING_PATH=f"{self.bin}:/usr/bin:/bin",
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _paths(self) -> list[str]:
        p = Path(f"{self.called}.path")
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def _log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.logs.glob("run_*.log")))

    # ---- 本番と同じ呼び方（日曜は引数なし・月曜は --retry） ----
    def test_no_args_runs_body_once_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), [BODY])
        log = self._log()
        self.assertIn("# start ", log)
        self.assertIn("args=\n", log)
        self.assertIn("本体の出力", log)
        self.assertIn("# end exit=0", log)
        self.assertNotIn("# env:", log)
        self.assertNotIn("no-secret-in-env", log)
        self.assertNotIn("no-gsk-in-env", log)
        self.assertNotIn(SECRET, log)
        self.assertNotIn(GSK_SECRET, log)

    def test_retry_and_other_args_pass_through(self):
        self.assertEqual(self._run("--retry").returncode, 0)
        self.assertEqual(self._run("--date", "2030-01-06", "--skip-infographic").returncode, 0)
        self.assertEqual(self._calls(), [f"{BODY} --retry", f"{BODY} --date 2030-01-06 --skip-infographic"])
        self.assertIn("args=--retry", self._log())

    def test_exit_code_of_body_is_returned_and_logged(self):
        for code in ("1", "2"):
            with self.subTest(code):
                p = self._run(FAKE_RC=code)
                self.assertEqual(p.returncode, int(code))
                self.assertIn(f"# end exit={code}", self._log())

    def test_dry_run_passes_through_and_prints_log_path(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), [f"{BODY} --dry-run"])
        self.assertIn("ログ: ", p.stdout)
        self.assertIn(str(self.logs), p.stdout)

    def test_default_path_is_unchanged(self):
        # FRIDAY_FAMILY_MEETING_PATH が無ければ従来の PATH（gsk は $HOME/.local/bin）
        p = self._run(FRIDAY_FAMILY_MEETING_PATH="")
        self.assertEqual(p.returncode, 0, p.stderr)
        h = str(self.d)
        self.assertEqual(
            self._paths(),
            [f"PATH={h}/.local/bin:{h}/.genspark-tool-cli/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"],
        )

    def test_path_can_be_set_in_env_file(self):
        self.env_file.write_text(ENV_LINES + f'FRIDAY_FAMILY_MEETING_PATH="{self.bin}:/bin"\n', encoding="utf-8")
        self.assertEqual(self._run(FRIDAY_FAMILY_MEETING_PATH="").returncode, 0)
        self.assertEqual(self._paths(), [f"PATH={self.bin}:/bin"])

    def test_private_env_file_name_is_also_accepted(self):
        other = self.d / "other.env"
        other.write_text(ENV_LINES, encoding="utf-8")
        self.assertEqual(self._run(JARVIS_ENV_FILE="", JARVIS_PRIVATE_ENV_FILE=str(other)).returncode, 0)
        self.assertEqual(len(self._calls()), 1)
        self.assertNotIn("no-secret-in-env", self._log())

    def test_missing_env_file_still_runs_and_says_so(self):
        # 本体が足りない物を失敗として知らせる（#ops 等）ので、ランナーでは止めない
        nope = self.d / "nope.env"
        p = self._run(JARVIS_ENV_FILE=str(nope), NOTION_API_TOKEN=SECRET, GSK_API_KEY=GSK_SECRET)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), [BODY])
        self.assertIn(f"# env: {nope} は無し", self._log())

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
        self.assertEqual(self._run(JARVIS_PYTHON="", JARVIS_PYTHON_MAC=str(self.fake_py)).returncode, 0)
        # どちらも無ければ $HOME/selenium_env、ログは $HOME/Library/Logs/friday_family_meeting_weekly（従来どおり）
        py = self.d / "selenium_env" / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, py)
        p = self._run(JARVIS_PYTHON="", FRIDAY_FAMILY_MEETING_LOG_DIR="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self._calls()), 2)
        self.assertTrue(list((self.d / "Library" / "Logs" / "friday_family_meeting_weekly").glob("run_*.log")))

    def test_missing_python_is_127_and_does_not_fall_back(self):
        # playwright が要るので PATH の python3 には落とさない
        (self.bin / "python3").symlink_to(self.fake_py)
        p = self._run(JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 127)
        self.assertEqual(self._calls(), [])
        log = self._log()
        self.assertIn("# python: ", log)
        self.assertIn("# end exit=127", log)

    # ---- --check ----
    def test_check_touches_nothing_and_prints_no_secret(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self._calls(), [f"{BODY} --check-config"])
        self.assertFalse(self.logs.exists())
        for word in (
            "OK  設定 NOTION_API_TOKEN（または NOTION_TOKEN）: あり",
            "OK  設定 GSK_API_KEY: あり",
            "OK  gsk コマンドが PATH にある",
            "OK  本体の --check-config（終了コード 0",
            "無い・初回に作る",
            "ブラウザの出し方: headless（既定）",
        ):
            self.assertIn(word, p.stdout)
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertNotIn(GSK_SECRET, p.stdout + p.stderr)

    def test_check_reports_what_is_missing(self):
        self.env_file.write_text("OTHER=1\n", encoding="utf-8")
        (self.bin / "gsk").unlink()
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 NOTION_API_TOKEN（または NOTION_TOKEN）: 未設定", p.stdout)
        self.assertIn("NG  設定 GSK_API_KEY: 未設定", p.stdout)
        self.assertIn("NG  gsk コマンドが PATH にある", p.stdout)

    def test_check_accepts_notion_token_name(self):
        self.env_file.write_text(f"NOTION_TOKEN={SECRET}\nGSK_API_KEY={GSK_SECRET}\n", encoding="utf-8")
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_check_reports_missing_env_file_and_python(self):
        p = self._run("--check", JARVIS_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  秘密の .env:", p.stdout)
        p = self._run("--check", JARVIS_PYTHON=str(self.d / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  Python:", p.stdout)
        # Python が無い時は本体の --check-config を呼ばない（1回目の分だけ）
        self.assertEqual(self._calls(), [f"{BODY} --check-config"])

    def test_check_reports_bad_config_from_body(self):
        p = self._run("--check", FAKE_CFG_RC="2")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  本体の --check-config（終了コード 2", p.stdout)

    def test_check_with_other_args_runs_nothing(self):
        for args in (("--check", "--dry-run"), ("--check", "--retry")):
            with self.subTest(args):
                self.assertEqual(self._run(*args).returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_help_runs_nothing(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        for word in ("何をする:", "いつ動く:", "画面:", "秘密の読み方:", "使い方:", "失敗時の見え方:", "headless"):
            self.assertIn(word, p.stdout)
        self.assertNotIn("set -euo", p.stdout)
        self.assertEqual(self._calls(), [])


class CheckConfigTests(unittest.TestCase):
    """本体の --check-config。設定ファイル・道具の場所を一時の物へ差し替える。中身は架空。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.family_yaml = self.d / "family.yaml"
        self.studio_yaml = self.d / "studio.yaml"
        self.drive = self.d / "drive"
        self.drive.mkdir()
        self.profile = self.d / "profile"
        self.profile.mkdir()
        self.prompt = self.d / "prompt.md"
        self.prompt.write_text("架空のプロンプト\n", encoding="utf-8")
        self.family_yaml.write_text(
            f'root_page_id: "dummy-page"\nautomation:\n  prompt_file: "{self.prompt}"\n',
            encoding="utf-8",
        )
        self.studio_yaml.write_text(
            f'drive_root: "{self.drive}"\nprofile_dir: "{self.profile}"\n'
            'notebooks:\n  family_meeting_weekly:\n    url: "https://example.invalid/notebook/x"\n',
            encoding="utf-8",
        )
        for obj, name, value in (
            (weekly, "FAMILY_YAML", self.family_yaml),
            (weekly, "STUDIO_YAML", self.studio_yaml),
            (weekly.fmw, "STUDIO_YAML", self.studio_yaml),
            (weekly.gsk, "PRIVATE_ENV", self.d / "none.env"),
            (weekly.gsk, "find_gsk", lambda: "/fake/gsk"),
            # 手元の非公開 .env（$HOME/git-repos/.env.jarvis_private）を読まない
            (weekly.fmw, "personal_value", lambda key: os.environ.get(key, "")),
        ):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        # 通信・送信・ブラウザ・記録の書き込みは呼ばれたら失敗
        for name in ("run", "save_state", "slack", "add_notebook_source", "generate_infographic", "insert_into_notion"):
            p = patch.object(weekly, name, side_effect=AssertionError(f"{name} を呼んだ"))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(weekly.gsk, "run_gsk", side_effect=AssertionError("run_gsk を呼んだ"))
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(weekly, "lock", side_effect=AssertionError("lock を取った"))
        p.start()
        self.addCleanup(p.stop)

    def _env(self, **kv: str):
        clean = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("NOTION", "GSK_", "SLACK_", "FRIDAY_", "NOTEBOOKLM_"))
        }
        clean.update(kv)
        return patch.dict(os.environ, clean, clear=True)

    def _main(self) -> tuple[int, dict]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = weekly.main(["--check-config"])
        return rc, json.loads(buf.getvalue())

    def _full_env(self, **kv: str):
        base = {"NOTION_API_TOKEN": SECRET, "GSK_API_KEY": GSK_SECRET, **kv}
        return self._env(**base)

    @unittest.skipUnless(weekly._has_module("playwright"), "playwright が無い（CI）")
    def test_all_ok_with_playwright(self):
        with self._full_env():
            rc, out = self._main()
        self.assertEqual((rc, out["ng"]), (0, []))

    def test_ok_except_playwright_when_missing_and_no_secret(self):
        with self._full_env(), patch("importlib.util.find_spec", return_value=None):
            rc, out = self._main()
        self.assertEqual(rc, 2)
        self.assertEqual(out["ng"], ["Python の playwright（NotebookLM の2工程）"])
        text = json.dumps(out, ensure_ascii=False)
        for hidden in (SECRET, GSK_SECRET, "dummy-page", "example.invalid", str(self.drive), str(self.profile)):
            self.assertNotIn(hidden, text)
        self.assertEqual(out["items"]["ブラウザの出し方"], "headless（既定）")
        self.assertEqual(out["items"]["止める設定"], "動かす")

    def test_reports_missing_secrets_and_tools(self):
        with self._env(), patch.object(weekly.gsk, "find_gsk", side_effect=SystemExit("no gsk")):
            rc, out = self._main()
        self.assertEqual(rc, 2)
        for key in ("NOTION_API_TOKEN", "GSK_API_KEY", "gsk コマンド"):
            self.assertIn(key, out["ng"])
        # Slack の宛先は無くても止めない
        self.assertFalse(any(k.startswith("SLACK_") for k in out["ng"]))
        self.assertEqual(out["items"]["SLACK_WEBHOOK_AI_TEAM_OPS"], "未設定（短報が出ない）")

    def test_has_module_survives_stub_without_spec(self):
        # ほかのテストが仮の playwright を sys.modules に置くと find_spec が ValueError を出す
        import types

        stub = types.ModuleType("fake_mod_for_715")
        stub.__spec__ = None
        with patch.dict(sys.modules, {"fake_mod_for_715": stub}):
            self.assertTrue(weekly._has_module("fake_mod_for_715"))
        self.assertFalse(weekly._has_module("no_such_mod_for_715"))

    def test_reports_missing_config_paths(self):
        self.prompt.unlink()
        shutil.rmtree(self.profile)
        shutil.rmtree(self.drive)
        with self._full_env():
            rc, out = self._main()
        self.assertEqual(rc, 2)
        for key in ("Studio のプロンプト", "NotebookLM 専用プロファイル（ログインの中身は見ない）", "Drive の根（議事録・インフォの置き場）"):
            self.assertIn(key, out["ng"])

    def test_profile_env_overrides_yaml(self):
        other = self.d / "other_profile"
        other.mkdir()
        with self._full_env(NOTEBOOKLM_STUDIO_PROFILE=str(other)):
            self.assertEqual(weekly._studio_profile_dir(), other)
        with self._full_env():
            self.assertEqual(weekly._studio_profile_dir(), self.profile)

    def test_empty_config_is_reported(self):
        self.family_yaml.write_text("{}\n", encoding="utf-8")
        self.studio_yaml.write_text("{}\n", encoding="utf-8")
        with self._full_env():
            rc, out = self._main()
        self.assertEqual(rc, 2)
        self.assertIn("Notion の親ページ（root_page_id）", out["ng"])
        self.assertIn("ノート（notebooks.family_meeting_weekly.url）", out["ng"])

    def test_disable_is_shown_but_not_ng(self):
        with self._full_env(FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE="1", NOTEBOOKLM_BROWSER_DISPLAY="offscreen"):
            _rc, out = self._main()
        self.assertIn("FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE=1", out["items"]["止める設定"])
        self.assertEqual(out["items"]["ブラウザの出し方"], "offscreen")
        self.assertNotIn("止める設定", out["ng"])


class RunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        for path in (RUNNER, SAMPLE):
            self.assertNotIn("/Users/", path.read_text(encoding="utf-8"), path.name)

    def test_sample_has_no_value(self):
        for line in SAMPLE.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                self.fail(f"見本に有効な行がある: {line}")

    def test_installer_still_calls_runner_the_same_way(self):
        src = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/friday_family_meeting_weekly_runner.sh"', src)
        # 日曜は引数なし、月曜は --retry
        self.assertIn("<string>${RUNNER}</string>\n  </array>", src)
        self.assertIn("<string>${RUNNER}</string>\n    <string>--retry</string>", src)
        # 記録の場所は --retry が読むので変えない
        self.assertEqual(weekly.STATE_PATH, REPO / ".jarvis_state" / "friday_family_meeting_weekly.json")

    def test_called_scripts_exist(self):
        for name in (BODY, "jarvis_notebooklm_add_source.py", "jarvis_notebooklm_studio_run.py", "jarvis_slack_webhook_post.py"):
            self.assertTrue((REPO / "scripts" / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
