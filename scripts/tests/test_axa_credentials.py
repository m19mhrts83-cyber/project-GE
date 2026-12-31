# -*- coding: utf-8 -*-
"""MyAXA 認証の読み方（1Password 保管庫のみ）。op・security は偽物。AXA サイトにも 1Password にも触れない。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_axa_credentials as cred  # noqa: E402

# 値はテスト用のダミー（本物ではない）
FAKE_TOKEN = "ops_dummy_token_xyz"
FAKE_USER = "dummy-user-id"
FAKE_PASS = "dummy-pass-word"


def _cp(rc: int = 0, out: str = "") -> "subprocess.CompletedProcess[str]":
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=out, stderr="")


class _Runner:
    def __init__(self, *, token_rc=0, op_rc=0, user=FAKE_USER, password=FAKE_PASS, raises=None):
        self.calls: list[tuple[list[str], dict]] = []
        self.token_rc, self.op_rc, self.user, self.password, self.raises = token_rc, op_rc, user, password, raises

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.raises:
            raise self.raises
        if argv[0].endswith("security"):
            return _cp(self.token_rc, FAKE_TOKEN + "\n" if self.token_rc == 0 else "")
        assert argv[1] == "read"
        if argv[-1].endswith("/username"):
            return _cp(self.op_rc, self.user)
        if argv[-1].endswith("/password"):
            return _cp(self.op_rc, self.password)
        return _cp(1)


class ReadAxaCredentialsTest(unittest.TestCase):
    def test_reads_both_fields_by_vault_id_with_read_only_account(self) -> None:
        r = _Runner()
        self.assertEqual(cred.read_axa_credentials(runner=r, op_bin="op"), (FAKE_USER, FAKE_PASS))
        sec = r.calls[0][0]
        self.assertIn("op-sa-jarvis-agents", sec)  # 読み取り専用の鍵（-rw ではない）
        self.assertNotIn("op-sa-jarvis-agents-rw", sec)
        refs = [c[0][-1] for c in r.calls[1:]]
        self.assertEqual(
            refs,
            [
                "op://umwcjvehjykpr3ibzwk5a6ueuq/myweb.axa.co.jp/username",
                "op://umwcjvehjykpr3ibzwk5a6ueuq/myweb.axa.co.jp/password",
            ],
        )
        # トークンは op の環境変数だけ。argv には載せない
        for argv, kw in r.calls[1:]:
            self.assertEqual(kw["env"]["OP_SERVICE_ACCOUNT_TOKEN"], FAKE_TOKEN)
            self.assertNotIn(FAKE_TOKEN, " ".join(argv))

    def test_env_values_are_never_used(self) -> None:
        env = {"AXA_MYAXA_ID": "env-id", "AXA_MYAXA_PASSWORD": "env-pw"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(cred.read_axa_credentials(runner=_Runner(), op_bin="op"), (FAKE_USER, FAKE_PASS))

    def _assert_vault_failed(self, runner) -> None:
        env = {"AXA_MYAXA_ID": "env-id", "AXA_MYAXA_PASSWORD": "env-pw"}  # .env があってもフォールバックしない
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(cred.VaultReadFailed) as cm:
                cred.read_axa_credentials(runner=runner, op_bin="op")
        self.assertEqual(str(cm.exception), "vault_read_failed")
        for secret in (FAKE_TOKEN, FAKE_USER, FAKE_PASS, "env-id", "env-pw"):
            self.assertNotIn(secret, repr(cm.exception))

    def test_token_missing(self) -> None:
        self._assert_vault_failed(_Runner(token_rc=44))

    def test_op_fails(self) -> None:
        self._assert_vault_failed(_Runner(op_rc=1))

    def test_empty_value(self) -> None:
        self._assert_vault_failed(_Runner(password=""))

    def test_op_binary_missing_does_not_leak(self) -> None:
        self._assert_vault_failed(_Runner(raises=FileNotFoundError(f"op {FAKE_TOKEN}")))


try:
    import jarvis_axa_balance as axa
except ImportError:  # playwright が無い環境
    axa = None


@unittest.skipIf(axa is None, "playwright が無い環境")
class AxaBalanceUsesVaultTest(unittest.TestCase):
    def test_vault_failure_stops_before_browser(self) -> None:
        with mock.patch.object(axa, "read_axa_credentials", side_effect=cred.VaultReadFailed()), \
             mock.patch.object(axa, "_fetch_axa_balance") as fetch:
            with self.assertRaises(cred.VaultReadFailed):
                axa.fetch_axa_balance(headless=True, timeout_ms=1000, save_debug=False)
            fetch.assert_not_called()

    def test_exception_message_is_redacted(self) -> None:
        boom = RuntimeError(f"fill({FAKE_USER}) then fill({FAKE_PASS}) failed")
        with mock.patch.object(axa, "read_axa_credentials", return_value=(FAKE_USER, FAKE_PASS)), \
             mock.patch.object(axa, "_fetch_axa_balance", side_effect=boom):
            with self.assertRaises(RuntimeError) as cm:
                axa.fetch_axa_balance(headless=True, timeout_ms=1000, save_debug=False)
        self.assertNotIn(FAKE_USER, str(cm.exception))
        self.assertNotIn(FAKE_PASS, str(cm.exception))

    def test_main_json_reports_vault_read_failed(self) -> None:
        import contextlib
        import io

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(axa, "fetch_axa_balance", side_effect=cred.VaultReadFailed()), \
             mock.patch.object(sys, "argv", ["x", "--json"]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = axa.main()
        self.assertEqual(rc, 1)
        self.assertEqual(out.getvalue().strip(), '{"status": "error", "reason": "vault_read_failed"}')
        self.assertIn("vault_read_failed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
