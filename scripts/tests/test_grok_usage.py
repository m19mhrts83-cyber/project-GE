"""ホークの週枠の読み（取り先の選び方・古い値・611 の表・314 の要確認）。ネット不要。"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grok_usage as gu  # noqa: E402
import jarvis_ai_usage_weekly as u  # noqa: E402
import jarvis_cursor_usage_fetch as fetch  # noqa: E402
import jarvis_weekly_review_314 as r314  # noqa: E402

# 12/6 11:28 JST の時点（12/5 11:28 に読んだアプリの値は期限 24時間を過ぎたところ）
NOW = datetime(2026, 12, 6, 2, 40, tzinfo=timezone.utc).timestamp()
DAY = 86400


def write_cache(d: Path, pct: float, read_at: float, expires_at: float | None, reset: float):
    name = "sand.client.slice.account.x.weekly-usage.cache"
    fn = base64.b32encode(name.encode()).decode().rstrip("=").lower() + ".blob"
    body = {"schemaVersion": 3, "value": {"kind": "present", "reading": {
        "usage": {"percentUsed": pct, "nextResetMs": reset * 1000, "grokPlanLabel": "X"},
        "readAtMs": read_at * 1000}}}
    if expires_at is not None:
        body["expiresAtMs"] = expires_at * 1000
    (d / fn).write_text(json.dumps(body), encoding="utf-8")


def write_kblob(d: Path, pct: float, read_at: float, reset: float, fn: str = "ucsqxu53ki6nccam.kblob"):
    """Grok Bot 1.15.0〜（2026-12-23）の形: 1行目が鍵（JSON 文字列）、2行目から JSON。ファイル名は鍵と関係ない。"""
    key = "sand.client.slice.account.x.weekly-usage.cache"
    body = {"schemaVersion": 3, "value": {"kind": "present", "reading": {
        "usage": {"percentUsed": pct, "nextResetMs": reset * 1000, "grokPlanLabel": "X"},
        "readAtMs": read_at * 1000}, "expiresAtMs": (read_at + DAY) * 1000}}
    (d / fn).write_text(json.dumps(key) + "\n" + json.dumps(body), encoding="utf-8")


# 12/5 の実例: Cursor 側は 11/21 09:00 に測った 100%（リセット 11/21 11:17 は過ぎている）
CURSOR_STATE = {"grok_bot_weekly_pct": 100.0, "grok_bot_resets_at": "2026-11-21T11:17+09:00",
                "auto_fetched_at": "2026-11-21T09:00:10+0900", "updated_at": "2026-11-21T09:00:10+0900",
                "last_fetch_error": {"at": "2026-12-05T09:00:34+0900", "status": {"summary": 0, "grok": 0}}}


class PickTests(unittest.TestCase):
    def test_app_wins_over_older_cursor(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write_cache(d, 0, NOW - DAY - 600, NOW - 600, NOW + 6 * DAY)
            g = gu.current(NOW, CURSOR_STATE, d)
        self.assertEqual(g["source"], gu.SRC_APP)
        self.assertEqual(g["used_percent"], 0)
        self.assertTrue(g["stale"])
        self.assertEqual(g["reasons"], ["アプリの期限切れ"])

    def test_cursor_used_only_when_newer(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write_cache(d, 10, NOW - 3 * DAY, NOW - 2 * DAY, NOW + 3 * DAY)
            st = {"grok_bot_weekly_pct": 40.0, "grok_bot_fetched_at": "2026-12-06T09:00:00+0900",
                  "grok_bot_resets_at": "2026-12-12T11:17+09:00"}
            g = gu.current(NOW, st, d)
        self.assertEqual((g["source"], g["used_percent"], g["stale"]), (gu.SRC_CURSOR, 40.0, False))

    def test_cursor_alone_old_is_stale(self):
        g = gu.current(NOW, CURSOR_STATE, Path("/nonexistent/grok"))
        self.assertEqual(g["source"], gu.SRC_CURSOR)
        self.assertTrue(g["stale"])
        self.assertIn("7日より前に測った値", g["reasons"])
        self.assertIn("週のリセット後（前の週の値）", g["reasons"])

    def test_no_value(self):
        self.assertIsNone(gu.current(NOW, {}, Path("/nonexistent/grok")))
        self.assertEqual(gu.freshness(None, NOW), {"stale": True, "reasons": ["値なし"]})

    def test_unknown_time_is_stale(self):
        g = gu.read_cursor_state({"grok_bot_weekly_pct": 5})
        self.assertEqual(gu.freshness(g, NOW)["reasons"], ["測った時刻が不明"])

    def test_ts_formats(self):
        self.assertEqual(gu._ts("2026-11-21T09:00:10+0900"), gu._ts("2026-11-21T00:00:10Z"))
        self.assertIsNone(gu._ts("2026-11-21T09:00:10"))  # 時差なしは推測しない


class KblobTests(unittest.TestCase):
    """2026-12-23 の Grok Bot 1.15.0 で記録が *.kblob に移り、*.blob しか見ない読み方が無言で None を返した件。"""

    def test_reads_kblob(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write_kblob(d, 12.5, NOW - 600, NOW + 6 * DAY)
            # 関係ない kblob（別の鍵）は無視する
            (d / "other.kblob").write_text('"sand.client.slice.account.x.roster.last-roster"\n{}', encoding="utf-8")
            g, why = gu.read_app_cache_status(d)
        self.assertIsNone(why)
        self.assertEqual((g["used_percent"], g["source"]), (12.5, gu.SRC_APP))
        self.assertAlmostEqual(g["read_at_ts"], NOW - 600)
        self.assertAlmostEqual(g["resets_at_ts"], NOW + 6 * DAY)

    def test_newer_of_blob_and_kblob_wins(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write_cache(d, 88.4, NOW - 3 * DAY, None, NOW + DAY)   # 旧形式に残った古い読み
            write_kblob(d, 4.0, NOW - 600, NOW + 6 * DAY)           # 新形式の新しい読み
            self.assertEqual(gu.read_app_cache(d)["used_percent"], 4.0)
            write_kblob(d, 4.0, NOW - 5 * DAY, NOW + 6 * DAY)
            self.assertEqual(gu.read_app_cache(d)["used_percent"], 88.4)

    def test_problem_reasons(self):
        self.assertEqual(gu.read_app_cache_status(Path("/nonexistent/grok")), (None, gu.PROBLEM_NO_DIR))
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "x.kblob").write_text('"sand.client.slice.account.x.roster.last-roster"\n{}', encoding="utf-8")
            self.assertEqual(gu.read_app_cache_status(d), (None, gu.PROBLEM_NO_FILE))
            (d / "y.kblob").write_text('"sand.client.slice.account.x.weekly-usage.cache"\n{"value": {}}',
                                       encoding="utf-8")
            self.assertEqual(gu.read_app_cache_status(d), (None, gu.PROBLEM_BAD_FILE))


class WeeklyTests(unittest.TestCase):
    def _report(self, d: Path):
        old = u.CURSOR_PATH
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "cursor.json"
            p.write_text(json.dumps(CURSOR_STATE), encoding="utf-8")
            u.CURSOR_PATH = p
            try:
                now = datetime.fromtimestamp(NOW, u.JST)
                rep = {"generated_at": "2026-12-06T11:40:00+09:00",
                       "period": {"since": "2026-11-29", "until": "2026-12-06T11:40:00+09:00", "days": 7},
                       "tools": {"claude_code": {}, "codex": {}, "cursor": u.collect_cursor(),
                                 "claude_plan": {}, "gencode": {}, "chatgpt_mode": {},
                                 "grok": u.collect_grok(now, d)}}
            finally:
                u.CURSOR_PATH = old
        rep["cursor_fetch_line"] = u.cursor_fetch_line(rep["tools"]["cursor"])
        rep["rows"] = u.build_rows(rep)
        return rep

    def test_grok_row_and_metric_show_measured_time(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write_cache(d, 0, NOW - DAY - 600, NOW - 600, NOW + 6 * DAY)
            rep = self._report(d)
        row = next(r for r in rep["rows"] if r["tool"].startswith("Grok"))
        self.assertEqual((row["pct"], row["pct_src"], row["level"]), (0, "Grok アプリ", "stale"))
        self.assertIn("古い値（測った 12/05 11:30", row["volume"])
        md = u.render_md(rep)
        self.assertIn("0%（古い値）", md)
        self.assertIn("Cursor 使用量の自動取得が失敗（12/05 09:00", md)
        m = next(x for x in u.metric_rows(rep) if x["entity"] == "grok_bot")
        self.assertEqual(m["value"], 0.0)
        self.assertEqual(m["payload"]["source"], "grok_app_cache")
        self.assertTrue(m["payload"]["stale"])
        self.assertTrue(m["payload"]["observed_at"].startswith("2026-12-05T02:30"))

    def test_no_grok_value_not_filled(self):
        old = u.CURSOR_PATH
        u.CURSOR_PATH = Path("/nonexistent/cursor.json")
        try:
            g = u.collect_grok(datetime.fromtimestamp(NOW, u.JST), Path("/nonexistent/grok"))
        finally:
            u.CURSOR_PATH = old
        self.assertEqual((g["available"], g["pct"]), (False, None))
        self.assertEqual(u.grok_row(g)["pct"], None)

    def test_fetch_ok_has_no_line(self):
        st = dict(CURSOR_STATE, auto_fetched_at="2026-12-05T09:01:00+0900")
        self.assertFalse(u.cursor_fetch_failed(st))
        self.assertTrue(u.cursor_fetch_failed(CURSOR_STATE))


class FetchAndFlagTests(unittest.TestCase):
    def test_fetch_records_grok_time(self):
        out = fetch.apply_to_state({}, {"grok_bot_weekly_pct": 3.0}, {"summary": 401, "grok": 200})
        self.assertIn("grok_bot_fetched_at", out)
        out = fetch.apply_to_state({}, {}, {"summary": 0, "grok": 0})
        self.assertNotIn("grok_bot_fetched_at", out)

    def test_314_flag_same_day_only(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "ai_usage_weekly.json"
            rep = {"generated_at": "2026-12-05T09:00:40+09:00", "cursor_fetch_line": "x",
                   "tools": {"cursor": {"auto_fetched_at": "2026-11-21T09:00:10+0900"}}}
            p.write_text(json.dumps({"latest": rep}), encoding="utf-8")
            with mock.patch.object(r314, "setting", return_value="見本"):  # 呼び名は .env から（CI には無い）
                f = r314.cursor_fetch_flag("2026-12-05", p)
            self.assertEqual(f, "611 Cursor 使用量の自動取得が失敗（最後 11/21 09:00）。再ログインは見本さん")
            self.assertLessEqual(len(f), 60)
            self.assertIsNone(r314.cursor_fetch_flag("2026-12-12", p))
            rep["cursor_fetch_line"] = None
            p.write_text(json.dumps({"latest": rep}), encoding="utf-8")
            self.assertIsNone(r314.cursor_fetch_flag("2026-12-05", p))


if __name__ == "__main__":
    unittest.main()
