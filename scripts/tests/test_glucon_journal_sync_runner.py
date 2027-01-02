"""launchd/glucon_journal_sync_runner.sh と本体の設定読込のテスト（通信・Supabase・送信・本番の記録の書き込みなし）。

ランナーは偽の Python（受けた引数と、子へ渡った設定を書くだけ）・偽の .env・一時の HOME で動かす。
本体（scripts/jarvis_glucon_journal_sync.py）は一時の Journal と架空のノートで --check-config・--dry-run を動かし、
Supabase の呼び出しは止めておく（呼ばれたら失敗）。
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
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_glucon_journal_sync as sync  # noqa: E402
import jarvis_glucon_report_check as report_check  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "glucon_journal_sync_runner.sh"
INSTALLER = REPO / "launchd" / "install_glucon_journal_sync_launchd.sh"
SAMPLE = REPO / "config" / "glucon_journal_sync_runner.example.env"
ZSH = shutil.which("zsh") or "/bin/zsh"
SECRET = "dummy-service-role-value"
ENV_LINES = f"JARVIS_SUPABASE_URL=https://example.invalid\nJARVIS_SUPABASE_SERVICE_ROLE_KEY={SECRET}\n"
STEPS = [
    "jarvis_glucon_journal_sync.py --days 90",
    "jarvis_glucon_report_check.py --mark-checked",
    "jarvis_dashboard_push.py --watch-only",
]


def fake_python(path: Path, called: Path) -> None:
    """-c は --check の確かめ（FAKE_IMPORT_RC）。-u の次が本体。本体ごとの終了コードは FAKE_RC_<sync|report|push>。"""
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then exit "${FAKE_IMPORT_RC:-0}"; fi\n'
        '[ "$1" = "-u" ] && shift\n'
        's="${1##*/}"; shift\n'
        f'echo "$s${{*:+ $*}}" >> "{called}"\n'
        'if [ "$1" = "--check-config" ]; then echo "  OK  設定 JARVIS_SUPABASE_URL: あり"; exit "${FAKE_CFG_RC:-0}"; fi\n'
        # .env を読んだ値が子に渡っていること（値そのものはログに出さない）
        f'[ "$JARVIS_SUPABASE_SERVICE_ROLE_KEY" = "{SECRET}" ] || echo "no-secret-in-env"\n'
        'echo "本体の出力 $s"\n'
        'case "$s" in\n'
        '  jarvis_glucon_journal_sync.py) exit "${FAKE_RC_SYNC:-0}" ;;\n'
        '  jarvis_glucon_report_check.py) exit "${FAKE_RC_REPORT:-0}" ;;\n'
        '  jarvis_dashboard_push.py) exit "${FAKE_RC_PUSH:-0}" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class GluconJournalSyncRunnerTests(unittest.TestCase):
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
            if not k.startswith(("JARVIS_", "FAKE_", "SUPABASE_", "QUIET_EDGE_"))
        }
        env.update(
            HOME=str(self.d),
            PATH=f"{self.d / 'bin'}:/usr/bin:/bin",
            JARVIS_ENV_FILE=str(self.env_file),
            JARVIS_PYTHON=str(self.fake_py),
            JARVIS_GLUCON_LOG_DIR=str(self.logs),
        )
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)

    def _calls(self) -> list[str]:
        return self.called.read_text(encoding="utf-8").splitlines() if self.called.exists() else []

    def _log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.logs.glob("journal_sync_*.log")))

    # ---- 本番と同じ呼び方（引数なし） ----
    def test_no_args_runs_three_steps_in_order_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self._calls(), STEPS)
        log = self._log()
        self.assertIn("# start ", log)
        self.assertIn("本体の出力 jarvis_dashboard_push.py", log)
        self.assertTrue(log.rstrip().endswith("# end exit=0"))
        self.assertNotIn("# env:", log)
        self.assertNotIn("no-secret-in-env", log)
        self.assertNotIn(SECRET, log)

    def test_sync_failure_stops_before_report_and_push(self):
        # 従来どおり 1 が失敗したら 2・3 は呼ばない。以前は「# end exit=」が残らなかった
        for code in ("1", "2"):
            with self.subTest(code):
                self.called.unlink(missing_ok=True)
                p = self._run(FAKE_RC_SYNC=code)
                self.assertEqual(p.returncode, int(code))
                self.assertEqual(self._calls(), STEPS[:1])
                self.assertIn(f"# end exit={code}", self._log())

    def test_report_failure_stops_before_push(self):
        p = self._run(FAKE_RC_REPORT="3")
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self._calls(), STEPS[:2])
        self.assertIn("# end exit=3", self._log())

    def test_push_failure_is_logged_but_not_fatal(self):
        p = self._run(FAKE_RC_PUSH="5")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        log = self._log()
        self.assertIn("# push exit=5", log)
        self.assertIn("# end exit=0", log)

    def test_days_can_be_changed(self):
        self.assertEqual(self._run(JARVIS_GLUCON_JOURNAL_DAYS="30").returncode, 0)
        self.assertEqual(self._calls()[0], "jarvis_glucon_journal_sync.py --days 30")

    def test_bad_days_is_refused_without_running(self):
        for bad in ("0", "-3", "abc", "9x"):
            with self.subTest(bad):
                p = self._run(JARVIS_GLUCON_JOURNAL_DAYS=bad)
                self.assertEqual(p.returncode, 2)
                self.assertIn("1 以上の整数", p.stderr)
                self.assertEqual(self._calls(), [])

    def test_dry_run_runs_only_sync_dry_run(self):
        p = self._run("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self._calls(), ["jarvis_glucon_journal_sync.py --dry-run --days 90"])
        self.assertIn("ログ: ", p.stdout)
        log = self._log()
        self.assertIn("# dry-run:", log)
        self.assertIn("--mark-checked", log)  # この後に何が動くかは書くが、呼ばない

    def test_private_env_file_name_is_also_accepted(self):
        other = self.d / "other.env"
        other.write_text(ENV_LINES, encoding="utf-8")
        self.assertEqual(self._run(JARVIS_ENV_FILE="", JARVIS_PRIVATE_ENV_FILE=str(other)).returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        self.assertNotIn("no-secret-in-env", self._log())

    def test_default_env_file_is_repo_private_env(self):
        # 既定は <リポ>/.env.jarvis_private（無い時は「無し」と残して続ける）
        p = self._run(JARVIS_ENV_FILE="", JARVIS_SUPABASE_SERVICE_ROLE_KEY=SECRET)
        self.assertEqual(p.returncode, 0)
        if not (REPO / ".env.jarvis_private").exists():
            self.assertIn(f"# env: {REPO / '.env.jarvis_private'} は無し", self._log())

    def test_missing_env_file_still_runs_and_says_so(self):
        nope = self.d / "nope.env"
        p = self._run(JARVIS_ENV_FILE=str(nope), JARVIS_SUPABASE_SERVICE_ROLE_KEY=SECRET)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        self.assertIn(f"# env: {nope} は無し", self._log())

    def test_broken_env_line_does_not_stop_nor_leak(self):
        self.env_file.write_text("BROKEN=abc leaked-fragment\n" + ENV_LINES, encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        log = self._log()
        self.assertIn("読めない行がある", log)
        self.assertNotIn("leaked-fragment", log + p.stdout + p.stderr)
        self.assertNotIn(SECRET, log)

    def test_python_can_come_from_env_file_and_falls_back_to_python3(self):
        self.env_file.write_text(ENV_LINES + f"JARVIS_PYTHON={self.fake_py}\n", encoding="utf-8")
        self.assertEqual(self._run(JARVIS_PYTHON="").returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        # 設定の Python が無ければ PATH の python3
        self.called.unlink()
        bindir = self.d / "bin"
        bindir.mkdir()
        shutil.copy(self.fake_py, bindir / "python3")
        self.env_file.write_text(ENV_LINES, encoding="utf-8")
        nope = self.d / "no-python"
        p = self._run(JARVIS_PYTHON=str(nope))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self._calls(), STEPS)
        self.assertIn(f"# python: {nope} が無いので PATH の python3 を使う", self._log())

    def test_no_python_at_all_is_127(self):
        # python3 だけ無い PATH（ランナーが使う dirname・date・mkdir は置く）
        tools = self.d / "tools"
        tools.mkdir()
        for name in ("dirname", "date", "mkdir"):
            (tools / name).symlink_to(shutil.which(name))
        p = self._run(JARVIS_PYTHON=str(self.d / "no-python"), PATH=str(tools))
        self.assertEqual(p.returncode, 127)
        self.assertIn("# end exit=127", self._log())
        self.assertEqual(self._calls(), [])

    def test_default_python_and_log_dir_are_unchanged(self):
        text = RUNNER.read_text(encoding="utf-8")
        self.assertIn("${HOME}/selenium_env/venv/bin/python", text)
        self.assertIn("${HOME}/Library/Logs/jarvis_glucon", text)
        self.assertIn("JARVIS_GLUCON_JOURNAL_DAYS:-90", text)
        self.assertNotIn("/Users/", text)

    # ---- --check ----
    def test_check_ok_calls_check_config_only(self):
        p = self._run("--check")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("OK  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: あり", p.stdout)
        self.assertIn("本体の --check-config", p.stdout)
        self.assertEqual(self._calls(), ["jarvis_glucon_journal_sync.py --check-config --days 90"])
        self.assertNotIn(SECRET, p.stdout + p.stderr)
        self.assertFalse(self.logs.exists())

    def test_check_ng_without_secret_or_module(self):
        self.env_file.write_text("JARVIS_SUPABASE_URL=https://example.invalid\n", encoding="utf-8")
        p = self._run("--check", FAKE_IMPORT_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: 未設定", p.stdout)
        self.assertIn("NG  Python に supabase-py", p.stdout)

    def test_check_ng_when_check_config_fails(self):
        p = self._run("--check", FAKE_CFG_RC="1")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG  本体の --check-config（終了コード 1", p.stdout)

    # ---- 引数 ----
    def test_help_and_unknown_args(self):
        p = self._run("--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("使い方:", p.stdout)
        self.assertNotIn("set -euo", p.stdout)
        p = self._run("--nope")
        self.assertEqual(p.returncode, 2)
        self.assertIn("知らない引数", p.stderr)
        p = self._run("--check", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self._calls(), [])

    def test_installer_still_calls_runner_without_args(self):
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('RUNNER="${REPO_DIR}/launchd/glucon_journal_sync_runner.sh"', text)
        self.assertIn("<string>${RUNNER}</string>\n  </array>", text)

    def test_sample_env_mentions_every_setting(self):
        text = SAMPLE.read_text(encoding="utf-8")
        for name in (
            "JARVIS_ENV_FILE", "JARVIS_PRIVATE_ENV_FILE", "JARVIS_PYTHON", "JARVIS_GLUCON_LOG_DIR",
            "JARVIS_GLUCON_JOURNAL_DAYS", "JARVIS_LANES_OBSIDIAN_JOURNAL", "JARVIS_SUPABASE_URL",
            "JARVIS_SUPABASE_SERVICE_ROLE_KEY",
        ):
            self.assertIn(name, text)
        # 見本に値は入れない（どれも注釈）
        for line in text.splitlines():
            self.assertTrue(not line.strip() or line.startswith("#"), line)


class GluconJournalSyncBodyTests(unittest.TestCase):
    """本体の設定読込・Journal の読み方（通信なし。Supabase を呼んだら失敗）。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.jdir = self.d / "journal"
        (self.jdir / "2026-12").mkdir(parents=True)
        self.today = date.today()
        recent = (self.today - timedelta(days=3)).isoformat()
        old = (self.today - timedelta(days=200)).isoformat()
        (self.jdir / "2026-12" / f"{recent}.md").write_text("今日は物件の融資を相談した\n", encoding="utf-8")
        (self.jdir / "2026-12" / f"{recent}_2.md").write_text(
            "グルコンの準備\n空室対策の話を長めに書いた\n", encoding="utf-8"
        )
        (self.jdir / f"{old}.md").write_text("物件の話（古い）\n", encoding="utf-8")
        (self.jdir / "2026-13-40.md").write_text("物件（日付でない名前）\n", encoding="utf-8")
        (self.jdir / "memo.md").write_text("物件\n", encoding="utf-8")
        self.recent = recent
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "SUPABASE_", "QUIET_EDGE_"))}
        env["JARVIS_LANES_OBSIDIAN_JOURNAL"] = str(self.jdir)
        env["JARVIS_ENV_FILE"] = str(self.d / "none.env")
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sync.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_env_path_order(self):
        self.assertEqual(sync.env_path(), self.d / "none.env")
        os.environ["JARVIS_ENV_FILE"] = ""
        os.environ["JARVIS_PRIVATE_ENV_FILE"] = str(self.d / "b.env")
        self.assertEqual(sync.env_path(), self.d / "b.env")
        os.environ["JARVIS_PRIVATE_ENV_FILE"] = ""
        self.assertEqual(sync.env_path(), sync.ROOT / ".env.jarvis_private")
        # 提出期限ウォッチも同じ順
        os.environ["JARVIS_PRIVATE_ENV_FILE"] = str(self.d / "b.env")
        self.assertEqual(report_check.env_path(), self.d / "b.env")

    def test_load_env_reads_chosen_file_without_overriding(self):
        f = self.d / "a.env"
        f.write_text('# c\nJARVIS_SUPABASE_URL="https://example.invalid"\nJARVIS_GLUCON_X=1\n', encoding="utf-8")
        os.environ["JARVIS_ENV_FILE"] = str(f)
        os.environ["JARVIS_GLUCON_X"] = "already"
        sync.load_env()
        self.assertEqual(os.environ["JARVIS_SUPABASE_URL"], "https://example.invalid")
        self.assertEqual(os.environ["JARVIS_GLUCON_X"], "already")

    def test_journal_dir_order_and_default_from_yaml(self):
        self.assertEqual(sync.journal_dir(), self.jdir)
        del os.environ["JARVIS_LANES_OBSIDIAN_JOURNAL"]
        os.environ["QUIET_EDGE_JOURNAL_DIR"] = str(self.d / "q")
        self.assertEqual(sync.journal_dir(), self.d / "q")
        del os.environ["QUIET_EDGE_JOURNAL_DIR"]
        # 既定は設定 YAML の obsidian_journal（~ はホームに開く。決め打ちの /Users/ ではない）
        got = sync.journal_dir()
        self.assertFalse(str(got).startswith("~"))
        self.assertTrue(str(got).startswith(str(Path.home())))

    def test_dry_run_reads_recent_notes_only_and_needs_no_keys(self):
        with patch.object(sync, "longest_per_day", wraps=sync.longest_per_day) as lpd:
            rc, out, err = self._main("--dry-run", "--days", "30")
        self.assertEqual(rc, 0, err)
        self.assertIn("hits=1 days=30", out)
        self.assertIn(f"- {self.recent} ", out)
        # 同じ日の2本は長い方
        self.assertEqual(len(lpd.call_args.args[0]), 2)

    def test_real_run_without_keys_is_2(self):
        rc, _, err = self._main("--days", "30")
        self.assertEqual(rc, 2)
        self.assertIn("missing", err)

    def test_missing_journal_dir_is_2(self):
        os.environ["JARVIS_LANES_OBSIDIAN_JOURNAL"] = str(self.d / "nope")
        rc, _, err = self._main("--dry-run")
        self.assertEqual(rc, 2)
        self.assertIn("journal dir missing", err)

    def test_real_run_upserts_by_recorded_at(self):
        os.environ["JARVIS_SUPABASE_URL"] = "https://example.invalid"
        os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"] = SECRET
        upserts: list[tuple[dict, str]] = []

        class FakeTable:
            def upsert(self, row, on_conflict):
                upserts.append((row, on_conflict))
                return self

            def execute(self):
                return None

        class FakeClient:
            def table(self, name):
                assert name == "glucon_journal_days"
                return FakeTable()

        fake_mod = type(sys)("supabase")
        fake_mod.create_client = lambda url, key: FakeClient()
        with patch.dict(sys.modules, {"supabase": fake_mod}):
            rc, out, _ = self._main("--days", "30")
        self.assertEqual(rc, 0)
        self.assertIn("# upserted=1", out)
        self.assertEqual([(r["recorded_at"], c) for r, c in upserts], [(self.recent, "recorded_at")])
        self.assertNotIn(SECRET, out)

    def test_check_config_reports_presence_only(self):
        os.environ["JARVIS_SUPABASE_URL"] = "https://example.invalid"
        os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"] = SECRET
        fake_mod = type(sys)("supabase")
        with patch.dict(sys.modules, {"supabase": fake_mod}):
            rc, out, _ = self._main("--check-config", "--days", "30")
        self.assertEqual(rc, 0, out)
        self.assertIn("OK  Journal の場所", out)
        self.assertIn("日付ノート: 2 本", out)
        self.assertIn("OK  設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: あり", out)
        self.assertNotIn(SECRET, out)
        self.assertNotIn("example.invalid", out)

    def test_check_config_ng_when_missing(self):
        os.environ["JARVIS_LANES_OBSIDIAN_JOURNAL"] = str(self.d / "nope")
        rc, out, _ = self._main("--check-config")
        self.assertEqual(rc, 1)
        self.assertIn("NG  Journal の場所", out)
        self.assertIn("NG  設定 JARVIS_SUPABASE_URL: 未設定", out)

    def test_args(self):
        a = sync.parse_args([])
        self.assertEqual((a.days, a.dry_run, a.check_config), (90, False, False))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sync.parse_args(["--days", "abc"])


if __name__ == "__main__":
    unittest.main()
