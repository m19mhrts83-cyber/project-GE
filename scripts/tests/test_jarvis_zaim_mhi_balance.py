"""jarvis_zaim_mhi_balance.py のテスト（ネット・画面・ログインなし）。

ブラウザと zaim_budget_apply は必ず偽物に差し替える。口座名と金額はすべて架空。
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
import jarvis_zaim_mhi_balance as mod  # noqa: E402

KEYS = ("ZAIM_MHI_ACCOUNT_MATCH", "ZAIM_MHI_LABEL")
HOME = "\n".join(["現在 の残高", "¥999,999", "持株会X", "¥12,345", "銀行Y", "¥6,789", "財布Z", "¥500"])
ACCOUNTS = "\n".join(["持株会X", "銀行Y"])


class Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in KEYS:
            os.environ.pop(key, None)

    def run_main(self, *argv: str, **scrape):
        """戻り値は (終了コード, 標準出力, 標準エラー)。scrape は偽物にする。"""
        scrape = scrape or {"return_value": (mod.parse_accounts_from_text(HOME), "")}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(mod, "scrape", **scrape) as self.scrape, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mod.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class SettingTests(Base):
    def test_match_order_is_arg_env_default(self):
        default = mod.DEFAULT_MATCH.split(",")
        self.assertEqual(mod.match_needles(), default)
        os.environ["ZAIM_MHI_ACCOUNT_MATCH"] = "  "
        self.assertEqual(mod.match_needles(), default)
        os.environ["ZAIM_MHI_ACCOUNT_MATCH"] = " 口座A , ,口座B "
        self.assertEqual(mod.match_needles(), ["口座A", "口座B"])
        self.assertEqual(mod.match_needles("口座C"), ["口座C"])

    def test_label_order_is_label_match_env_default(self):
        self.assertEqual(mod.resolve_label(), "持株")
        os.environ["ZAIM_MHI_LABEL"] = "呼び名E"
        self.assertEqual(mod.resolve_label(), "呼び名E")
        self.assertEqual(mod.resolve_label(match="口座A,口座B"), "口座A")
        self.assertEqual(mod.resolve_label("呼び名L", "口座A"), "呼び名L")

    def test_no_home_path_in_code(self):
        self.assertNotIn("/Users/", Path(mod.__file__).read_text(encoding="utf-8"))


class ParseTests(Base):
    def test_name_then_balance(self):
        rows = {r["name"]: r["value_jpy"] for r in mod.parse_accounts_from_text(HOME)}
        # 見出しは口座にしない。少額は既定では拾わない
        self.assertEqual(rows, {"持株会X": 12345, "銀行Y": 6789})

    def test_same_name_keeps_the_larger(self):
        rows = mod.parse_accounts_from_text("口座A\n¥2,000\n口座A\n￥3,000")
        self.assertEqual(rows, [{"name": "口座A", "value_jpy": 3000}])

    def test_empty_screen(self):
        self.assertEqual(mod.parse_accounts_from_text(""), [])

    def test_pick_the_largest_hit(self):
        rows = [{"name": n, "value_jpy": v} for n, v in (("持株会X", 1000), ("持株会W", 2000), ("銀行Y", 9000))]
        self.assertEqual(mod.pick_mhi(rows, ["持株"])["name"], "持株会W")
        self.assertIsNone(mod.pick_mhi(rows, ["口座Q"]))


class MainTests(Base):
    def test_value_as_json_without_screen(self):
        for argv in ((), ("--json",), ("--json", "--list")):
            with self.subTest(argv=argv):
                code, out, _ = self.run_main(*argv)
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(out), {
                    "status": "ok", "value_jpy": 12345, "account": "持株会X",
                    "note": "Zaim 持株会X 12,345円", "source": "zaim",
                })
                self.scrape.assert_called_once_with(headless=True)

    def test_screen_is_shown_only_when_asked(self):
        self.run_main("--headed")
        self.scrape.assert_called_once_with(headless=False)

    def test_list_prints_accounts(self):
        self.assertIn("- 銀行Y: 6,789円", self.run_main("--list")[1])

    def test_missing_account(self):
        os.environ["ZAIM_MHI_ACCOUNT_MATCH"] = "口座Q"
        os.environ["ZAIM_MHI_LABEL"] = "呼び名E"
        code, out, _ = self.run_main("--json")
        self.assertEqual(code, 2)
        self.assertIn("呼び名E", json.loads(out)["reason"])
        self.assertNotIn("12345", out)

    def test_failure_goes_to_stderr(self):
        code, out, err = self.run_main("--json", side_effect=RuntimeError("ログインできません"))
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(json.loads(err)["reason"], "ログインできません")

    def test_progress_is_kept_out_of_stdout(self):
        def noisy(headless):
            print("途中経過")
            return mod.parse_accounts_from_text(HOME), ""

        _, out, err = self.run_main("--json", side_effect=noisy)
        self.assertEqual(json.loads(out)["value_jpy"], 12345)
        self.assertIn("途中経過", err)

    def test_dry_run_and_help_do_not_open_zaim(self):
        code, out, _ = self.run_main("--dry-run", "--match", "口座A")
        plan = json.loads(out)
        self.assertEqual((code, plan["match"], plan["label"], plan["headless"]), (0, ["口座A"], "口座A", True))
        self.scrape.assert_not_called()
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--help")
        self.assertEqual(cm.exception.code, 0)


class ScrapeTests(Base):
    def test_reads_every_page_headless_with_the_shared_login(self):
        page = mock.Mock()
        page.inner_text.side_effect = [HOME, ACCOUNTS]
        browser, ctx = mock.Mock(), mock.Mock()
        zaim = types.ModuleType("zaim_budget_apply")
        zaim.STORAGE_STATE = Path("state.json")
        zaim.DEFAULT_LOGIN_EMAIL = zaim.DEFAULT_LOGIN_PASSWORD = zaim.DEFAULT_GOOGLE_EMAIL = "dummy"
        zaim.open_browser_context = mock.Mock(return_value=(browser, ctx, None))
        zaim.get_work_page = mock.Mock(return_value=page)
        zaim.ensure_logged_in = mock.Mock()
        zaim.save_storage_state = mock.Mock()
        sync_api = types.ModuleType("playwright.sync_api")
        sync_api.sync_playwright = mock.MagicMock()
        fakes = {"zaim_budget_apply": zaim, "playwright": types.ModuleType("playwright"), "playwright.sync_api": sync_api}
        with mock.patch.dict(sys.modules, fakes):
            rows, _ = mod.scrape(headless=True)

        self.assertEqual({r["name"]: r["value_jpy"] for r in rows}, {"持株会X": 12345, "銀行Y": 6789})
        self.assertEqual([c.args[0] for c in page.goto.call_args_list], list(mod.ACCOUNT_URLS))
        self.assertTrue(zaim.open_browser_context.call_args.kwargs["headless"])
        self.assertFalse(zaim.ensure_logged_in.call_args.kwargs["manual"])
        zaim.save_storage_state.assert_called_once_with(ctx)
        browser.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
