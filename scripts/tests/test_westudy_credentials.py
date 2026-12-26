# -*- coding: utf-8 -*-
"""WeStudy の認証の読み方（1Password → 従来の .env）。op とキーチェーンは偽物に差し替える。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HELPER = REPO / "scripts" / "westudy_credentials.sh"
REF_FILE = REPO / "config" / "op" / "westudy.env"
ZSH = shutil.which("zsh")

# 読めたかどうかは値の比較結果だけを出す（本番と同じく値は表示しない）
SCRIPT = r"""
set -euo pipefail
source "$1"; shift
rc=0
westudy_load_credentials "$@" || rc=1
print -rl -- "${westudy_cred_report[@]}"
print -r -- "rc=$rc"
print -r -- "got=${WESTUDY_USER:-none}/${WESTUDY_PASS:-none}"
print -r -- "token_exported=$(env | grep -c '^OP_SERVICE_ACCOUNT_TOKEN=' || true)"
"""


@unittest.skipUnless(ZSH, "zsh がない")
class WestudyCredentialsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.td, True)
        self.security = self._exe("security", "echo ops_dummy_token\n")
        self.op_missing = self._exe(
            "op_missing",
            'echo "[ERROR] could not read secret: \\"westudy.co.jp\\" isn\'t an item in the vault." >&2\nexit 1\n',
        )
        self.op_ok = self._exe(
            "op_ok",
            '[ "$OP_SERVICE_ACCOUNT_TOKEN" = ops_dummy_token ] || exit 9\n'
            'case "$3" in */username) printf op-user ;; */password) printf op-pass ;; *) exit 1 ;; esac\n',
        )

    def _exe(self, name: str, body: str) -> Path:
        path = self.td / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def _env_file(self, name: str, body: str) -> Path:
        path = self.td / name
        path.write_text(body, encoding="utf-8")
        return path

    def _run(self, op: Path, *env_files: Path, security: Path | None = None, extra: dict | None = None) -> str:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "TMPDIR": str(self.td),
            "USER": "tester",
            "OP_BIN": str(op),
            "SECURITY_BIN": str(security or self.security),
            **(extra or {}),
        }
        r = subprocess.run(
            [ZSH, "-f", "-c", SCRIPT, "zsh", str(HELPER), str(REF_FILE), *map(str, env_files)],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ops_dummy_token", r.stdout + r.stderr)
        return r.stdout

    def test_ref_file_points_to_agent_vault_login(self) -> None:
        text = REF_FILE.read_text(encoding="utf-8")
        base = "op://umwcjvehjykpr3ibzwk5a6ueuq/westudy.co.jp/"
        self.assertIn(f"WESTUDY_USER={base}username\n", text)
        self.assertIn(f"WESTUDY_PASS={base}password\n", text)

    def test_1password_wins_over_env_file(self) -> None:
        env_file = self._env_file("a.env", "WESTUDY_USER=file-user\nWESTUDY_PASS=file-pass\n")
        out = self._run(self.op_ok, env_file)
        self.assertIn("1Password から読んだ", out)
        self.assertIn("got=op-user/op-pass", out)
        self.assertIn("token_exported=0", out)

    def test_missing_item_falls_back_to_env_file(self) -> None:
        env_file = self._env_file("a.env", "WESTUDY_USER=file-user\nWESTUDY_PASS='file-pass'\n")
        out = self._run(self.op_missing, env_file)
        self.assertIn("1Password: 項目なし", out)
        self.assertIn(".env から読んだ", out)
        self.assertIn("got=file-user/file-pass", out)

    def test_env_file_with_unset_reference_does_not_abort(self) -> None:
        env_file = self._env_file("a.env", 'OTHER="$NOT_DEFINED"\nWESTUDY_USER=u\nWESTUDY_PASS=p\n')
        out = self._run(self.op_missing, env_file)
        self.assertIn("got=u/p", out)

    def test_second_env_file_is_tried(self) -> None:
        no_keys = self._env_file("a.env", "OTHER=1\n")
        has_keys = self._env_file("b.env", "WESTUDY_USER=u2\nWESTUDY_PASS=p2\n")
        out = self._run(self.op_missing, self.td / "none.env", no_keys, has_keys)
        self.assertIn("ファイルがない", out)
        self.assertIn("そろっていない", out)
        self.assertIn("got=u2/p2", out)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root は権限を無視する")
    def test_missing_item_and_unreadable_env_fails_with_places(self) -> None:
        denied = self._env_file("denied.env", "WESTUDY_USER=x\nWESTUDY_PASS=y\n")
        denied.chmod(0)
        no_keys = self._env_file("repo.env", "OTHER=1\n")
        out = self._run(self.op_missing, denied, no_keys)
        self.assertIn("1Password: 項目なし（op://", out)
        self.assertIn(f"権限で読めない（Permission denied）: {denied}", out)
        self.assertIn(f"そろっていない: {no_keys}", out)
        self.assertIn("どこからも読めない", out)
        self.assertIn("rc=1", out)
        self.assertIn("got=none/none", out)

    def test_no_keychain_token_falls_back(self) -> None:
        no_token = self._exe("security_none", "exit 44\n")
        env_file = self._env_file("a.env", "WESTUDY_USER=u\nWESTUDY_PASS=p\n")
        out = self._run(self.op_ok, env_file, security=no_token)
        self.assertIn("トークンをキーチェーンから読めない", out)
        self.assertIn("got=u/p", out)

    def test_inherited_environment_is_last_resort(self) -> None:
        half = self._env_file("a.env", "WESTUDY_USER=half\n")
        out = self._run(self.op_missing, half, extra={"WESTUDY_USER": "iu", "WESTUDY_PASS": "ip"})
        self.assertIn("すでに環境変数にある値を使う", out)
        self.assertIn("got=iu/ip", out)


@unittest.skipUnless(ZSH and Path("/usr/bin/caffeinate").exists(), "Mac の zsh と caffeinate が必要")
class ArchiveRunnerExitTest(unittest.TestCase):
    """取得が失敗した回を、成功として記録しない。"""

    def _run_runner(self, scraper_exit: int) -> tuple[int, dict]:
        td = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, td, True)
        repo, home = td / "repo", td / "home"
        for rel in (
            "launchd/westudy_gdrive_archive_runner.sh",
            "scripts/westudy_credentials.sh",
            "scripts/macos_materialize_dataless.py",
            "config/op/westudy.env",
        ):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, repo / rel)
        (home / "Library/CloudStorage/GoogleDrive-admin@livingsupport-matsu.co.jp/マイドライブ/215_神大家_WeStudyスクレイプ").mkdir(parents=True)  # public-ok: runner にある既存の Drive パス
        fake_py = home / "selenium_env/venv/bin/python"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_text(f"#!/bin/sh\nexit {scraper_exit}\n", encoding="utf-8")
        fake_py.chmod(0o755)
        bin_dir = td / "bin"
        bin_dir.mkdir()
        (bin_dir / "pgrep").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (bin_dir / "pgrep").chmod(0o755)
        r = subprocess.run(
            [ZSH, "-f", str(repo / "launchd/westudy_gdrive_archive_runner.sh")],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "HOME": str(home),
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "USER": "tester",
                "OP_BIN": str(td / "no-op"),
                "WESTUDY_USER": "u",
                "WESTUDY_PASS": "p",
            },
        )
        state = json.loads((repo / ".jarvis_state/westudy_gdrive_weekly.json").read_text(encoding="utf-8"))
        return r.returncode, state

    def test_scraper_failure_is_recorded(self) -> None:
        rc, state = self._run_runner(1)
        self.assertEqual(rc, 1)
        self.assertIs(state["last_ok"], False)
        self.assertEqual(state["last_error"], "exit=1")

    def test_scraper_success_is_recorded(self) -> None:
        rc, state = self._run_runner(0)
        self.assertEqual(rc, 0)
        self.assertIs(state["last_ok"], True)


class ArchiveRunnerCaffeinateTest(unittest.TestCase):
    """-u は画面を点けて数秒で消し、その時に headless Chrome が落ちる。"""

    def test_runner_does_not_wake_the_display(self) -> None:
        lines = (REPO / "launchd/westudy_gdrive_archive_runner.sh").read_text(encoding="utf-8").splitlines()
        calls = [ln.split() for ln in lines if "caffeinate " in ln and not ln.lstrip().startswith("#")]
        self.assertTrue(calls)
        for words in calls:
            flags = words[next(i for i, w in enumerate(words) if w.endswith("caffeinate")) + 1]
            self.assertNotIn("u", flags)
            self.assertNotIn("d", flags)


if __name__ == "__main__":
    unittest.main()
