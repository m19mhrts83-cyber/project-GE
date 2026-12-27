"""マネーフォワード経由のブルーモ評価額: 設定・読取・終了コード（ネット・画面・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_mf_bloomo_balance as mf  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SHOW = "https://moneyforward.com/accounts/show/EXAMPLE"


class Base(unittest.TestCase):
    """実物の .env.jarvis_private と環境変数を読ませない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("MONEYFORWARD_")}
        self.set_env(env, clear=True)
        patcher = mock.patch.object(mf, "personal_value", lambda key: os.environ.get(key, ""))
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_env(self, values: dict, clear: bool = False) -> None:
        patcher = mock.patch.dict(os.environ, values, clear=clear)
        patcher.start()
        self.addCleanup(patcher.stop)

    def temp_paths(self) -> None:
        self.set_env({
            "MONEYFORWARD_BROWSER_PROFILE": str(self.tmp / "profile"),
            "MONEYFORWARD_STORAGE_STATE": str(self.tmp / "state.json"),
            "MONEYFORWARD_DEBUG_DIR": str(self.tmp / "debug"),
        })

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mf.main()
        return code, out.getvalue(), err.getvalue()


class Settings(Base):
    def test_defaults_stay_where_callers_look(self) -> None:
        # portfolio_weekly・securities_holdings・618 がこの場所を直接見る
        root = REPO / ".jarvis_state"
        self.assertEqual(mf.state_path(), root / "mf_me_storage_state.json")
        self.assertEqual(mf.profile_path(), root / "mf_me_browser_profile")
        self.assertEqual(mf.debug_dir(), root / "mf_bloomo_debug")
        self.assertEqual(mf.link_text(), "ブルーモ証券")
        self.assertEqual(mf.browser_channel(), "chrome")
        self.assertFalse(mf.headless_opt_in())

    def test_override_and_home_expansion(self) -> None:
        self.set_env({
            "MONEYFORWARD_DEBUG_DIR": "~/example_debug",
            "MONEYFORWARD_BLOOMO_LINK_TEXT": " 証券X ",
            "MONEYFORWARD_BROWSER_CHANNEL": "Chromium",
            "MONEYFORWARD_HEADLESS": "1",
        })
        self.assertEqual(mf.debug_dir(), Path.home() / "example_debug")
        self.assertEqual(mf.link_text(), "証券X")
        self.assertIsNone(mf.browser_channel())
        self.assertTrue(mf.headless_opt_in())

    def test_username_is_fallback_of_email(self) -> None:
        self.set_env({"MONEYFORWARD_EMAIL": " ", "MONEYFORWARD_USERNAME": "you@example.com"})
        self.assertEqual(mf.creds(), ("you@example.com", ""))

    def test_example_lists_only_names_the_script_reads(self) -> None:
        src = (REPO / "scripts/jarvis_mf_bloomo_balance.py").read_text(encoding="utf-8")
        example = (REPO / "config/jarvis_mf_bloomo_balance.example.env").read_text(encoding="utf-8")
        used = set(re.findall(r'"(MONEYFORWARD_[A-Z_]+)"', src))
        listed = set(re.findall(r"^# (MONEYFORWARD_[A-Z_]+)=", example, re.M))
        self.assertEqual(listed, used - {"MONEYFORWARD_USERNAME"})

    def test_no_personal_values_in_source(self) -> None:
        src = (REPO / "scripts/jarvis_mf_bloomo_balance.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertIsNone(re.search(r"[\w.]+@[\w-]+\.\w+", src))


class Parse(Base):
    def test_parse_yen(self) -> None:
        self.assertEqual(mf.parse_yen("入金 9,999円\n資産総額：1,234,567円"), 1234567)
        self.assertEqual(mf.parse_yen("資産総額: 1，234 円"), 1234)
        self.assertEqual(mf.parse_yen("評価額 12,345円"), 12345)
        self.assertIsNone(mf.parse_yen("手数料 100円"))
        self.assertIsNone(mf.parse_yen(""))

    def test_logged_in_url(self) -> None:
        self.assertTrue(mf._logged_in_url(SHOW))
        self.assertFalse(mf._logged_in_url("https://id.moneyforward.com/sign_in"))

    def test_identity_check_is_never_clicked(self) -> None:
        page = mock.Mock(url="https://accounts.google.com/v3/signin/challenge/pwd")
        self.assertFalse(mf._advance_login(page, "you@example.com"))
        page.locator.assert_not_called()


class FakePage:
    def __init__(self, body: str, title: str = "") -> None:
        self.body, self._title, self.url = body, title, "about:blank"

    def goto(self, url: str, **_kw) -> None:
        self.url = url

    def wait_for_timeout(self, _ms: int) -> None:
        pass

    def inner_text(self, _sel: str) -> str:
        return self.body

    def title(self) -> str:
        return self._title

    def content(self) -> str:
        return "<html></html>"

    def screenshot(self, path: str, **_kw) -> None:
        Path(path).write_bytes(b"png")


class Fetch(Base):
    def setUp(self) -> None:
        super().setUp()
        self.temp_paths()
        self.set_env({"MONEYFORWARD_BLOOMO_SHOW_URL": SHOW})

    def test_value_missing_saves_debug(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "見つかりません"):
            mf.fetch_bloomo_value(FakePage("口座"))
        self.assertTrue((self.tmp / "debug" / "bloomo_fail.png").is_file())

    def test_maintenance_message_kept_for_weekly_skip(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "メンテナンス中"):
            mf.fetch_bloomo_value(FakePage("", "メンテナンス中"))


class Main(Base):
    def setUp(self) -> None:
        super().setUp()
        self.temp_paths()

    def fake_playwright(self, page: FakePage) -> mock.Mock:
        """playwright の代わり。launch_persistent_context の引数を見られるようにする。"""
        context = mock.Mock(pages=[page])
        pw = mock.Mock()
        pw.chromium.launch_persistent_context.return_value = context
        manager = mock.MagicMock()
        manager.__enter__.return_value = pw
        api = types.ModuleType("playwright.sync_api")
        api.sync_playwright = lambda: manager  # type: ignore[attr-defined]
        pkg = types.ModuleType("playwright")
        patcher = mock.patch.dict(sys.modules, {"playwright": pkg, "playwright.sync_api": api})
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.tmp / "profile").mkdir()
        (self.tmp / "profile" / "x").write_text("")
        self.set_env({"MONEYFORWARD_BLOOMO_SHOW_URL": SHOW})
        return pw

    def test_dry_run_shape(self) -> None:
        code, out, _ = self.run_main("--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {
            "status": "ok", "value_jpy": 0, "note": "dry-run",
            "parser_mode": "dry_run", "source": "moneyforward",
        })

    def test_skipped_without_session(self) -> None:
        pw = self.fake_playwright(FakePage(""))
        (self.tmp / "profile" / "x").unlink()
        code, out, _ = self.run_main("--json")
        self.assertEqual((code, json.loads(out)["status"]), (0, "skipped"))
        pw.chromium.launch_persistent_context.assert_not_called()

    def test_ok_and_headless_flag_stays_headed(self) -> None:
        pw = self.fake_playwright(FakePage("資産総額：1,234,567円"))
        code, out, err = self.run_main("--headless", "--json", "--save-debug")
        data = json.loads(out.strip().splitlines()[-1])
        self.assertEqual((code, data["status"], data["value_jpy"]), (0, "ok", 1234567))
        self.assertIs(pw.chromium.launch_persistent_context.call_args.kwargs["headless"], False)
        self.assertIn("headed 強制", err)
        self.assertTrue((self.tmp / "debug" / "bloomo_ok.png").is_file())

    def test_headless_only_by_setting(self) -> None:
        pw = self.fake_playwright(FakePage("資産総額：1,234,567円"))
        self.set_env({"MONEYFORWARD_HEADLESS": "1"})
        self.assertEqual(self.run_main("--json")[0], 0)
        self.assertIs(pw.chromium.launch_persistent_context.call_args.kwargs["headless"], True)

    def test_read_failure_is_exit_1(self) -> None:
        self.fake_playwright(FakePage("口座"))
        code, out, _ = self.run_main("--json")
        self.assertEqual((code, json.loads(out)["status"]), (1, "error"))


if __name__ == "__main__":
    unittest.main()
