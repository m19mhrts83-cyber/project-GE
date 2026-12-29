"""python3 -m unittest scripts/tests/test_jarvis_weather_morning_brief.py
朝の天気と予定の材料（アイテム570）。
ネット・本物の token・JarvisBox は使わない。予定・地点・駅名はすべて架空。
"""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_weather_morning_brief as brief  # noqa: E402

TODAY = datetime.now(brief.JST).strftime("%Y-%m-%d")
TOMORROW = (datetime.now(brief.JST) + timedelta(days=1)).strftime("%Y-%m-%d")
EVENT = {"summary": "架空の打合せ", "start": f"{TODAY}T10:00:00+09:00"}
SECRET = "dummy-secret-in-error"


def forecast(today=TODAY, tomorrow=TOMORROW):
    return {
        "daily": {
            "time": [today, tomorrow],
            "weathercode": [61, 0],
            "temperature_2m_max": [12.4, 20.0],
            "temperature_2m_min": [3.0, 8.0],
            "precipitation_probability_max": [80, 10],
        },
        "hourly": {
            "time": [f"{today}T{h:02d}:00" for h in (0, 4, 5, 11, 12, 16, 17, 20, 21, 23)] + [f"{tomorrow}T09:00"],
            "precipitation_probability": [70, 5, 10, 20, 30, 25, 40, 35, 50, None, 99],
        },
    }


class Weather(unittest.TestCase):
    def test_buckets(self):
        got = brief.precip_buckets_for_day(forecast(), TODAY)
        self.assertEqual(got, {"午前": 20, "午後": 30, "夕方": 40, "夜": 70})

    def test_buckets_ignore_broken_rows(self):
        data = {"hourly": {"time": [None, "x", f"{TODAY}Txx:00", f"{TODAY}T06:00"],
                           "precipitation_probability": [1, 2, 3, "4"]}}
        got = brief.precip_buckets_for_day(data, TODAY)
        self.assertEqual(brief.format_pop_buckets(got), "午前4% / 午後— / 夕方— / 夜—")

    def test_summary(self):
        self.assertEqual(
            brief.weather_summary(forecast(), day=TODAY),
            "天気: 雨\n気温: 3〜12℃\n降水確率: 午前20% / 午後30% / 夕方40% / 夜70%",
        )

    def test_summary_without_hourly_uses_daily_max(self):
        data = forecast()
        data["hourly"] = {}
        self.assertIn("降水確率: 80%（日最大・時間帯不明）", brief.weather_summary(data, day=TODAY))

    def test_tomorrow(self):
        self.assertIn("天気: 快晴", brief.weather_summary_tomorrow(forecast(), today=TODAY))
        self.assertIsNone(brief.weather_summary_tomorrow({"daily": {"time": [TODAY]}}, today=TODAY))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = {brief.TOKEN_DIR_ENV: str(self.dir), brief.PYTHON_ENV: sys.executable}
        self.runs = []
        self.urls = []
        self.returncode = 0
        self.forecast = forecast()
        self.transit = []
        for p in (
            patch.object(brief, "personal_value", lambda name: self.env.get(name, "")),
            patch.object(brief.urllib.request, "urlopen", self.urlopen),
            patch.object(brief.subprocess, "run", self.fake_run),
            patch.object(brief, "fetch_calendar", lambda day: ([EVENT], "- 架空の打合せ\n")),
            patch.object(brief, "build_transit_section", self.fake_transit),
        ):
            p.start()
            self.addCleanup(p.stop)

    def urlopen(self, url, timeout=None):
        self.urls.append(url)
        if isinstance(self.forecast, Exception):
            raise self.forecast
        return io.BytesIO(brief.json.dumps(self.forecast).encode())

    def fake_run(self, cmd, **kw):
        self.runs.append((cmd, kw))
        if isinstance(self.returncode, Exception):
            raise self.returncode
        return subprocess.CompletedProcess(cmd, self.returncode)

    def fake_transit(self, events, **kw):
        self.transit.append((events, kw))
        return "## 乗る便（何時何分）\n- 架空の便\n"

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = brief.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        self.assertNotIn(SECRET, self.out + self.err)
        self.assertNotIn(str(self.dir), self.out + self.err)
        return code


