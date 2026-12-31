"""launchd/comm_hub_backup_runner_op.sh（1Password 版）のテスト。

1Password・キーチェーン・台帳・Slack には触れない。偽の op・security・Python と一時フォルダで動かす。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "comm_hub_backup_runner_op.sh"
OP_REFS = REPO / "config" / "op" / "comm_hub_backup.env"
ZSH = shutil.which("zsh") or "/bin/zsh"
TOKEN = "dummy-sa-token"
STALE = "stale-value-in-dotenv"
FROM_OP = "value-from-fake-op"
REF = "op://vault/ITEM/password"


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class OpRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.logs = self.d / "logs"
        self.calls = self.d / "calls.log"
        self.env_file = self.d / "private.env"
        self.env_file.write_text(f"MOVED_KEY={STALE}\nPLAIN_KEY=plain\n", encoding="utf-8")
        self.refs = self.d / "refs.env"
        self.refs.write_text(f"# 参照だけ\nMOVED_KEY={REF}\n", encoding="utf-8")
        # security: -w のときだけトークンを返す。FAKE_LOCKED はキーチェーンが閉じている状態
        self.security = self._script(
            "security",
            f'echo "security $*" >> "{self.calls}"\n'
            '[ -z "$FAKE_LOCKED" ] || exit 36\n'
            f'for a in "$@"; do [ "$a" != "-w" ] || echo "{TOKEN}"; done\n',
        )
        # op run --env-file=… -- コマンド…: 移したキーが .env の値のままなら 98
        self.op = self._script(
            "op",
            f'echo "op $1 $2" >> "{self.calls}"\n'
            '[ "$OP_SERVICE_ACCOUNT_TOKEN" = "$FAKE_WANT_TOKEN" ] || exit 97\n'
            '[ -z "${MOVED_KEY+x}" ] || exit 98\n'
            f'shift 3\nMOVED_KEY={FROM_OP}\nexport MOVED_KEY\nexec "$@"\n',
        )
        self.py = self._script(
            "python",
            f'echo "python token=${{OP_SERVICE_ACCOUNT_TOKEN:-none}} moved=$MOVED_KEY plain=$PLAIN_KEY $*" >> "{self.calls}"\n'
            'echo fake-output\nexit "${FAKE_RC:-0}"\n',
        )

    def _script(self, name: str, body: str) -> Path:
        p = self.d / f"fake_{name}"
        p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        p.chmod(0o755)
        return p

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        # 画面・ログイン環境に頼らないことも兼ねて、最小の環境変数だけで動かす（USER も渡さない）
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.d),
            "JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
            "JARVIS_PYTHON_MAC": str(self.py),
            "JARVIS_COMM_HUB_BACKUP_LOG_DIR": str(self.logs),
            "JARVIS_COMM_HUB_BACKUP_OP_ENV_FILE": str(self.refs),
            "OP_BIN": str(self.op),
            "SECURITY_BIN": str(self.security),
            "FAKE_WANT_TOKEN": TOKEN,
        }
        env.update(extra)
        p = subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True, timeout=60)
        for secret in (TOKEN, STALE, FROM_OP):
            self.assertNotIn(secret, p.stdout + p.stderr)
        return p

    def _calls(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def _log(self) -> str:
        files = list(self.logs.glob("backup_*.log"))
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_no_args_runs_through_op_and_logs(self):
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        security, op, python = self._calls()
        self.assertIn("-s op-sa-jarvis-agents -w", security)
        self.assertEqual(op, f"op run --env-file={self.refs}")
        # 鍵は op から、残りは .env から。トークンは Python へ渡さない。引数も付かない
        self.assertEqual(
            python, f"python token=none moved={FROM_OP} plain=plain {REPO}/scripts/jarvis_comm_hub_backup.py"
        )
        log = self._log()
        self.assertRegex(log, r"\A# start .* via=1password\n")
        self.assertTrue(log.endswith("# end exit=0\n"))
        self.assertNotIn(TOKEN, log)

    def test_failure_code_is_passed_through(self):
        self.assertEqual(self._run(FAKE_RC="4").returncode, 4)
        self.assertTrue(self._log().endswith("# end exit=4\n"))

    def test_missing_op_fails_and_is_logged(self):
        self.assertNotEqual(self._run(OP_BIN=str(self.d / "nope")).returncode, 0)
        self.assertNotIn("exit=0", self._log())
        self.assertFalse([c for c in self._calls() if c.startswith("python")])

    def test_locked_keychain_stops_with_3(self):
        for args in ((), ("--dry-run",)):
            p = self._run(*args, FAKE_LOCKED="1")
            self.assertEqual(p.returncode, 3)
            self.assertIn("op-sa-jarvis-agents", p.stderr)
        self.assertTrue(all(c.startswith("security") for c in self._calls()))

    def test_token_from_environment_skips_keychain(self):
        p = self._run(FAKE_LOCKED="1", OP_SERVICE_ACCOUNT_TOKEN="given", FAKE_WANT_TOKEN="given")
        self.assertEqual(p.returncode, 0)
        self.assertFalse([c for c in self._calls() if c.startswith("security")])

    def test_token_in_dotenv_is_ignored(self):
        with self.env_file.open("a", encoding="utf-8") as f:
            f.write("OP_SERVICE_ACCOUNT_TOKEN=wrong\n")
        self.assertEqual(self._run().returncode, 0)

    def test_dry_run_uses_op_but_writes_no_log(self):
        p = self._run("--dry-run")
        self.assertEqual((p.returncode, p.stdout), (0, "fake-output\n"))
        self.assertTrue(self._calls()[-1].endswith("jarvis_comm_hub_backup.py --dry-run"))
        self.assertFalse(self.logs.exists())
        self.assertEqual(self._run("--dry-run", FAKE_RC="1").returncode, 1)

    def test_check_never_calls_op_nor_reads_token(self):
        p = self._run("--check", JARVIS_COMM_HUB_BACKUP_KEYCHAIN_SERVICE="my-service")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        security, python = self._calls()
        self.assertTrue(security.endswith("-s my-service"))
        self.assertIn(f"moved={REF}", python)
        self.assertTrue(python.endswith("--check"))
        self.assertFalse(self.logs.exists())

    def test_check_reports_what_is_missing(self):
        nope = str(self.d / "nope")
        for extra, word in (
            ({"OP_BIN": nope}, "NG op コマンド"),
            ({"JARVIS_PYTHON_MAC": nope}, "NG Python"),
            ({"FAKE_LOCKED": "1"}, "NG トークン"),
        ):
            p = self._run("--check", **extra)
            self.assertEqual(p.returncode, 1)
            self.assertIn(word, p.stdout)

    def test_check_flags_non_reference_without_showing_it(self):
        self.refs.write_text("MOVED_KEY=raw-secret\n", encoding="utf-8")
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NG 参照ファイルの MOVED_KEY", p.stdout)
        self.assertNotIn("raw-secret", p.stdout + p.stderr)
        self.refs.write_text("# 空\n", encoding="utf-8")
        p = self._run("--check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("（0 件）", p.stdout)

    def test_broken_env_line_does_not_stop_nor_leak(self):
        with self.env_file.open("a", encoding="utf-8") as f:
            f.write("BROKEN=abc leaked-fragment\n")
        p = self._run()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertIn("読めない行がある", self._log())
        self.assertNotIn("leaked-fragment", self._log())

    def test_missing_files_and_bad_arguments_run_nothing(self):
        none = str(self.d / "none.env")
        for args, extra in (
            ((), {"JARVIS_PRIVATE_ENV_FILE": none}),
            ((), {"JARVIS_COMM_HUB_BACKUP_OP_ENV_FILE": none}),
            (("--chekc",), {}),
            (("--dry-run", "--apply"), {}),
        ):
            p = self._run(*args, **extra)
            self.assertEqual(p.returncode, 2)
            self.assertTrue(p.stderr)
        self.assertEqual(self._calls(), [])


class OpRunnerFileTests(unittest.TestCase):
    def test_no_hardcoded_home_path(self):
        self.assertNotIn("/Users/", RUNNER.read_text(encoding="utf-8"))

    def test_reference_file_has_only_references(self):
        lines = [s for s in OP_REFS.read_text(encoding="utf-8").splitlines() if s and not s.startswith("#")]
        self.assertTrue(lines)
        for s in lines:
            self.assertRegex(s, r"^[A-Z_][A-Z0-9_]*=op://[^/]+/[^/]+/[^/]+$")


if __name__ == "__main__":
    unittest.main()
