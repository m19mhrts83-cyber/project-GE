"""ETC 還元額の取得: 設定・パス・画面の読取・秘密の伏せ字（本番のサイト・ログイン・Slack なし）。値はすべて架空。

保存・取得待ち・短報・画面反映の流れは test_vpoint_etc_p0b.py が見る。
Playwright と Chromium がある Mac では、127.0.0.1 の偽サイトを画面なしで開く所まで試す（無ければその1件だけ飛ばす）。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import metadata
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_etc_rebate_fetch as etc  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "jarvis_etc_rebate_fetch.py"
ID, PW = "example-id", "example-pass"

REBATE_OCT = "2026年10月分 前月 特典 1,230 [平日朝夕割引（ＮＥＸＣＯ）]"
REBATE_SEP = "2026年09月分 前月 特典 4,560 [平日朝夕割引（ＮＥＸＣＯ）]"
POINTS = "26/09/20 2026年08月分 2028/03 2,574 3,983"


class Base(unittest.TestCase):
    """実物の .env.jarvis_private・state・環境変数を読ませない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "ETC_MILEAGE_"))}
        env.update({
            "JARVIS_STATE_DIR": str(self.tmp / "state"),
            "JARVIS_614_LOG_DIR": str(self.tmp / "614_watch"),
            "JARVIS_614_EMERGENCY_DIR": str(self.tmp / "emergency"),
        })
        self.patch(mock.patch.dict(os.environ, env, clear=True))
        self.env_file = self.tmp / "example.env"
        self.patch(mock.patch.object(etc, "PRIVATE_ENV", self.env_file))
        self.patch(mock.patch.object(etc, "STATE_PATH", self.tmp / "state" / "etc_monthly.json"))

    def patch(self, patcher) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *argv: str) -> tuple[int, dict]:
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out):
            code = etc.main()
        return code, json.loads(out.getvalue())