class Main(Base):
    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.run_main("--dry-run", "--skip-gmail"), 0)
        self.assertEqual(self.runs, [])
        for text in (f"## 天気（{TODAY}）", "## 明日の天気", "架空の打合せ", "架空の便", "target: weather", "6:30 に投稿"):
            self.assertIn(text, self.out)

    def test_body_goes_by_stdin_not_argv(self):
        self.assertEqual(self.run_main("--skip-gmail"), 0)
        cmd, kw = self.runs[0]
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[cmd.index("--target") + 1], "weather")
        self.assertIn("--stdin", cmd)
        self.assertNotIn("架空の打合せ", " ".join(cmd))
        self.assertIn("架空の打合せ", kw["input"].decode("utf-8"))

    def test_child_exit_code(self):
        self.returncode = 3
        self.assertEqual(self.run_main("--skip-gmail"), 3)
        self.returncode = FileNotFoundError(SECRET)
        self.assertEqual(self.run_main("--skip-gmail"), 1)

    def test_weather_failure_still_delivers(self):
        self.forecast = urllib.error.HTTPError("https://example.invalid", 503, SECRET, {}, io.BytesIO(b""))
        self.assertEqual(self.run_main("--skip-gmail"), 0)
        self.assertIn("天気 API 失敗: HTTPError HTTP 503", self.runs[0][1]["input"].decode("utf-8"))
        self.assertIn("天気: 取得失敗", self.err)

    def test_calendar_failure_still_delivers(self):
        with patch.object(brief, "fetch_calendar", side_effect=PermissionError(SECRET)):
            self.assertEqual(self.run_main("--skip-gmail"), 0)
        body = self.runs[0][1]["input"].decode("utf-8")
        self.assertIn("カレンダー取得失敗: PermissionError", body)
        self.assertNotIn(SECRET, body)
        self.assertIn("天気: 雨", body)

    def test_gmail_lines(self):
        with patch.object(brief, "_gmail_service_admin", lambda: object()), \
                patch.object(brief, "gmail_reservation_snippets", lambda **kw: ["- 架空の予約"]):
            self.run_main("--dry-run")
        self.assertIn("## 予約メール断片（Gmail · 参考）\n- 架空の予約", self.out)

    def test_gmail_without_token(self):
        self.assertEqual(self.run_main("--dry-run"), 0)
        self.assertIn("token が無い", self.err)


class Settings(Base):
    def test_location(self):
        default = (brief.DEFAULT_LAT, brief.DEFAULT_LON)
        for lat, lon, want in (("", "", default), ("10.5", "", default), ("x", "20", default),
                               ("nan", "20", default), ("95", "20", default), ("10.5", "20.25", (10.5, 20.25))):
            self.env.update({brief.LAT_ENV: lat, brief.LON_ENV: lon})
            self.assertEqual(brief.load_home_lat_lon(), want, (lat, lon))
        self.run_main("--dry-run", "--skip-gmail")
        self.assertIn("latitude=10.5&longitude=20.25", self.urls[0])

    def test_transit_options(self):
        self.run_main("--dry-run", "--skip-gmail")
        self.assertEqual(self.transit[-1], ([EVENT], {"buffer_min": 15}))
        self.env.update({brief.STATION_ENV: "架空駅", brief.BUFFER_ENV: "0"})
        self.run_main("--dry-run", "--skip-gmail")
        self.assertEqual(self.transit[-1][1], {"buffer_min": 0, "home_station": "架空駅"})

    def test_bad_buffer_stops_before_network(self):
        for bad in ("長め", "-1"):
            self.env[brief.BUFFER_ENV] = bad
            self.assertEqual(self.run_main(), 2)
        self.assertEqual((self.urls, self.runs), ([], []))

    def test_target_and_post_time(self):
        self.env.update({brief.TARGET_ENV: "dummybox", brief.POST_TIME_ENV: "7:15"})
        self.run_main("--skip-gmail")
        cmd, kw = self.runs[0]
        self.assertEqual(cmd[cmd.index("--target") + 1], "dummybox")
        self.assertIn("target: dummybox", kw["input"].decode("utf-8"))
        self.assertIn("7:15 に投稿", kw["input"].decode("utf-8"))

    def test_child_python_fallback(self):
        self.env[brief.PYTHON_ENV] = ""
        with patch.object(brief.Path, "home", lambda: self.dir):
            self.assertEqual(brief.child_python(), sys.executable)
            default = self.dir / "selenium_env" / "venv" / "bin" / "python"
            default.parent.mkdir(parents=True)
            default.touch()
            self.assertEqual(brief.child_python(), str(default))

    def test_gmail_token_order(self):
        self.assertIsNone(brief.gmail_token_path())
        for name in reversed(brief.GMAIL_TOKENS):
            (self.dir / name).touch()
            self.assertEqual(brief.gmail_token_path().name, name)

    def test_check(self):
        lib = types.ModuleType("jarvis_bucho_bridge_lib")
        lib.list_target_ids = lambda: ["weather"]
        with patch.dict(sys.modules, {"jarvis_bucho_bridge_lib": lib}), \
                patch.object(brief.importlib.util, "find_spec", lambda name: object()):
            self.assertEqual(self.run_main("--check"), 1)
            self.assertIn(brief.CALENDAR_TOKEN, self.out)
            (self.dir / brief.CALENDAR_TOKEN).touch()
            self.env.update({brief.LAT_ENV: "10.5", brief.LON_ENV: "20.25", brief.STATION_ENV: "架空駅"})
            self.assertEqual(self.run_main("--check"), 0)
            for value in ("10.5", "20.25", "架空駅"):
                self.assertNotIn(value, self.out)
            self.env.update({brief.LON_ENV: "", brief.TARGET_ENV: "dummybox"})
            self.assertEqual(self.run_main("--check"), 1)
            self.assertEqual(self.out.count("- 不足:"), 2)
        self.assertEqual((self.urls, self.runs), ([], []))


