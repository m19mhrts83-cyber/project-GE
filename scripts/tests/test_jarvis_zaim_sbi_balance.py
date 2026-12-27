"""jarvis_zaim_sbi_balance.py のテスト（ネット・画面・ログイン・子プロセスなし）。

本体の画面読取 scrape と subprocess.call は必ず差し替える。口座名と金額はすべて架空。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_zaim_sbi_balance as mod  # noqa: E402

with mock.patch.dict(sys.modules, {"zaim_budget_apply": types.ModuleType("zaim_budget_apply")}):
    import jarvis_zaim_mhi_balance as body  # noqa: E402

KEYS = ("ZAIM_SBI_ACCOUNT_MATCH", "ZAIM_SBI_LABEL")
SCREEN = "\n".join(["SBI 証券", "¥12,345", "証券X", "¥6,789", "銀行Y", "¥99,999"])


class Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in KEYS:
            os.environ.pop(key, None)

    def run_main(self, *argv: str, rc: int = 0):
        """戻り値は (終了コード, 標準出力, 本体へ渡したコマンド か None)。"""
        out = io.StringIO()
        with mock.patch.object(mod.subprocess, "call", return_value=rc) as call, contextlib.redirect_stdout(out):
            code = mod.main(list(argv))
        self.call = call
        return code, out.getvalue(), call.call_args.args[0] if call.called else None


class CommandTests(Base):
    def test_default_command_is_unchanged(self):
        expected = [sys.executable, str(SCRIPTS / "jarvis_zaim_mhi_balance.py"),
                    "--json", "--match", "SBI 証券,SBI証券", "--label", "SBI証券"]
        for argv in ((), ("--json",)):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_main(*argv)[2], expected)
                self.assertEqual(self.call.call_args.kwargs["cwd"], str(SCRIPTS.parent))

    def test_match_order_is_arg_env_default(self):
        def match(*argv):
            cmd = self.run_main(*argv)[2]
            return cmd[cmd.index("--match") + 1]

        os.environ["ZAIM_SBI_ACCOUNT_MATCH"] = "  "
        self.assertEqual(match(), mod.DEFAULT_MATCH)
        os.environ["ZAIM_SBI_ACCOUNT_MATCH"] = " 証券X "
        self.assertEqual(match(), "証券X")
        self.assertEqual(match("--match", "証券Z"), "証券Z")

    def test_label_from_env(self):
        os.environ["ZAIM_SBI_LABEL"] = "証券X"
        cmd = self.run_main()[2]
        self.assertEqual(cmd[cmd.index("--label") + 1], "証券X")

    def test_screen_is_shown_only_when_asked(self):
        self.assertNotIn("--headed", self.run_main("--json")[2])
        self.assertIn("--headed", self.run_main("--headed")[2])

    def test_exit_code_is_passed_through(self):
        self.assertEqual(self.run_main(rc=2)[0], 2)

    def test_dry_run_and_help_do_not_start_the_browser(self):
        code, out, cmd = self.run_main("--dry-run")
        self.assertEqual((code, cmd), (0, None))
        self.assertIn("--match 'SBI 証券,SBI証券'", out)
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--help")
        self.assertEqual(cm.exception.code, 0)

    def test_no_home_path_in_code(self):
        self.assertNotIn("/Users/", Path(mod.__file__).read_text(encoding="utf-8"))


class WithBodyTests(Base):
    """組み立てた引数を本体の main にそのまま渡し、架空の画面の文から値を取り出す。"""

    def run_body(self, *argv: str):
        cmd = self.run_main(*argv)[2]
        out = io.StringIO()
        accounts = body.parse_accounts_from_text(SCREEN)
        with mock.patch.object(sys, "argv", cmd[1:]), mock.patch.object(
            body, "scrape", return_value=(accounts, "")
        ) as scrape, contextlib.redirect_stdout(out):
            code = body.main()
        self.scrape = scrape
        return code, out.getvalue()

    def test_value_is_picked(self):
        code, out = self.run_body("--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["status"], data["account"], data["value_jpy"]), ("ok", "SBI 証券", 12345))
        self.scrape.assert_called_once_with(headless=True)

    def test_env_changes_the_account(self):
        os.environ["ZAIM_SBI_ACCOUNT_MATCH"] = "証券X"
        self.assertEqual(json.loads(self.run_body()[1])["value_jpy"], 6789)

    def test_missing_account_is_reported(self):
        os.environ["ZAIM_SBI_LABEL"] = "証券Q"
        code, out = self.run_body("--match", "証券Q")
        self.assertEqual(code, 2)
        self.assertIn("証券Q", json.loads(out)["reason"])

    def test_list_prints_accounts(self):
        self.assertIn("- 銀行Y: 99,999円", self.run_body("--list")[1])
        # --json と併せた時は、読む側が困らないよう JSON 1行のまま
        self.assertEqual(json.loads(self.run_body("--list", "--json")[1])["value_jpy"], 12345)


if __name__ == "__main__":
    unittest.main()
