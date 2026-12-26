"""mac_to_onedrive_backup.sh の単体テスト（アイテム585）。ネットにも OneDrive にも出ない。

- rsync は偽物（引数を記録し、名前で失敗を真似る）。知らせも偽物（呼ばれたかだけ記録）。
- zsh が無い環境（CI の ubuntu 等）では動かす試験は飛ばし、静的な確認だけ行う。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "mac_to_onedrive_backup.sh"
NAMES = ["orca-bots", "jarvis-local-share", "jarvis-reports", "jarvis-state", "agent-handoff"]


class StaticTest(unittest.TestCase):
    def test_rsync_uses_whole_file(self):
        body = SCRIPT.read_text(encoding="utf-8")
        line = next(l for l in body.splitlines() if '"$RSYNC" -a' in l)
        self.assertIn(" -W ", line)
        self.assertNotIn("--inplace", line)
        self.assertNotIn("--delete", line)
        self.assertNotIn("--checksum", line)

    def test_reexecs_with_materialize_before_rsync(self):
        # launchd の回だけ mmap で止まる（アイテム589）。rsync より前に実体化を有効にして起動し直す
        body = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("macos_materialize_dataless.py", body)
        self.assertLess(body.index('exec /usr/bin/python3 "$MATERIALIZE"'), body.index('"$RSYNC" -a'))
        self.assertIn("unset MAC_ONEDRIVE_MATERIALIZE_REEXEC", body)


@unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        for rel in [".orca/bots", ".local/share/jarvis", ".jarvis_reports", "git-repos/.jarvis_state", "git-repos/agent-handoff"]:
            (self.home / rel).mkdir(parents=True)
        self.dest = self.tmp / "od" / "写し"
        self.dest.parent.mkdir()
        self.args_log = self.tmp / "rsync_args.txt"
        self.notify_log = self.tmp / "notify.txt"
        rsync = self.tmp / "fake_rsync"
        rsync.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            echo "$*" >> "{self.args_log}"
            for a in "$@"; do last="$a"; done
            case "$last" in
              *orca-bots/)
                echo "rsync(1): error: 001/MEMORY.md: mmap: Resource deadlock avoided" >&2
                echo "rsync(0): error: unexpected end of file" >&2
                exit 1;;
            esac
            echo "Number of files transferred: 2"
            echo "Total transferred file size: 10 B"
            exit 0
            """))
        rsync.chmod(0o755)
        notify = self.tmp / "fake_notify"
        notify.write_text(f'#!/bin/sh\necho "$*" >> "{self.notify_log}"\n')
        notify.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), MAC_ONEDRIVE_DEST=str(self.dest),
                        MAC_ONEDRIVE_RSYNC=str(rsync), MAC_ONEDRIVE_NOTIFY=str(notify),
                        MAC_ONEDRIVE_RETRY_WAIT="0")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self):
        return subprocess.run(["zsh", str(SCRIPT)], env=self.env, capture_output=True, text=True, timeout=60)

    def last_log(self):
        log = self.home / "Library/Logs/mac_onedrive_backup/backup.log"
        return log.read_text(encoding="utf-8").strip().splitlines()[-1]

    def test_one_source_fails_others_still_copied_and_file_named(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        line = self.last_log()
        self.assertIn("| FAIL |", line)
        self.assertIn("orca-bots=失敗(rc1:001/MEMORY.md mmap)", line)
        for n in NAMES[1:]:
            self.assertIn(f"{n}=ok(2)", line)
        calls = self.args_log.read_text().splitlines()
        self.assertEqual(len(calls), 7)  # 失敗した元だけ3回、ほかは1回
        self.assertIn("再試行2", line)
        for c in calls:
            self.assertIn(" -W ", f" {c} ")
        self.assertIn("orca-bots=失敗", self.notify_log.read_text())

    def test_all_ok(self):
        # orca-bots の写し先名で失敗を真似るので、偽 rsync を全部成功に差し替える
        Path(self.env["MAC_ONEDRIVE_RSYNC"]).write_text(
            f'#!/bin/sh\necho "$*" >> "{self.args_log}"\necho "Number of files transferred: 1"\nexit 0\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        line = self.last_log()
        self.assertIn("| OK |", line)
        self.assertFalse(self.notify_log.exists())

    # ---- 再試行（アイテム585）: 一時的な失敗はその晩のうちにやり直す
    def flaky_rsync(self, rc, message):
        """orca-bots だけ1回目に失敗し、2回目に通る偽 rsync。"""
        flag = self.tmp / "failed_once"
        Path(self.env["MAC_ONEDRIVE_RSYNC"]).write_text(textwrap.dedent(f"""\
            #!/bin/sh
            echo "$*" >> "{self.args_log}"
            for a in "$@"; do last="$a"; done
            echo "Number of files transferred: 2"
            case "$last" in
              *orca-bots/) if [ ! -e "{flag}" ]; then
                touch "{flag}"; echo "{message}" >&2; exit {rc}
              fi;;
            esac
            exit 0
            """))

    def test_transient_failure_is_retried_and_ok(self):
        for rc, msg in [(1, "rsync(1): error: a.json: mmap: Resource deadlock avoided"),
                        (23, "rsync(1): warning: a.json: file truncated while reading")]:
            with self.subTest(rc=rc):
                (self.tmp / "failed_once").unlink(missing_ok=True)
                self.args_log.unlink(missing_ok=True)
                self.flaky_rsync(rc, msg)
                self.assertEqual(self.run_script().returncode, 0)
                line = self.last_log()
                self.assertIn("| OK |", line)
                self.assertIn("orca-bots=ok(4)再試行1", line)
                self.assertIn("jarvis-state=ok(2) ", line)
                self.assertEqual(len(self.args_log.read_text().splitlines()), 6)
                self.assertFalse(self.notify_log.exists())
                err = self.home / "Library/Logs/mac_onedrive_backup/last_orca-bots.err"
                self.assertIn(msg, err.read_text(encoding="utf-8"))  # 1回目の理由が残る

    # ---- 戻った知らせ（アイテム589）: 赤のあと初めて ok の回だけ 🟢 を1回
    def all_ok_rsync(self):
        Path(self.env["MAC_ONEDRIVE_RSYNC"]).write_text(
            '#!/bin/sh\necho "Number of files transferred: 1"\nexit 0\n')

    def notified(self):
        return self.notify_log.read_text().splitlines() if self.notify_log.exists() else []

    def test_green_once_after_fail(self):
        self.run_script()  # orca-bots が失敗 → 🔴
        self.assertEqual(len(self.notified()), 1)
        self.all_ok_rsync()
        self.assertEqual(self.run_script().returncode, 0)
        got = self.notified()
        self.assertEqual(len(got), 2)
        self.assertTrue(got[1].startswith("--green 夜のOneDrive写しが失敗から戻った"), got[1])
        self.run_script()  # 次の ok では出さない
        self.assertEqual(len(self.notified()), 2)

    def test_green_from_log_when_no_state(self):
        # 状態ファイルが無い（この直しより前の失敗）: 記録に直近の FAIL があれば1回だけ 🟢
        log_dir = self.home / "Library/Logs/mac_onedrive_backup"
        log_dir.mkdir(parents=True)
        today = subprocess.run(["date", "+%Y-%m-%d"], capture_output=True, text=True).stdout.strip()
        (log_dir / "backup.log").write_text(f"{today} 03:30:05 | FAIL | 新規・更新 0件 | 0 MB | 0秒 | orca-bots=失敗(rc1)\n")
        self.all_ok_rsync()
        self.run_script()
        self.run_script()
        got = self.notified()
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith("--green "))

    def test_no_green_for_old_fail_only(self):
        log_dir = self.home / "Library/Logs/mac_onedrive_backup"
        log_dir.mkdir(parents=True)
        (log_dir / "backup.log").write_text("2020-01-01 03:30:05 | FAIL | 新規・更新 0件 | 0 MB | 0秒 | x=失敗(rc1)\n")
        self.all_ok_rsync()
        self.run_script()
        self.assertEqual(self.notified(), [])


if __name__ == "__main__":
    unittest.main()
