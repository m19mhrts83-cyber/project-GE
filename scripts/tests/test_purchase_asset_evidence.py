"""scripts/jarvis_purchase_asset_evidence.py のテスト。

ブラウザ・金融機関・Supabase には触れない（取得器の子プロセスは差し替え、ログイン情報は読まない）。
パス・名前・金額はすべて架空のもの。
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_purchase_asset_evidence as cap  # noqa: E402

SRC = REPO / "scripts" / "jarvis_purchase_asset_evidence.py"


class ResolveLoansJsonTest(unittest.TestCase):
    def test_env_path_wins(self) -> None:
        got = cap.resolve_loans_json({cap.LOANS_JSON_ENV: "/tmp/example/loans.json",
                                      cap.ONEDRIVE_ROOT_ENV: "/tmp/other"}, home=Path("/home/example"))
        self.assertEqual(got, Path("/tmp/example/loans.json"))

    def test_onedrive_root_next(self) -> None:
        got = cap.resolve_loans_json({cap.ONEDRIVE_ROOT_ENV: "/tmp/od"}, home=Path("/home/example"))
        self.assertEqual(got, Path("/tmp/od") / "240_融資/loan_tracker_export/loans.json")

    def test_default_is_home_onedrive_same_as_before(self) -> None:
        # 従来の決め打ち（ホーム直下の OneDrive-個人用/240_融資/loan_tracker_export/loans.json）と同じ形
        got = cap.resolve_loans_json({}, home=Path("/home/example"))
        self.assertEqual(
            got,
            Path("/home/example/Library/CloudStorage/OneDrive-個人用/240_融資/loan_tracker_export/loans.json"),
        )

    def test_blank_env_is_ignored(self) -> None:
        got = cap.resolve_loans_json({cap.LOANS_JSON_ENV: "  ", cap.ONEDRIVE_ROOT_ENV: ""}, home=Path("/h"))
        self.assertEqual(got, Path("/h") / cap.ONEDRIVE_REL_DEFAULT / cap.LOANS_JSON_REL)


class ResolveOutAndHeadlessTest(unittest.TestCase):
    def test_out_default_same_as_before(self) -> None:
        got = cap.resolve_out_default({}, home=Path("/home/example"))
        self.assertEqual(got, Path("/home/example/Library/Logs/jarvis_portfolio/asset618-capture/latest"))

    def test_out_env(self) -> None:
        self.assertEqual(cap.resolve_out_default({cap.OUT_ENV: "/tmp/x"}), Path("/tmp/x"))

    def test_headless_default_off(self) -> None:
        self.assertFalse(cap.resolve_headless(False, {}))

    def test_headless_flag_or_env(self) -> None:
        self.assertTrue(cap.resolve_headless(True, {}))
        for v in ("1", "true", "YES", "on"):
            self.assertTrue(cap.resolve_headless(False, {cap.HEADLESS_ENV: v}), v)
        for v in ("", "0", "false", "no"):
            self.assertFalse(cap.resolve_headless(False, {cap.HEADLESS_ENV: v}), v)


class ParserTest(unittest.TestCase):
    def test_defaults_resolved_later(self) -> None:
        args = cap.build_parser().parse_args([])
        self.assertIsNone(args.out)
        self.assertIsNone(args.loans_json)
        self.assertFalse(args.headless)
        self.assertEqual(args.only, "all")
        self.assertEqual(args.executor, "codex")

    def test_headless_flag(self) -> None:
        self.assertTrue(cap.build_parser().parse_args(["--headless"]).headless)

    def test_unknown_target_blocked_before_env_or_network(self) -> None:
        with mock.patch.object(sys, "argv", ["x", "--only", "nope"]), \
                mock.patch("jarvis_portfolio_weekly.load_private_env") as load_env, \
                redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cap.main(), 2)
        load_env.assert_not_called()
        self.assertIn("unknown_or_empty_target_scope", err.getvalue())


class CollectorArgvTest(unittest.TestCase):
    def test_default_no_headless_flag(self) -> None:
        argv = cap.collector_argv(Path("/fake/collector.py"), ["--no-fetch-otp-gmail"], headless=False)
        self.assertEqual(argv, [sys.executable, "/fake/collector.py", "--save-debug", "--json",
                                "--no-fetch-otp-gmail"])

    def test_headless_adds_flag(self) -> None:
        argv = cap.collector_argv(Path("/fake/collector.py"), None, headless=True)
        self.assertEqual(argv[2:], ["--save-debug", "--json", "--headless"])

    def test_run_collector_uses_module_headless(self) -> None:
        done = SimpleNamespace(returncode=0, stdout='{"status":"ok","value_jpy":1}', stderr="")
        with mock.patch.object(cap, "HEADLESS", True), \
                mock.patch.object(cap.subprocess, "run", return_value=done) as run:
            self.assertEqual(cap._run_collector(Path("/fake/collector.py"))["value_jpy"], 1)
        self.assertIn("--headless", run.call_args.args[0])


class RenderLoanHtmlTest(unittest.TestCase):
    def test_table_and_total(self) -> None:
        data = {
            "updatedAt": "2000-01-01",
            "loans": [
                {"name": "物件A", "lender": "架空銀行", "borrower": "例 太郎", "balance": 1000000,
                 "monthlyPayment": 5000, "rate": "1.0%"},
                {"id": "L2", "balance": "250000"},
            ],
        }
        html = cap.render_loan_html(data, "loans.json", "2000-01-02")
        self.assertIn("<td>物件A</td><td>架空銀行</td><td>例 太郎</td>", html)
        self.assertIn("<td>L2</td>", html)
        self.assertIn("合計残高: 1,250,000 円", html)
        self.assertIn("件数: 2", html)
        self.assertIn("出力日: 2000-01-02", html)
        self.assertIn("（loans.json）", html)

    def test_empty(self) -> None:
        html = cap.render_loan_html({}, "loans.json", "2000-01-02")
        self.assertIn("合計残高: 0 円", html)


class CollectMainHeadlessTest(unittest.TestCase):
    def test_headless_and_loans_json_set_from_args(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            run = SimpleNamespace(allowed=[], data={"results": {}, "run_id": "r"}, persist=lambda: None)
            args = SimpleNamespace(out=d, loans_json=str(Path(d) / "loans.json"), only="all",
                                   executor="codex", headless=True)
            with mock.patch("jarvis_asset_618_runtime.current_metadata", return_value={}):
                with mock.patch("builtins.print"):
                    self.assertEqual(cap._collect_main(args, run), 0)
            self.assertTrue(cap.HEADLESS)
            self.assertEqual(cap.LOANS_JSON, Path(d) / "loans.json")
            self.assertTrue((Path(d) / "_提出用一覧.txt").is_file())
        cap.HEADLESS = False


class NoPersonalLiteralTest(unittest.TestCase):
    def test_no_home_literal_in_source(self) -> None:
        src = SRC.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("~/", src)
        self.assertNotIn("headless=False", src)


if __name__ == "__main__":
    unittest.main()


class FailureReasonTest(unittest.TestCase):
    """撮影失敗の理由が capture_failed だけにならず、安全なコードで残る（本文・秘密は載せない）。"""

    def test_codes(self) -> None:
        from jarvis_asset_618_runtime import Blocked
        self.assertEqual(cap.failure_reason(Blocked("fresh_debug_image_missing")),
                         "capture_failed:fresh_debug_image_missing")
        self.assertEqual(cap.failure_reason(KeyError("PAYPAY_PASSWORD")), "capture_failed:missing_env_credential")
        self.assertEqual(cap.failure_reason(RuntimeError("SBI証券が臨時メンテナンス中")), "capture_failed:site_maintenance")
        self.assertEqual(cap.failure_reason(RuntimeError("MyAXA がログインを拒否しました")), "capture_failed:login_rejected")
        self.assertEqual(cap.failure_reason(RuntimeError("MyAXA OTP 入力欄が表示されませんでした")),
                         "capture_failed:otp_not_completed")
        self.assertEqual(cap.failure_reason(TimeoutError("waiting for locator(secret-ish)")), "capture_failed:TimeoutError")

    def test_message_text_not_leaked(self) -> None:
        self.assertNotIn("secret", cap.failure_reason(ValueError("secret-value-123")))
        self.assertNotIn("PAYPAY", cap.failure_reason(KeyError("PAYPAY_PASSWORD")))

    def test_collector_site_stop_is_named(self) -> None:
        from jarvis_asset_618_runtime import Blocked
        proc = SimpleNamespace(returncode=1, stdout="", stderr="取得失敗: お客さまWEB がサービス停止中です")
        with mock.patch.object(cap.subprocess, "run", return_value=proc):
            with self.assertRaises(Blocked) as ctx:
                cap._run_collector(Path("/tmp/collector.py"))
        self.assertIn("site_maintenance", str(ctx.exception))
