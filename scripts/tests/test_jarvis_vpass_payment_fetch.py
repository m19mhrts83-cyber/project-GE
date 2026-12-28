"""jarvis_vpass_payment_fetch.py のテスト（実サイトへつながない。値・金額・カード名は架空）。

BrowserTests は Playwright の Chromium がある環境だけで動く。画面なしで起動し、
全ての通信を偽の画面で返すので、外へは出ない。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_vpass_payment_fetch as v  # noqa: E402

try:
    from playwright.sync_api import sync_playwright as real_playwright
except ImportError:
    real_playwright = None

FAKE_LOGIN = {"VPASS_ID": "dummy-id", "VPASS_PASSWORD": "dummy-pw"}
TODAY = date(2030, 5, 10)


def settings(**values):
    """非公開 env を読まず、渡した値だけを設定として見せる。"""
    return mock.patch.object(v, "personal_value", side_effect=lambda k: values.get(k, ""))


def quiet(fn, *args, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*args, **kw)
    return rc, out.getvalue(), err.getvalue()


class SettingTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        self.assertNotRegex(Path(v.__file__).read_text(encoding="utf-8"), r"/(?:Users|home)/")

    def test_defaults(self):
        env = {k: x for k, x in os.environ.items() if k != "JARVIS_STATE_DIR"}
        with settings(), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(v._profile_dir(), Path.home() / ".jarvis_state/chrome_vpass_payment")
            self.assertEqual(v._shot_dir(), v.REPO / ".jarvis_state/vpass_payment_fetch")
            self.assertEqual(v._card_hints(), v.DEFAULT_CARD_HINTS)
            self.assertFalse(v._headless_setting())

    def test_overrides(self):
        with settings(VPASS_PAYMENT_PROFILE_DIR="~/prof", VPASS_PAYMENT_CARD_HINTS=" カードA , ,CARD A",
                      VPASS_PAYMENT_HEADLESS="True"), \
                mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": "/x/state"}):
            self.assertEqual(v._profile_dir(), Path.home() / "prof")
            self.assertEqual(v._shot_dir(), Path("/x/state/vpass_payment_fetch"))
            self.assertEqual(v._card_hints(), ("カードA", "CARD A"))
            self.assertTrue(v._headless_setting())


class ParseTests(unittest.TestCase):
    def parse(self, text):
        r = v.parse_payment_from_text(text, TODAY)
        return r["amount_jpy"], r["due_date"], r["amount_confirmed"]

    def test_mypage_heading_beats_as_of_date(self):
        text = "2030年5月9日現在\n5月26日お支払い金額（{}）\n12,345 円"
        self.assertEqual(self.parse(text.format("未確定")), (12345, "2030-05-26", False))
        self.assertEqual(self.parse(text.format("確定")), (12345, "2030-05-26", True))

    def test_past_month_day_is_next_year(self):
        self.assertEqual(self.parse("1月26日お支払い金額（確定）12,345円")[1], "2031-01-26")
        # 7日以内に過ぎた日付は今年のまま
        self.assertEqual(self.parse("5月4日お支払い金額（確定）12,345円")[1], "2030-05-04")

    def test_payment_page_labels(self):
        self.assertEqual(self.parse("お支払金額 23,456円\nお支払い日 2030/06/26"), (23456, "2030-06-26", None))
        self.assertEqual(self.parse("請求金額\xa034,567円 引落日 6月26日（水）"), (34567, "2030-06-26", None))

    def test_nothing_to_read(self):
        self.assertEqual(self.parse("メンテナンス中です"), (None, None, None))
        self.assertIsNone(v._parse_due("13月40日", TODAY))


class MainTests(unittest.TestCase):
    OK = {"ok": True, "amount_jpy": 12345, "due_date": "2030-05-26", "source": "vpass_web"}

    def test_dry_run_opens_nothing_and_hides_values(self):
        with settings(), mock.patch.object(v, "load_env", return_value=dict(FAKE_LOGIN)), \
                mock.patch.object(v, "start_cdp_chrome") as chrome, \
                mock.patch.object(v, "fetch_olive_payment") as fetch:
            rc, out, _ = quiet(v.main, ["--dry-run"])
        self.assertEqual(rc, 0)
        chrome.assert_not_called()
        fetch.assert_not_called()
        self.assertIn("VPASS_ID: 設定あり", out)
        self.assertNotIn("dummy", out)

    def test_missing_login_does_not_start_chrome(self):
        with settings(), mock.patch.object(v, "load_env", return_value={}), \
                mock.patch.object(v, "start_cdp_chrome") as chrome:
            rc, out, _ = quiet(v.main, [])
        self.assertEqual(rc, 1)
        self.assertIn("未設定", out)
        chrome.assert_not_called()

    def test_json_stdout_is_only_json(self):
        def fetch(**_):
            print("📎 Chrome 起動の案内")
            return dict(self.OK)

        with mock.patch.object(v, "fetch_olive_payment", side_effect=fetch):
            rc, out, err = quiet(v.main, ["--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), self.OK)
        self.assertIn("起動の案内", err)

    def test_headless_and_headed_are_exclusive(self):
        with mock.patch.object(v, "fetch_olive_payment") as fetch, self.assertRaises(SystemExit):
            quiet(v.main, ["--headless", "--headed"])
        fetch.assert_not_called()


def chromium_ready() -> bool:
    if real_playwright is None:
        return False
    try:
        with real_playwright() as pw:
            return Path(pw.chromium.executable_path).exists()
    except Exception:
        return False


@unittest.skipUnless(chromium_ready(), "Playwright の Chromium が無い")
class BrowserTests(unittest.TestCase):
    """偽の画面を、画面なしの Chromium で最後まで通す。"""

    FORM = ("<form action='/after' method='post'><input name='userid'><input name='password' type='password'>"
            "<input type='submit' value='ログイン'></form>")
    AMOUNT = "ログアウト 5月26日お支払い金額（確定） 12,345円"

    def flow(self, pages: dict[str, str], conf=None, **kw):
        """(結果, 出力, 送られた中身, start_cdp_chrome の引数) を返す。pages は URL の一部 → 本文。"""
        posted: list[str] = []

        def answer(route):
            req = route.request
            if req.method == "POST":
                posted.append(req.post_data or "")
            body = next((b for part, b in pages.items() if part in req.url), "ログアウト")
            return route.fulfill(content_type="text/html; charset=utf-8", body=f"<body>{body}</body>")

        @contextmanager
        def fake_playwright():
            with real_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                browser.new_context().route("**/*", answer)
                fake = mock.Mock()
                fake.chromium.connect_over_cdp.return_value = browser
                try:
                    yield fake
                finally:
                    browser.close()

        with tempfile.TemporaryDirectory() as t, settings(**(conf or {})), \
                mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": t}), \
                mock.patch.object(v, "load_env", return_value=dict(FAKE_LOGIN)), \
                mock.patch.object(v, "start_cdp_chrome") as chrome, \
                mock.patch.object(v, "stop_cdp_chrome") as stop, \
                mock.patch.object(v.time, "sleep"), \
                mock.patch("playwright.sync_api.sync_playwright", fake_playwright):
            r, out, err = quiet(v.fetch_olive_payment, **kw)
            self.assertTrue(list(Path(t).glob("vpass_payment_fetch/*.png")))
        stop.assert_called_once()
        self.assertNotIn("dummy", out + err + json.dumps(r))
        return r, out + err, posted, chrome.call_args

    def test_login_and_read_mypage(self):
        r, _, posted, call = self.flow({"force_login": self.FORM, "mypage": self.AMOUNT}, headless=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["amount_jpy"], r["due_date"][4:]), (12345, "-05-26"))
        self.assertEqual(posted, ["userid=dummy-id&password=dummy-pw"])
        self.assertTrue(call.kwargs["headless"])

    def test_screen_setting(self):
        on = {"VPASS_PAYMENT_HEADLESS": "1"}
        for conf, kw, want in (({}, {}, False), (on, {}, True), (on, {"headed": True}, False)):
            call = self.flow({"mypage": self.AMOUNT}, conf, **kw)[3]
            self.assertIs(call.kwargs["headless"], want, (conf, kw))

    def test_selects_configured_card(self):
        login = ("ログアウト ログインするカードを選択 <form action='/after' method='post'><select name='c'>"
                 "<option value='b'>カードB</option><option value='a'>カードA</option></select>"
                 "<button>次へ進む</button></form>")
        _, _, posted, _ = self.flow({"force_login": login, "mypage": self.AMOUNT},
                                    {"VPASS_PAYMENT_CARD_HINTS": "カードA"})
        self.assertEqual(posted, ["c=a"])

    def test_falls_back_to_payment_page(self):
        r = self.flow({"seikyu": "お支払金額 23,456円 お支払い日 2030/06/26"})[0]
        self.assertEqual((r["ok"], r["amount_jpy"], r["due_date"]), (True, 23456, "2030-06-26"))

    def test_extra_auth_is_named_in_error(self):
        r = self.flow({"force_login": "ログアウト ワンタイムパスワードを入力"})[0]
        self.assertFalse(r["ok"])
        self.assertIn("追加認証", r["error"])

    def test_otp_word_alone_does_not_stop_a_good_read(self):
        r = self.flow({"force_login": "ログアウト ワンタイムパスワードのご案内", "mypage": self.AMOUNT})[0]
        self.assertTrue(r["ok"])
        self.assertNotIn("error", r)

    def test_busy_site_is_an_error(self):
        r = self.flow({"force_login": "アクセス集中"})[0]
        self.assertFalse(r["ok"])
        self.assertIn("アクセス集中", r["error"])


if __name__ == "__main__":
    unittest.main()
