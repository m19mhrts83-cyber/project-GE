"""515 空室検知の plist の雛形・install スクリプト・runner のテスト（アイテム570）。

本物の launchctl・~/Library/LaunchAgents・Gmail・Slack は使わない。HOME は一時フォルダ、launchctl は記録するだけの偽物。
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LABEL = "com.matsunoma.jarvis.vacancy-notice-515"
TEMPLATE = REPO / "launchd" / f"{LABEL}.plist.template"
INSTALL = REPO / "launchd" / "install_vacancy_notice_515_launchd.sh"
RUNNER = REPO / "launchd" / "vacancy_notice_515_runner.sh"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)0\d{1,3}-?\d{2,4}-?\d{4}(?!\d)")
BASH = shutil.which("bash") or "/bin/bash"


class VacancyNotice515LaunchdTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="tmp__")  # 名前に __ があっても通ること
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.home = self.d / "home & <x>"  # XML の記号と空白を含む場所でも壊れないこと
        self.home.mkdir()
        self.agent = self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        self.calls = self.d / "launchctl.log"
        fake = self.d / "bin" / "launchctl"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n', encoding="utf-8")
        fake.chmod(0o755)

    def run_sh(self, *args: str, script: Path = INSTALL) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home), "PATH": f"{self.d / 'bin'}:{os.environ['PATH']}"}
        return subprocess.run([BASH, str(script), *args], env=env, capture_output=True, timeout=30)

    def fake_repo(self, worktree: bool) -> Path:
        repo = self.d / "repo"
        (repo / "launchd").mkdir(parents=True)
        for f in (TEMPLATE, INSTALL, RUNNER):
            shutil.copy(f, repo / "launchd" / f.name)
        if worktree:
            (repo / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
        else:
            (repo / ".git").mkdir()
        return repo

    def test_no_absolute_home_or_personal_values(self) -> None:
        for f in (TEMPLATE, INSTALL, RUNNER):
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("/Users/", text, f.name)
            self.assertNotIn("/home/", text, f.name)
            self.assertIsNone(EMAIL.search(text), f"{f.name}: メールアドレスらしき直書き")
            self.assertIsNone(PHONE.search(text), f"{f.name}: 電話番号らしき直書き")
        self.assertFalse((REPO / "launchd" / f"{LABEL}.plist").exists(), "置き換え前の plist が残っている")

    def test_render_points_to_real_script_and_keeps_schedule(self) -> None:
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        d = plistlib.loads(r.stdout)
        self.assertEqual(d["Label"], LABEL)
        self.assertEqual(d["ProgramArguments"], [str(RUNNER)])
        self.assertTrue(os.access(d["ProgramArguments"][0], os.X_OK), "runner が無いか実行できない")
        self.assertEqual(d["WorkingDirectory"], str(REPO))
        self.assertEqual(d["StartCalendarInterval"], [{"Hour": 8, "Minute": 10}, {"Hour": 18, "Minute": 10}])
        self.assertIs(d["RunAtLoad"], False)
        logs = f"{self.home}/Library/Logs/jarvis_515"
        self.assertEqual(d["StandardOutPath"], f"{logs}/vacancy_notice.out.log")
        self.assertEqual(d["StandardErrorPath"], f"{logs}/vacancy_notice.err.log")
        body = r.stdout.decode("utf-8").partition("<plist ")[2]
        # 雛形の置き換え漏れだけを見る（一時フォルダの名前にも __ は入りうる）
        for placeholder in re.findall(r"__[A-Z_]+__", TEMPLATE.read_text(encoding="utf-8").partition("<plist ")[2]):
            self.assertNotIn(placeholder, body)
        self.assertFalse(self.calls.exists(), "表示だけなのに launchctl を呼んだ")
        self.assertFalse(self.agent.exists())

    def test_plist_out_passes_lint(self) -> None:
        out = self.d / "out.plist"
        r = self.run_sh("--plist-out", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(plistlib.loads(out.read_bytes())["Label"], LABEL)
        if shutil.which("plutil"):
            lint = subprocess.run(["plutil", "-lint", str(out)], capture_output=True, text=True)
            self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        self.assertFalse(self.calls.exists())

    def test_yes_installs_then_uninstall_removes(self) -> None:
        repo = self.fake_repo(worktree=False)
        script = repo / "launchd" / INSTALL.name
        r = self.run_sh("--yes", script=script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(plistlib.loads(self.agent.read_bytes())["WorkingDirectory"], str(repo))
        self.assertTrue((self.home / "Library" / "Logs" / "jarvis_515").is_dir())
        self.assertIn(f"bootstrap gui/{os.getuid()} {self.agent}", self.calls.read_text(encoding="utf-8"))
        r = self.run_sh("--uninstall", script=script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.agent.exists())

    def test_yes_refuses_worktree(self) -> None:
        repo = self.fake_repo(worktree=True)
        r = self.run_sh("--yes", script=repo / "launchd" / INSTALL.name)
        self.assertEqual(r.returncode, 3)
        self.assertFalse(self.agent.exists())
        self.assertFalse(self.calls.exists())

    def test_unknown_option_does_nothing(self) -> None:
        self.assertEqual(self.run_sh("--install").returncode, 2)
        self.assertEqual(self.run_sh("--plist-out").returncode, 2)
        self.assertFalse(self.calls.exists())

    @unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
    def test_runner_calls_detector_and_maps_exit_code(self) -> None:
        repo = self.fake_repo(worktree=False)
        called = self.d / "python.log"
        py = self.d / "bin" / "fake-python"
        py.write_text(f'#!/bin/sh\necho "$@" >> "{called}"\nexit "$FAKE_RC"\n', encoding="utf-8")
        py.chmod(0o755)
        base = {"HOME": str(self.home), "PATH": os.environ["PATH"], "JARVIS_PYTHON": str(py),
                "VACANCY_NOTICE_CONFIG": str(self.d / "none.json")}

        def run(**extra: str) -> int:
            return subprocess.run(["zsh", "-f", str(repo / "launchd" / RUNNER.name)], env={**base, **extra},
                                  capture_output=True, timeout=30).returncode

        # 1（当たりなし）は正常。2（読めない）は launchd の失敗として残す
        for rc, want in (("0", 0), ("1", 0), ("2", 2)):
            self.assertEqual(run(FAKE_RC=rc), want, f"検知の exit {rc}")
        script = f"{repo}/scripts/vacancy_notice_detect.py --precheck --notify --draft"
        self.assertEqual(called.read_text(encoding="utf-8").splitlines(), [script] * 3)
        self.assertTrue((REPO / "scripts" / "vacancy_notice_detect.py").is_file())
        self.assertEqual(run(FAKE_RC="2", VACANCY_NOTICE_DISABLE="1"), 0)
        self.assertEqual(len(called.read_text(encoding="utf-8").splitlines()), 3, "休止中に検知を呼んだ")


if __name__ == "__main__":
    unittest.main()
