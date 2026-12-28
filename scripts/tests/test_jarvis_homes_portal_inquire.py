"""HOME'S投資の資料請求: 設定・引数・画面の進め方（本番のサイト・ログイン・送信なし）。値はすべて架空。

ブラウザは起動しない。Playwright の page を偽物に差し替え、何を押したかを見る。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_homes_portal_inquire as homes  # noqa: E402
import jarvis_personal_config as personal  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "jarvis_homes_portal_inquire.py"
EMAIL, PW = "user@example.com", "example-pass"
CONFIRM, SUBMIT = "確認ページへ進む", "送信する"


class FakeLocator:
    def __init__(self, page, name: str = "", found: bool = True) -> None:
        self.page, self.name, self.found = page, name, found

    @property
    def first(self):
        return self

    def count(self) -> int:
        return int(self.found)

    def check(self, force=False) -> None:
        self.page.checked.append(self.name)

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.page.clicks.append(self.name)
        if self.name in self.page.fail_on_click:
            raise RuntimeError(f"boom {PW}")
        if self.name == SUBMIT and self.page.completes:
            self.page.url = "https://toushi.homes.co.jp/inquire/complete/?ask_ids=999&x=1"


class FakePage:
    """ログイン → 詳細 → フォーム → 確認 → 完了 の画面の代わり。"""

    def __init__(self, *, title="お問合せ", login_ok=True, buttons=(CONFIRM, SUBMIT), fail_on_click=(),
                 fail_goto="", fail_fill=False, completes=True) -> None:
        self.url, self._title, self.login_ok = "about:blank", title, login_ok
        self.buttons, self.fail_on_click = buttons, fail_on_click
        self.fail_goto, self.fail_fill, self.completes = fail_goto, fail_fill, completes
        self.opened, self.timeouts, self.waits, self.clicks, self.checked = [], [], [], [], []
        self.filled: dict[str, str] = {}

    def goto(self, url, wait_until=None, timeout=None):
        if self.fail_goto and self.fail_goto in url:
            raise RuntimeError("boom")
        self.url = url
        self.opened.append(url)
        self.timeouts.append(timeout)
        return types.SimpleNamespace(status=404 if "掲載終了" in self._title else 200)

    def wait_for_timeout(self, ms) -> None:
        self.waits.append(ms)

    def title(self) -> str:
        return self._title

    def content(self) -> str:
        return "ログアウト" if self.login_ok else "ログイン"

    def inner_text(self, _sel) -> str:
        return self._title

    def fill(self, sel, value) -> None:
        if self.fail_fill:
            raise RuntimeError(f'fill("{value}")')
        self.filled[sel] = value

    def click(self, sel) -> None:
        self.clicks.append(sel)

    def evaluate(self, _js, _arg) -> None:
        pass

    def locator(self, sel):
        if sel == 'input[type="checkbox"]':
            return FakeLocator(self, found=False)
        if sel.startswith("button:has-text"):
            return FakeLocator(self, found=False)
        return FakeLocator(self, sel)

    def get_by_role(self, _role, name):
        hit = next((b for b in self.buttons if name.search(b)), "")
        return FakeLocator(self, hit, bool(hit))


class Base(unittest.TestCase):
    """実物の .env.jarvis_private・環境変数を読ませない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env_file = self.tmp / "example.env"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "HOMES_", "PORTAL_LOGIN_"))}
        env["JARVIS_ENV_FILE"] = str(self.env_file)
        self.patch(mock.patch.dict(os.environ, env, clear=True))
        # personal_value の予備の置き場（リポ直下・ホーム）も空の場所へ向ける
        self.patch(mock.patch.object(personal, "__file__", str(self.tmp / "repo" / "scripts" / "x.py")))
        self.patch(mock.patch.object(personal.Path, "home", return_value=self.tmp / "home"))

    def patch(self, patcher) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_env(self, **values: str) -> None:
        self.env_file.write_text("".join(f"{k}='{v}'\n" for k, v in values.items()), encoding="utf-8")

    def run_main(self, page: FakePage | None, *argv: str) -> tuple[int, str, str]:
        """page が None なら、ブラウザを起動しようとした時点で失敗させる。"""
        self.launch = mock.Mock(side_effect=AssertionError("ブラウザを起動しない") if page is None else None)
        if page is not None:
            self.launch.return_value.new_page.return_value = page

        @contextlib.contextmanager
        def sync_playwright():
            yield types.SimpleNamespace(chromium=types.SimpleNamespace(launch=self.launch))

        fake = types.ModuleType("playwright.sync_api")
        fake.sync_playwright = sync_playwright
        modules = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": fake}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(sys.modules, modules), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = homes.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class SettingsTests(Base):
    def test_defaults_are_unchanged(self) -> None:
        s = homes.load_settings()
        self.assertTrue(s.headless)
        self.assertEqual(s.login_url, "https://toushi.homes.co.jp/login/")
        self.assertEqual(s.detail_url("1234567"), "https://toushi.homes.co.jp/bukkendetail/index/1234567/")
        self.assertEqual(s.inquire_url("1234567"), "https://toushi.homes.co.jp/inquire/input/?property_id=1234567")
        self.assertEqual((s.login_timeout_ms, s.page_timeout_ms), (60000, 45000))
        self.assertEqual((s.login_wait_ms, s.detail_wait_ms, s.form_wait_ms, s.confirm_wait_ms, s.submit_wait_ms),
                         (3000, 800, 1200, 2500, 3000))

    def test_env_wins_over_file(self) -> None:
        self.write_env(JARVIS_HOMES_FORM_WAIT_MS="10", JARVIS_HOMES_INQUIRE_TEXT="見本の 文")
        os.environ["JARVIS_HOMES_FORM_WAIT_MS"] = "30"
        s = homes.load_settings()
        self.assertEqual((s.form_wait_ms, s.inquire_text), (30, "見本の 文"))

    def test_headless_setting_and_argument(self) -> None:
        parse = homes.build_parser().parse_args
        self.assertIsNone(parse([]).headless)
        self.assertTrue(parse(["--headless"]).headless)
        self.assertFalse(parse(["--headed"]).headless)
        os.environ["JARVIS_HOMES_HEADLESS"] = "0"
        self.assertFalse(homes.load_settings().headless)
        self.assertTrue(homes.load_settings(True).headless)

    def test_bad_values_name_the_key_only(self) -> None:
        for key, value in (
            ("JARVIS_HOMES_PAGE_TIMEOUT_MS", "0"), ("JARVIS_HOMES_FORM_WAIT_MS", "-1"),
            ("JARVIS_HOMES_FORM_WAIT_MS", "soon!"), ("JARVIS_HOMES_HEADLESS", "maybe"),
            ("JARVIS_HOMES_BASE_URL", "http://toushi.homes.co.jp"),
            ("JARVIS_HOMES_BASE_URL", "https://toushi.homes.co.jp.example.com"),
            ("JARVIS_HOMES_BASE_URL", "https://toushi.homes.co.jp@example.com"),
            ("JARVIS_HOMES_BASE_URL", "https://example.com\\@toushi.homes.co.jp"),
        ):
            with self.subTest(key=key, value=value), mock.patch.dict(os.environ, {key: value}):
                with self.assertRaises(homes.ConfigError) as cm:
                    homes.load_settings()
                self.assertIn(key, str(cm.exception))
                if len(value) > 4:
                    self.assertNotIn(value, str(cm.exception))

    def test_unclosed_quote_does_not_show_value(self) -> None:
        self.env_file.write_text(f"HOMES_PASSWORD='{PW}\n", encoding="utf-8")
        with self.assertRaises(homes.ConfigError) as cm:
            homes.setting("HOMES_PASSWORD")
        self.assertNotIn(PW, str(cm.exception))

    def test_credentials_fall_back_to_portal(self) -> None:
        self.write_env(PORTAL_LOGIN_EMAIL=EMAIL, PORTAL_LOGIN_PASSWORD="common")
        self.assertEqual(homes.creds(), (EMAIL, "common"))
        os.environ["HOMES_PASSWORD"] = PW
        self.assertEqual(homes.creds(), (EMAIL, PW))

    def test_no_personal_path_and_sample_is_blank(self) -> None:
        self.assertNotIn("/Users/", SCRIPT.read_text(encoding="utf-8"))
        sample = (REPO / "config" / "jarvis_homes_portal_inquire.example.env").read_text(encoding="utf-8")
        for key in homes.SECRET_KEYS:
            self.assertIn(f"\n{key}=\n", sample)
        for f in homes.fields(homes.Settings):
            self.assertIn(f"# JARVIS_HOMES_{f.name.upper()}=", sample)

    def test_parse_ids(self) -> None:
        self.assertEqual(homes.parse_ids(" 1234567, ,2345678,"), ["1234567", "2345678"])


class MainTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.write_env(HOMES_LOGIN_EMAIL=EMAIL, HOMES_PASSWORD=PW)

    def summary(self, out: str) -> dict:
        return json.loads(out[out.index("{\n"):])

    def test_check_config_hides_secrets(self) -> None:
        code, out, _ = self.run_main(None, "--check-config")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["HOMES_PASSWORD"], "設定あり")
        self.assertEqual(json.loads(out)["PORTAL_LOGIN_PASSWORD"], "未設定")
        self.assertNotIn(PW, out)
        self.assertNotIn(EMAIL, out)

    def test_ids_are_required(self) -> None:
        with self.assertRaises(SystemExit) as cm:
            self.run_main(None, "--dry-run")
        self.assertEqual(cm.exception.code, 2)
        with self.assertRaises(SystemExit) as cm:
            self.run_main(None, "--ids", ",")
        self.assertEqual(cm.exception.code, "no ids")

    def test_missing_credentials_stop_before_browser(self) -> None:
        self.env_file.unlink()
        with self.assertRaises(SystemExit) as cm:
            self.run_main(None, "--ids", "1234567")
        self.assertIn("missing", str(cm.exception.code))

    def test_never_submits_without_apply(self) -> None:
        for flags in ([], ["--dry-run"], ["--apply", "--dry-run"]):
            with self.subTest(flags=flags):
                page = FakePage()
                code, out, _ = self.run_main(page, "--ids", "1234567", *flags)
                self.assertEqual(code, 0)
                self.assertEqual(page.clicks, [".prg-login"])
                self.assertEqual(self.summary(out)["results"][0]["status"], "dry_run_ready")
                self.assertEqual(page.filled["#prg-demand-text"], homes.Settings().inquire_text)
                self.assertEqual(self.launch.call_args.kwargs, {"headless": True, "slow_mo": 0})

    def test_settings_reach_the_page(self) -> None:
        os.environ.update({"JARVIS_HOMES_BASE_URL": "http://127.0.0.1:8000/", "JARVIS_HOMES_PAGE_TIMEOUT_MS": "7",
                           "JARVIS_HOMES_DETAIL_WAIT_MS": "1", "JARVIS_HOMES_INQUIRE_TEXT": "見本"})
        page = FakePage()
        self.run_main(page, "--ids", "1234567", "--headed")
        self.assertTrue(all(u.startswith("http://127.0.0.1:8000/") for u in page.opened))
        self.assertEqual(page.timeouts, [60000, 7, 7])
        self.assertEqual(page.waits, [3000, 1, 1200])
        self.assertEqual(page.filled["#prg-demand-text"], "見本")
        self.assertEqual(self.launch.call_args.kwargs, {"headless": False, "slow_mo": 50})

    def test_apply_flow_and_json_out(self) -> None:
        page, path = FakePage(), self.tmp / "new" / "out.json"
        code, out, _ = self.run_main(page, "--ids", "1234567", "--apply", "--json-out", str(path))
        self.assertEqual((code, page.clicks), (0, [".prg-login", CONFIRM, SUBMIT]))
        got = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(got, self.summary(out))
        self.assertEqual((got["results"][0]["status"], got["results"][0]["ask_ids"]), ("portal_sent", "999"))

    def test_apply_outcomes_that_need_attention(self) -> None:
        for page, status, code in (
            (FakePage(buttons=()), "confirm_button_missing", 1),
            (FakePage(buttons=(CONFIRM,)), "failed", 1),
            (FakePage(completes=False), "submitted_unconfirmed", 1),
            (FakePage(title="NotFound"), "inquire_not_found", 1),
            (FakePage(title="掲載終了"), "listing_ended", 0),
        ):
            with self.subTest(status=status):
                got, out, _ = self.run_main(page, "--ids", "1234567", "--apply")
                self.assertEqual((got, self.summary(out)["results"][0]["status"]), (code, status))

    def test_exception_keeps_record_and_stops(self) -> None:
        """送信ボタンを押した後の例外は『未確認』、押す前は『error』。どちらも次の物件へ進まない。"""
        for page, status in (
            (FakePage(fail_on_click=(SUBMIT,)), "submitted_unconfirmed"),
            (FakePage(fail_on_click=(CONFIRM,)), "error"),
            (FakePage(fail_goto="/inquire/"), "error"),
        ):
            with self.subTest(status=status):
                code, out, _ = self.run_main(page, "--ids", "1234567,2345678", "--apply")
                got = self.summary(out)
                self.assertEqual((code, got["ok"], got["not_run"]), (1, False, ["2345678"]))
                self.assertEqual([r["status"] for r in got["results"]], [status])
                self.assertNotIn(PW, out)

    def test_login_failure(self) -> None:
        for page in (FakePage(login_ok=False), FakePage(fail_fill=True)):
            code, out, err = self.run_main(page, "--ids", "1234567", "--apply")
            self.assertEqual((code, len(page.opened)), (2, 1))
            self.assertIn("LOGIN_FAILED", err)
            self.assertNotIn(EMAIL, out + err)
            self.assertNotIn(PW, out + err)


if __name__ == "__main__":
    unittest.main()
