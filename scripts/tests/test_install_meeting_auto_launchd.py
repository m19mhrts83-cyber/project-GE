"""launchd/install_meeting_auto_launchd.sh と plist の雛形のテスト（アイテム570）。

本物の launchctl・~/Library/LaunchAgents・録音は使わない。HOME は一時フォルダ、launchctl は記録するだけの偽物。
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LABEL = "com.matsunoma.jarvis.meeting-auto"
TEMPLATE = REPO / "launchd" / f"{LABEL}.plist.template"
INSTALL = REPO / "launchd" / "install_meeting_auto_launchd.sh"
BASH = shutil.which("bash") or "/bin/bash"


class MeetingAutoLaunchdTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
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
        for f in (TEMPLATE, INSTALL):
            shutil.copy(f, repo / "launchd" / f.name)
        (repo / "scripts").mkdir()
        for name in ("meeting_auto_handoff.py", "meeting_hq_transcribe.py", "jarvis_speaker_id_poc.py"):
            shutil.copy(REPO / "scripts" / name, repo / "scripts" / name)
        if worktree:
            (repo / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
        else:
            (repo / ".git").mkdir()
        return repo

    def test_template_has_no_absolute_home(self) -> None:
        for f in (TEMPLATE, INSTALL):
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("/Users/", text, f.name)
            self.assertNotIn("/home/", text, f.name)
        self.assertFalse((REPO / "launchd" / f"{LABEL}.plist").exists(), "置き換え前の plist が残っている")

    def test_render_points_to_real_script_and_keeps_schedule(self) -> None:
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        d = plistlib.loads(r.stdout)
        self.assertEqual(d["Label"], LABEL)
        runtime = self.home / ".local/share/jarvis/meeting"
        self.assertEqual(d["ProgramArguments"], ["/usr/bin/python3", str(runtime / "scripts/meeting_auto_handoff.py")])
        self.assertFalse(runtime.exists(), "表示だけなのに固定先へ写した")
        self.assertEqual(d["WorkingDirectory"], str(runtime))
        self.assertEqual(d["WatchPaths"], [f"{self.home}/.jarvis_state/meeting/in", f"{self.home}/Downloads"])
        self.assertEqual((d["StartInterval"], d["ThrottleInterval"], d["RunAtLoad"]), (900, 60, True))
        logs = f"{self.home}/Library/Logs/jarvis_meeting_auto"
        self.assertEqual(d["StandardOutPath"], f"{logs}/launchd.out.log")
        self.assertEqual(d["StandardErrorPath"], f"{logs}/launchd.err.log")
        body = r.stdout.decode("utf-8").partition("<plist ")[2]
        self.assertNotIn("__", body)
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
        runtime = self.home / ".local/share/jarvis/meeting"
        self.assertEqual(plistlib.loads(self.agent.read_bytes())["WorkingDirectory"], str(runtime))
        for name in ("meeting_auto_handoff.py", "meeting_hq_transcribe.py", "jarvis_speaker_id_poc.py"):
            self.assertEqual((runtime / "scripts" / name).read_bytes(), (repo / "scripts" / name).read_bytes())
        self.assertTrue((self.home / "Library" / "Logs" / "jarvis_meeting_auto").is_dir())
        self.assertTrue((self.home / ".jarvis_state" / "meeting" / "in").is_dir())
        self.assertIn(f"bootstrap gui/{os.getuid()} {self.agent}", self.calls.read_text(encoding="utf-8"))
        r = self.run_sh("--uninstall", script=script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.agent.exists())

    def test_worktree_can_disappear_after_install(self) -> None:
        repo = self.fake_repo(worktree=True)
        r = self.run_sh("--yes", script=repo / "launchd" / INSTALL.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        shutil.rmtree(repo)
        d = plistlib.loads(self.agent.read_bytes())
        copied = Path(d["ProgramArguments"][1])
        # REPO と TRANSCRIBE_SCRIPT も配置先を向き、元の checkout に依存しない。
        import runpy
        module = runpy.run_path(str(copied))
        self.assertEqual(str(module["REPO"]), d["WorkingDirectory"])
        self.assertTrue(module["TRANSCRIBE_SCRIPT"].is_file())
        help_run = subprocess.run(["/usr/bin/python3", str(copied), "--help"], capture_output=True)
        self.assertEqual(help_run.returncode, 0, help_run.stderr)

    def test_missing_source_keeps_existing_installation(self) -> None:
        repo = self.fake_repo(worktree=False)
        script = repo / "launchd" / INSTALL.name
        self.assertEqual(self.run_sh("--yes", script=script).returncode, 0)
        before = self.agent.read_bytes()
        self.calls.unlink()
        runtime = self.home / ".local/share/jarvis/meeting/scripts/meeting_auto_handoff.py"
        old_script = runtime.read_bytes()
        (repo / "scripts/meeting_hq_transcribe.py").unlink()
        self.assertNotEqual(self.run_sh("--yes", script=script).returncode, 0)
        self.assertEqual(self.agent.read_bytes(), before)
        self.assertEqual(runtime.read_bytes(), old_script)
        self.assertFalse(self.calls.exists())

    def test_unknown_option_does_nothing(self) -> None:
        self.assertEqual(self.run_sh("--install").returncode, 2)
        self.assertEqual(self.run_sh("--plist-out").returncode, 2)
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