class SettingsTests(Base):
    def test_defaults_are_unchanged(self) -> None:
        s = etc.load_settings({})
        self.assertTrue(s.headless)
        self.assertEqual((s.timeout_ms, s.login_wait_ms, s.page_wait_ms, s.prev_wait_ms), (60000, 2500, 1200, 1500))
        self.assertIn("gvlddpef=1013000000", s.login_url)
        self.assertIn("gvlddpef=1015000000", s.rebate_url)
        self.assertIn("gvlddpef=1014000000", s.points_url)

    def test_env_wins_over_file_and_blank_is_unset(self) -> None:
        file_env = {"JARVIS_ETC_PAGE_WAIT_MS": "10", "JARVIS_ETC_PREV_WAIT_MS": "20"}
        os.environ["JARVIS_ETC_PAGE_WAIT_MS"] = "30"
        os.environ["JARVIS_ETC_PREV_WAIT_MS"] = "  "
        s = etc.load_settings(file_env)
        self.assertEqual((s.page_wait_ms, s.prev_wait_ms), (30, 20))

    def test_headless_setting_and_argument(self) -> None:
        off = {"JARVIS_ETC_HEADLESS": "0"}
        self.assertFalse(etc.load_settings(off).headless)
        self.assertTrue(etc.load_settings(off, True).headless)
        self.assertFalse(etc.load_settings({}, False).headless)
        parse = etc.build_parser().parse_args
        self.assertIsNone(parse([]).headless)
        self.assertTrue(parse(["--headless"]).headless)
        self.assertFalse(parse(["--headed"]).headless)

    def test_bad_values_name_the_key_only(self) -> None:
        for key, value in (
            ("JARVIS_ETC_TIMEOUT_MS", "soon"), ("JARVIS_ETC_TIMEOUT_MS", "0"),
            ("JARVIS_ETC_LOGIN_WAIT_MS", "-1"), ("JARVIS_ETC_HEADLESS", "maybe"),
            ("JARVIS_ETC_LOGIN_URL", "https://smile-etc.jp.example.com/"),
            ("JARVIS_ETC_LOGIN_URL", "https://smile-etc.jp@example.com/"),
            ("JARVIS_ETC_LOGIN_URL", "http://www2.smile-etc.jp/"),
            ("JARVIS_ETC_REBATE_URL", "https://[broken"),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(etc.ConfigError) as cm:
                    etc.load_settings({key: value})
                self.assertIn(key, str(cm.exception))
                if len(value) > 5:
                    self.assertNotIn(value, str(cm.exception))

    def test_official_and_local_urls_pass(self) -> None:
        for url in ("https://www3.smile-etc.jp/x", "http://127.0.0.1:8000/x"):
            self.assertEqual(etc.load_settings({"JARVIS_ETC_LOGIN_URL": url}).login_url, url)

    def test_credentials_prefer_file(self) -> None:
        os.environ["ETC_MILEAGE_ID"] = "from-env"
        os.environ["ETC_MILEAGE_WEB_PASSWORD"] = "from-env"
        self.assertEqual(etc.credentials({"ETC_MILEAGE_ID": ID}), (ID, "from-env"))

    def test_switch_stops_from_either_source(self) -> None:
        key = "JARVIS_ETC_REBATE_AUTO_DISABLE"
        self.assertFalse(etc.switch_on(key, {}))
        self.assertTrue(etc.switch_on(key, {key: "1"}))
        os.environ[key] = "true"
        self.assertTrue(etc.switch_on(key, {key: "0"}))

    def test_child_python(self) -> None:
        py = self.tmp / "python"
        py.touch()
        self.assertEqual(etc.child_python({"JARVIS_PYTHON_MAC": str(py)}), py)
        self.assertEqual(etc.child_python({"JARVIS_PYTHON_MAC": str(self.tmp / "none")}), Path(sys.executable))

    def test_paths_follow_environment(self) -> None:
        code = "import jarvis_etc_rebate_fetch as e; print(e.STATE_PATH); print(e.PRIVATE_ENV)"

        def paths(**extra: str) -> list[str]:
            env = {k: v for k, v in os.environ.items() if k != "JARVIS_STATE_DIR"}
            return subprocess.run(
                [sys.executable, "-c", code], cwd=str(REPO / "scripts"), env={**env, **extra},
                capture_output=True, text=True, check=True,
            ).stdout.split("\n")[:2]

        self.assertEqual(paths(), [str(REPO / ".jarvis_state" / "etc_monthly.json"), str(REPO / ".env.jarvis_private")])
        self.assertEqual(
            paths(JARVIS_STATE_DIR="~/st", JARVIS_ENV_FILE="/srv/example.env"),
            [str(Path.home() / "st" / "etc_monthly.json"), "/srv/example.env"],
        )

    def test_no_personal_path_and_sample_has_no_secret(self) -> None:
        self.assertNotIn("/Users/", SCRIPT.read_text(encoding="utf-8"))
        sample = etc.load_dotenv(REPO / "config" / "jarvis_etc_rebate_fetch.example.env")
        self.assertFalse(any(sample.get(k) for k in ("ETC_MILEAGE_ID", "ETC_MILEAGE_WEB_PASSWORD")))


class ParseTests(unittest.TestCase):
    def test_displayed_month(self) -> None:
        self.assertEqual(etc.displayed_month(REBATE_OCT), "2026年10月")
        self.assertEqual(etc.displayed_month("ログイン"), "")

    def test_rebate_yen(self) -> None:
        self.assertEqual(etc.parse_tokuten_yen(REBATE_SEP), 4560)
        self.assertEqual(etc.parse_tokuten_yen("平日朝夕割引 合計 1,000 円"), 1000)
        self.assertIsNone(etc.parse_tokuten_yen("明細はありません"))

    def test_opening_balance(self) -> None:
        self.assertEqual(etc.parse_opening_balance("利用 -300 700 確定\n利用 -200 500 確定"), 1000)
        self.assertIsNone(etc.parse_opening_balance("明細はありません"))

    def test_points(self) -> None:
        self.assertEqual(etc.parse_nexco_points_for_usage(POINTS, "2026-08"), 2574)
        self.assertIsNone(etc.parse_nexco_points_for_usage(POINTS, "2026-07"))

    def test_months_cross_year(self) -> None:
        self.assertEqual(etc.add_months("2026-12", 1), "2027-01")
        self.assertEqual(etc.add_months("2026-01", -1), "2025-12")
        self.assertEqual(etc.ym_label("2026-08"), "2026年08月")


class MainTests(Base):
    def test_check_config_hides_secrets_and_leaves_no_trace(self) -> None:
        self.env_file.write_text(f"ETC_MILEAGE_ID={ID}\nETC_MILEAGE_WEB_PASSWORD={PW}\n", encoding="utf-8")
        with mock.patch.object(etc, "scrape_rebate", side_effect=AssertionError("ログインしない")):
            code, rep = self.run_main("--check-config")
        self.assertEqual(code, 0)
        self.assertEqual(rep["ETC_MILEAGE_ID"], "設定あり")
        self.assertNotIn(ID, json.dumps(rep))
        self.assertNotIn(PW, json.dumps(rep))
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["example.env"])

    def test_bad_setting_stops_before_login(self) -> None:
        self.env_file.write_text("JARVIS_ETC_TIMEOUT_MS=soon\n", encoding="utf-8")
        with mock.patch.object(etc, "scrape_rebate", side_effect=AssertionError("ログインしない")):
            self.assertEqual(self.run_main("--check-config")[0], 2)
            code, rep = self.run_main("--dry-run", "--target-month", "2026-08")
        self.assertEqual(code, 2)
        self.assertIn("JARVIS_ETC_TIMEOUT_MS", rep["error"])

    def test_exception_text_is_redacted(self) -> None:
        self.env_file.write_text(
            f"ETC_MILEAGE_ID={ID}\nETC_MILEAGE_WEB_PASSWORD={PW}\nJARVIS_ETC_HEADLESS=0\n", encoding="utf-8")
        seen, slack = [], []

        def scrape(**kw):
            seen.append(kw["settings"].headless)
            raise RuntimeError(f'fill("{ID}") fill("{PW}")')

        with mock.patch.object(etc, "scrape_rebate", scrape), \
                mock.patch.object(etc, "push_slack_report", lambda **kw: slack.append(kw) or {"ok": True}):
            code, rep = self.run_main("--dry-run", "--slack", "--headless", "--target-month", "2026-08")
        self.assertEqual((code, seen), (1, [True]))
        self.assertEqual(rep["error"], 'fill("***") fill("***")')
        self.assertEqual(slack[0]["error"], rep["error"])