class Calendar(unittest.TestCase):
    def test_uses_settings_and_never_opens_browser(self):
        seen = {}
        create = types.ModuleType("google_calendar_create")
        create._load_credentials = lambda **kw: seen.update(kw)
        today = types.ModuleType("google_calendar_today")
        today._load_credentials = None

        def fetch_events(*, login_hint):
            today._load_credentials(login_hint=login_hint, auth_console=False)
            return [EVENT]

        today.fetch_events = fetch_events
        today.format_md = lambda events, day: f"{day} {len(events)}件"
        env = {brief.TOKEN_DIR_ENV: "/dummy/tokens", brief.CREDENTIALS_ENV: "/dummy/client.json"}
        with patch.dict(sys.modules, {"google_calendar_create": create, "google_calendar_today": today}), \
                patch.object(brief, "personal_value", lambda name: env.get(name, "")):
            events, md = brief.fetch_calendar(TODAY)
        self.assertEqual((events, md), ([EVENT], f"{TODAY} 1件"))
        self.assertIs(seen["allow_browser"], False)
        self.assertEqual(create.TOKEN_PATH, Path("/dummy/tokens") / brief.CALENDAR_TOKEN)
        self.assertEqual(create.CREDENTIALS_PATH, Path("/dummy/client.json"))


@unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML が無い")
class Outbox(unittest.TestCase):
    def test_child_accepts_our_arguments(self):
        """本物の子スクリプトに同じ引数と標準入力を渡し、一時フォルダに書けるかを見る（JarvisBox には触らない）。"""
        import jarvis_bucho_outbox_write as outbox

        def run(cmd, *, input, **_):
            stdin = io.TextIOWrapper(io.BytesIO(input), encoding="utf-8")
            with patch.object(sys, "argv", cmd[1:]), patch.object(sys, "stdin", stdin), \
                    contextlib.redirect_stdout(io.StringIO()):
                return subprocess.CompletedProcess(cmd, outbox.main())

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(brief, "personal_value", lambda name: ""), \
                patch.object(outbox, "outbox_dir_for_target", lambda target: Path(tmp)), \
                patch.object(brief.subprocess, "run", run):
            self.assertEqual(brief.write_outbox("架空の本文", day=TODAY, target="weather"), 0)
            files = list(Path(tmp).iterdir())
            self.assertEqual(len(files), 1)
            text = files[0].read_text(encoding="utf-8")
        self.assertIn("target: weather\n", text)
        self.assertIn("action: weather_brief\n", text)
        self.assertTrue(text.endswith("---\n架空の本文\n"))


if __name__ == "__main__":
    unittest.main()
