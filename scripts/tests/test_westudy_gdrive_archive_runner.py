# -*- coding: utf-8 -*-
"""launchd/westudy_gdrive_archive_runner.sh の設定の読み方・置き場の決め方。

一時フォルダにランナーを写し、偽のホーム・偽の Python・偽の .env で動かす。WeStudy・Drive・1Password・
キーチェーンには触れない。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER_REL = "launchd/westudy_gdrive_archive_runner.sh"
EXAMPLE = REPO / "config" / "westudy_gdrive_archive_runner.example.env"
ARCHIVE_REL = "マイドライブ/215_神大家_WeStudyスクレイプ"
ZSH = shutil.which("zsh")


@unittest.skipUnless(ZSH, "zsh がない")
class ArchiveRunnerConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.td, True)
        self.repo, self.home = self.td / "repo", self.td / "home"
        for rel in (
            RUNNER_REL,
            "scripts/westudy_credentials.sh",
            "scripts/macos_materialize_dataless.py",
            "config/op/westudy.env",
        ):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, self.repo / rel)
        self.called = self.td / "called.log"
        self.py = self._python(self.home / "selenium_env/venv/bin/python")
        self._exe(self.td / "bin/pgrep", "exit 1\n")

    def _exe(self, path: Path, body: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def _python(self, path: Path) -> Path:
        return self._exe(
            path,
            f'exec >>"{self.called}"\n'
            'echo "self=$0"\necho "args=$*"\necho "headless=$HEADLESS"\n'
            'echo "user=$WESTUDY_USER"\necho "secret=${DUMMY_SECRET_KEY:-none}"\n',
        )

    def _drive(self, account: str) -> Path:
        path = self.home / "Library/CloudStorage" / f"GoogleDrive-{account}" / ARCHIVE_REL
        path.mkdir(parents=True)
        return path

    def _private_env(self, body: str) -> None:
        (self.repo / ".env.jarvis_private").write_text(body, encoding="utf-8")

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [ZSH, "-f", str(self.repo / RUNNER_REL), *args],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "HOME": str(self.home),
                "PATH": f"{self.td / 'bin'}:/usr/bin:/bin",
                "USER": "tester",
                "OP_BIN": str(self.td / "no-op"),
                "WESTUDY_USER": "u",
                "WESTUDY_PASS": "dummy-pass",
                **extra,
            },
        )

    def _state(self) -> dict:
        return json.loads((self.repo / ".jarvis_state/westudy_gdrive_weekly.json").read_text(encoding="utf-8"))

    def _called(self) -> dict[str, str]:
        return dict(ln.split("=", 1) for ln in self.called.read_text(encoding="utf-8").splitlines())

    def _logs(self, log_dir: Path | None = None) -> str:
        d = log_dir or self.home / "Library/Logs/jarvis_westudy_gdrive"
        return "".join(p.read_text(encoding="utf-8") for p in d.glob("archive_*.log"))

    def test_defaults_find_the_only_drive(self) -> None:
        drive = self._drive("user@example.com")
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self._called()
        self.assertEqual(got["self"], str(self.py))
        self.assertIn("westudy_forum_all.py --force --save-attachments --strict", got["args"])
        self.assertIn(f"--output-root {drive}/runs/archive --state-dir {drive}/state", got["args"])
        self.assertEqual(got["headless"], "1")
        self.assertTrue((drive / "runs/archive").is_dir())
        self.assertIs(self._state()["last_ok"], True)
        # ログにアカウントとパスワードを残さない
        self.assertNotIn("user@example.com", self._logs())
        self.assertNotIn("dummy-pass", self._logs() + r.stdout + r.stderr)

    def test_account_picks_the_drive(self) -> None:
        self._drive("a@example.com")
        want = self._drive("b@example.com")
        self._private_env("GMAIL_ADMIN_EMAIL=b@example.com\n")
        self.assertEqual(self._run().returncode, 0)
        self.assertIn(f"--output-root {want}/runs/archive", self._called()["args"])

    def test_archive_account_wins_over_admin_email(self) -> None:
        want = self._drive("a@example.com")
        self._drive("b@example.com")
        self._private_env("GMAIL_ADMIN_EMAIL=b@example.com\nWESTUDY_ARCHIVE_GDRIVE_ACCOUNT=a@example.com\n")
        self.assertEqual(self._run().returncode, 0)
        self.assertIn(f"--output-root {want}/runs/archive", self._called()["args"])

    def test_two_drives_without_account_stops(self) -> None:
        drives = [self._drive("a@example.com"), self._drive("b@example.com")]
        r = self._run()
        self.assertEqual(r.returncode, 2)
        self.assertIn("2 つの Drive", r.stderr)
        self.assertFalse(self.called.exists())
        self.assertIs(self._state()["last_ok"], False)
        for d in drives:
            self.assertEqual(list(d.iterdir()), [])

    def test_unmounted_drive_is_reported_and_not_created(self) -> None:
        r = self._run(GMAIL_ADMIN_EMAIL="a@example.com")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Drive 未マウント", self._logs())
        self.assertNotIn("a@example.com", self._logs() + r.stderr)
        self.assertEqual(self._state()["last_error"], "exit=2")
        self.assertFalse((self.home / "Library/CloudStorage").exists())

    def test_settings_from_private_env(self) -> None:
        archive = self.home / "my archive"
        archive.mkdir()
        py = self._python(self.td / "other/python")
        self._private_env(
            'echo leaked-by-source\nUNSET_REF="$NOT_DEFINED"\nDUMMY_SECRET_KEY=dummy-secret\n'
            f'WESTUDY_ARCHIVE_DIR="~/my archive"\nWESTUDY_ARCHIVE_PYTHON={py}\n'
            f"WESTUDY_ARCHIVE_LOG_DIR={self.td}/logs\n"
        )
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self._called()
        self.assertEqual(got["self"], str(py))
        self.assertIn(f"--output-root {archive}/runs/archive", got["args"])
        # 使わない秘密は子プロセスへ渡さず、読込時の出力も出さない
        self.assertEqual(got["secret"], "none")
        out = r.stdout + r.stderr + self._logs(self.td / "logs")
        self.assertIn("# end exit=0", out)
        self.assertNotIn("leaked-by-source", out)
        self.assertNotIn("dummy-secret", out)

    def test_environment_wins_over_private_env(self) -> None:
        archive = self.td / "from-env"
        archive.mkdir()
        self._private_env("WESTUDY_ARCHIVE_DIR=/nonexistent\n")
        self.assertEqual(self._run(WESTUDY_ARCHIVE_DIR=str(archive)).returncode, 0)
        self.assertIn(f"--output-root {archive}/runs/archive", self._called()["args"])

    def test_broken_private_env_is_reported(self) -> None:
        self._drive("user@example.com")
        self._private_env("exit 3\n")
        r = self._run("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("最後まで読めない", r.stdout)

    def test_disable_in_private_env(self) -> None:
        self._drive("user@example.com")
        self._private_env("JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE=1\n")
        self.assertEqual(self._run().returncode, 0)
        self.assertFalse(self.called.exists())
        self.assertIn("skip disabled", self._logs())

    def test_headless_is_not_inherited(self) -> None:
        self._drive("user@example.com")
        cred = self.td / "westudy.env"
        cred.write_text("WESTUDY_USER=file-user\nWESTUDY_PASS=p\nHEADLESS=0\n", encoding="utf-8")
        self.assertEqual(self._run(HEADLESS="0", WESTUDY_ENV_FILE=str(cred)).returncode, 0)
        got = self._called()
        self.assertEqual(got["headless"], "1")
        self.assertEqual(got["user"], "file-user")

    def test_headless_can_be_turned_off(self) -> None:
        self._drive("user@example.com")
        self.assertEqual(self._run(WESTUDY_ARCHIVE_HEADLESS="0").returncode, 0)
        self.assertEqual(self._called()["headless"], "0")

    def test_dry_run_writes_nothing(self) -> None:
        drive = self._drive("user@example.com")
        r = self._run("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("GoogleDrive-…", r.stdout)
        self.assertNotIn("user@example.com", r.stdout)
        self.assertFalse(self.called.exists())
        self.assertEqual(list(drive.iterdir()), [])
        self.assertFalse((self.repo / ".jarvis_state").exists())
        self.assertFalse((self.home / "Library/Logs").exists())

    def test_dry_run_fails_without_drive_or_python(self) -> None:
        self.assertEqual(self._run("--dry-run").returncode, 2)
        self._drive("user@example.com")
        self.assertEqual(self._run("--dry-run", WESTUDY_ARCHIVE_PYTHON="/nonexistent").returncode, 2)

    def test_unknown_argument(self) -> None:
        self.assertEqual(self._run("--nope").returncode, 64)


class ArchiveRunnerSourceTest(unittest.TestCase):
    def test_no_personal_values(self) -> None:
        for path in (REPO / RUNNER_REL, EXAMPLE):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/Users/", text)
            mails = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text)) - {"user@example.com"}
            self.assertEqual(mails, set(), path.name)

    def test_example_covers_every_setting(self) -> None:
        text = (REPO / RUNNER_REL).read_text(encoding="utf-8")
        keys = re.search(r"SETTING_KEYS=\((.*?)\)", text, re.S).group(1).split()
        example = EXAMPLE.read_text(encoding="utf-8")
        for key in keys + ["JARVIS_PRIVATE_ENV_FILE"]:
            self.assertIn(key, example)


if __name__ == "__main__":
    unittest.main()