class FakeSite(BaseHTTPRequestHandler):
    """ログイン → 還元額明細（最新は10月・『前月』で9月）→ ポイント明細。"""

    posted: list[str] = []

    def _page(self, body: str) -> None:
        data = f"<!doctype html><meta charset=utf-8><body>{body}</body>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._page({
            "/login": '<form method="post" action="/in"><input name="mlgloginid">'
                      '<input type="password" name="mlgpassword"><input type="submit"></form>',
            "/rebate": REBATE_OCT.replace("前月", '<a href="/rebate9">前月</a>'),
            "/rebate9": REBATE_SEP,
            "/points": POINTS,
        }.get(self.path, ""))

    def do_POST(self) -> None:  # noqa: N802
        self.posted.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self._page("ok")

    def log_message(self, *args) -> None:
        pass


class HeadlessLocalTests(unittest.TestCase):
    def test_scrape_fake_site_headless(self) -> None:
        # CI では他のテストが代用の playwright を sys.modules に置くので、import ではなくパッケージの有無で見る
        try:
            metadata.version("playwright")
        except metadata.PackageNotFoundError:
            self.skipTest("playwright なし")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                self.skipTest("Chromium なし")
        FakeSite.posted.clear()
        server = HTTPServer(("127.0.0.1", 0), FakeSite)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        settings = etc.Settings(
            login_url=f"{base}/login", rebate_url=f"{base}/rebate", points_url=f"{base}/points",
            timeout_ms=15000, login_wait_ms=300, page_wait_ms=50, prev_wait_ms=300,
        )
        got = etc.scrape_rebate(mileage_id=ID, password=PW, target_month="2026-08", settings=settings)
        self.assertEqual(FakeSite.posted, [f"mlgloginid={ID}&mlgpassword={PW}"])
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["rebate_yen"], got["nexco_points"], got["method"]), (4560, 2574, "tokuten"))
        self.assertIsNone(etc.validate_scraped(got, "2026-08"))
        # 11月付与分はまだ無い → 失敗ではなく取得待ち
        wait = etc.scrape_rebate(mileage_id=ID, password=PW, target_month="2026-10", settings=settings)
        self.assertEqual((wait["ok"], wait["kind"]), (False, "waiting"))


if __name__ == "__main__":
    unittest.main()
