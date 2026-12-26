"""jarvis_vpass_pp_cancel.py のテスト（実サイトへつながない。値・カード名は架空か商品名）。

BrowserTests は Playwright の Chromium がある環境だけで動く。画面なしで起動し、
全ての通信を偽の画面で返すので、外へは出ない。
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_vpass_pp_cancel as c  # noqa: E402

try:
    from playwright.sync_api import sync_playwright as real_playwright
except ImportError:
    real_playwright = None

FAKE_LOGIN = {"VPASS_ID": "dummy-id", "VPASS_PASSWORD": "dummy-pw"}
TARGET = "プラチナプリファード"
KEEP = "Olive フレキシブルペイ プラチナプリファード"


def settings(**values):
    """非公開 env を読まず、渡した値だけを設定として見せる。"""
    return mock.patch.object(c, "personal_value", side_effect=lambda k: values.get(k, ""))


def quiet(fn, *args, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*args, **kw)
    return rc, out.getvalue() + err.getvalue()


class SettingTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        self.assertNotRegex(Path(c.__file__).read_text(encoding="utf-8"), r"/(?:Users|home)/")

    def test_defaults(self):
        env = {k: v for k, v in os.environ.items() if k != "JARVIS_STATE_DIR"}
        with settings(), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(c._profile_dir(), Path.home() / ".jarvis_state/chrome_vpass_audit")
            self.assertEqual(c._shot_dir(), c.REPO / ".jarvis_state/vpass_pp_cancel")
            self.assertEqual(c._target_hints(), c.DEFAULT_TARGET_HINTS)
            self.assertEqual(c._keep_hints(), c.DEFAULT_KEEP_HINTS)

    def test_overrides(self):
        with settings(VPASS_CHROME_PROFILE_DIR="/x/prof", VPASS_CANCEL_TARGET_HINTS=" カードA , ,CARD A"), \
                mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": "/x/state"}):
            self.assertEqual(c._profile_dir(), Path("/x/prof"))
            self.assertEqual(c._shot_dir(), Path("/x/state/vpass_pp_cancel"))
            self.assertEqual(c._target_hints(), ("カードA", "CARDA"))


class CardTests(unittest.TestCase):
    def test_default_target(self):
        with settings():
            self.assertTrue(c._is_target_card("プラチナ　プリファード"))
            self.assertFalse(c._is_target_card(KEEP))
            self.assertFalse(c._is_target_card("カードB"))

    def test_keep_wins_over_target(self):
        with settings(VPASS_CANCEL_TARGET_HINTS="カード", VPASS_CANCEL_KEEP_HINTS="カードB"):
            self.assertTrue(c._is_target_card("カードA"))
            self.assertFalse(c._is_target_card("カードB"))

    def test_final_labels(self):
        for t in ("退会する", "同意して退会する", "申込む", "申し込む", "手続きを完了", "確定"):
            self.assertRegex(t, c.FINAL_LABEL)
        for t in ("次へ", "退会手続きへ", "内容を確認", "確認する"):
            self.assertNotRegex(t, c.FINAL_LABEL)


class MainTests(unittest.TestCase):
    def test_dry_run_opens_nothing_and_hides_values(self):
        with settings(), mock.patch.object(c, "load_env", return_value=dict(FAKE_LOGIN)), \
                mock.patch.object(c, "start_cdp_chrome") as chrome, mock.patch.object(c, "run") as run:
            rc, out = quiet(c.main, ["--dry-run", "--i-confirm-cancel"])
        self.assertEqual(rc, 0)
        chrome.assert_not_called()
        run.assert_not_called()
        self.assertIn("VPASS_ID: 設定あり", out)
        self.assertNotIn("dummy", out)

    def test_headless_cannot_confirm(self):
        for argv, conf in ((["--headless"], {}), ([], {"VPASS_CANCEL_HEADLESS": "1"})):
            with settings(**conf), mock.patch.object(c, "run") as run, self.assertRaises(SystemExit):
                quiet(c.main, [*argv, "--i-confirm-cancel"])
            run.assert_not_called()

    def test_default_is_headed_and_not_confirmed(self):
        with settings(), mock.patch.object(c, "run", return_value=0) as run:
            c.main([])
        run.assert_called_once_with(False, 300, c.CDP_PORT, False)

    def test_missing_login_does_not_start_chrome(self):
        with mock.patch.object(c, "load_env", return_value={}), \
                mock.patch.object(c, "start_cdp_chrome") as chrome:
            self.assertEqual(quiet(c.run, True, 0, 1)[0], 1)
        chrome.assert_not_called()

    def test_timeouts_return_1_and_other_errors_surface(self):
        pw_timeout = type("TimeoutError", (Exception,), {})  # playwright の時間切れと同じ名前
        for err in (pw_timeout("x"), RuntimeError("x")):
            with settings(), mock.patch.object(c, "run", side_effect=err):
                self.assertEqual(quiet(c.main, [])[0], 1)
        with settings(), mock.patch.object(c, "run", side_effect=ValueError("x")), self.assertRaises(ValueError):
            quiet(c.main, [])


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
    """偽の退会画面を、画面なしの Chromium で最後まで通す。"""

    def flow(self, first: str, confirm=False, headless=True, second="", login=False):
        """(終了コード, 出力, 開いた画面の名前, start_cdp_chrome の引数) を返す。"""
        visited: list[str] = []
        form = ("<form action='/first' method='post'><input name='userid'><input name='password' type='password'>"
                "<input type='submit' value='ログイン'></form>")
        pages = {"first": first, "second": second, "done": "お手続きが完了しました 受付番号 000"}

        def answer(route):
            name = route.request.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if name == "favicon.ico":
                return route.fulfill(status=404, body="")
            visited.append(name)
            body = pages.get(name, form if login else first)
            return route.fulfill(content_type="text/html; charset=utf-8", body=f"<body>ログアウト {body}</body>")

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

        with tempfile.TemporaryDirectory() as t, settings(), \
                mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": t}), \
                mock.patch.object(c, "load_env", return_value=dict(FAKE_LOGIN)), \
                mock.patch.object(c, "start_cdp_chrome") as chrome, \
                mock.patch.object(c.time, "sleep"), \
                mock.patch("playwright.sync_api.sync_playwright", fake_playwright):
            rc, out = quiet(c.run, confirm, 0, 1, headless)
            self.assertTrue(list(Path(t).glob("vpass_pp_cancel/*.png")))
        return rc, out, visited, chrome.call_args

    SELECT = f"<select><option>{KEEP}</option><option>{TARGET}</option></select>"
    CONFIRM = "以下の内容で退会します。{} <a href='/done'>退会する</a>"

    def test_login_select_and_stop_before_final(self):
        rc, out, visited, call = self.flow(
            f"カード選択 {self.SELECT}<a href='/second'>次へ</a>", second=self.CONFIRM.format(TARGET), login=True)
        self.assertEqual(rc, 0)
        self.assertIn(f"select: {TARGET}", out)
        self.assertIn("最終確認画面です", out)
        self.assertIn("second", visited)
        self.assertNotIn("done", visited)
        self.assertNotIn("dummy", out)
        self.assertTrue(call.kwargs["headless"])

    def test_final_button_is_not_pressed_without_confirm(self):
        # 確認画面と見分けられない画面でも、確定しうるボタンは押さない（a・button・input）
        for button in ("<a href='/done'>同意して退会する</a>",
                       "<form action='/done'><button>退会する</button></form>",
                       "<form action='/done'><input type='submit' value='申し込む'></form>"):
            rc, _, visited, _ = self.flow(f"{TARGET} {self.SELECT}{button}")
            self.assertEqual(rc, 4, button)
            self.assertNotIn("done", visited, button)

    def test_confirm_presses_final_for_target(self):
        rc, _, visited, _ = self.flow(self.CONFIRM.format(TARGET), confirm=True, headless=False)
        self.assertEqual(rc, 0)
        self.assertIn("done", visited)

    def test_confirm_stops_when_target_name_is_absent(self):
        rc, _, visited, _ = self.flow(self.CONFIRM.format("カードB"), confirm=True, headless=False)
        self.assertEqual(rc, 3)
        self.assertNotIn("done", visited)

    def test_keep_card_only_is_aborted(self):
        rc, _, visited, _ = self.flow(self.CONFIRM.format("カード INFINITE"), confirm=True, headless=False)
        self.assertEqual(rc, 2)
        self.assertNotIn("done", visited)

    def test_headless_stops_at_extra_auth(self):
        rc, out, _, _ = self.flow("ワンタイムパスワードを入力")
        self.assertEqual(rc, 6)
        self.assertIn("--headless を外し", out)


if __name__ == "__main__":
    unittest.main()
