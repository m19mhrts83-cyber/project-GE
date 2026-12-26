#!/usr/bin/env python3
"""403・画像認証の画面では、ログインを繰り返さず止まる。ブラウザは起動しない。"""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

PATH = (
    Path(__file__).resolve().parents[2]
    / "215_kamiooya/C1_cursor/finance/zaim_budget_sync/zaim_budget_apply.py"
)


def load():
    pw_sync = types.ModuleType("playwright.sync_api")
    pw_sync.Browser = pw_sync.BrowserContext = pw_sync.Page = object
    pw_sync.sync_playwright = None
    fakes = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": pw_sync}
    spec = importlib.util.spec_from_file_location("zaim_apply_blocked_test", PATH)
    mod = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, fakes):
        spec.loader.exec_module(mod)
    mod._screenshot_login = lambda page, name: None
    return mod


def page(body: str, *, password_boxes: int = 0):
    p = mock.Mock(url="https://id.kufu.jp/signin?challenge=dummy")
    p.inner_text.return_value = body
    p.title.return_value = ""
    p.locator.return_value.count.return_value = password_boxes
    return p


class BlockedTest(unittest.TestCase):
    def test_reason(self) -> None:
        m = load()
        self.assertEqual(m.blocked_reason(page("403 ERROR\nRequest blocked.")), "http_403")
        self.assertEqual(m.blocked_reason(page("画像認証を行ってください")), "captcha")
        self.assertIsNone(m.blocked_reason(page("画像認証について", password_boxes=1)))
        self.assertIsNone(m.blocked_reason(page("ログイン", password_boxes=1)))

    def test_login_stops_without_submitting(self) -> None:
        m = load()
        with mock.patch.object(m, "submit_email_login_once") as submit:
            with self.assertRaises(m.LoginBlocked) as cm:
                m.login_with_email_password(page("403 ERROR"), "dummy", "dummy")
        submit.assert_not_called()
        self.assertEqual(cm.exception.reason, "http_403")
        # CSV の runner が失敗の型を見分ける語を残し、URL の引数は出さない
        self.assertIn("ログイン完了を待ちましたが", str(cm.exception))
        self.assertNotIn("challenge", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
