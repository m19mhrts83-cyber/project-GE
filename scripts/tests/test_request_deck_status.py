"""依頼デッキ（アイテム519）: 状態キー・場面・まとめ押しの書き出し。外部には触れない（一時ファイルと差し替えだけ）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import request_deck_export as deck  # noqa: E402


def tmpfile(text: str, name: str = "f.json") -> Path:
    d = Path(tempfile.mkdtemp(prefix="deck-status-"))
    p = d / name
    p.write_text(text, encoding="utf-8")
    return p


class ScheduleWatchTest(unittest.TestCase):
    def test_counts_black_and_red(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        p = tmpfile(json.dumps({"checked_at": (now - timedelta(minutes=20)).isoformat(),
                                "counts": {"green": 10, "yellow": 4, "red": 2, "black": 1, "white": 3}}))
        r = deck.read_schedule_watch(p, now)
        self.assertEqual(r["value"], 3)
        self.assertEqual(r["detail"], "⚫1 🔴2")
        self.assertFalse(r["old"])

    def test_old_result_is_marked(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        p = tmpfile(json.dumps({"checked_at": (now - timedelta(hours=5)).isoformat(), "counts": {"red": 0, "black": 0}}))
        r = deck.read_schedule_watch(p, now)
        self.assertTrue(r["old"])
        self.assertEqual(deck.status_tone(r["value"], r["old"]), "neutral")

    def test_unreadable_is_none_not_zero(self):
        self.assertIsNone(deck.read_schedule_watch(Path("/nonexistent/x.json"))["value"])
        self.assertIsNone(deck.read_schedule_watch(tmpfile("{broken"))["value"])


class RedStreakTest(unittest.TestCase):
    def test_no_key_is_none(self):
        with mock.patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": ""}):
            self.assertIsNone(deck.read_red_streaks()["value"])

    def test_reads_over_line(self):
        body = json.dumps([{"value": json.dumps({"open": 5, "over_line": 2, "generated_at": "2026-12-22T01:00:00+00:00"}),
                            "updated_at": "2026-12-22T01:00:00+00:00"}]).encode()

        class Res:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *a):
                return body

        env = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy"}
        with mock.patch.dict(os.environ, env), mock.patch.object(deck.urllib.request, "urlopen", return_value=Res()):
            r = deck.read_red_streaks()
        self.assertEqual(r["value"], 2)
        self.assertEqual(r["detail"], "今赤5")

    def test_network_error_is_none(self):
        env = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy"}
        with mock.patch.dict(os.environ, env), mock.patch.object(deck.urllib.request, "urlopen", side_effect=OSError("x")):
            r = deck.read_red_streaks()
        self.assertIsNone(r["value"])
        self.assertEqual(r["error"], "OSError")


class StatusTest(unittest.TestCase):
    def test_tones_and_keys(self):
        keys = [{"kind": "item", "next": "owner"}, {"kind": "deal", "next": "owner"}, {"kind": "item", "next": "owner", "snoozed": True}]
        rows = deck.build_status(keys, 2, {"value": 0, "old": False}, {"value": None, "error": "NoKey"})
        by = {r["id"]: r for r in rows}
        self.assertEqual(by["owner_turn"]["tone"], "danger")
        self.assertEqual(by["owner_turn"]["detail"], "アイテム1・物件1")
        self.assertEqual(by["schedule_stopped"]["tone"], "success")
        self.assertEqual(by["red_streak"]["tone"], "neutral")
        self.assertEqual(by["red_streak"]["key"], "status:red_streak")
        self.assertTrue(by["red_streak"]["url"].endswith("/kpi/red"))


class MacroTest(unittest.TestCase):
    def test_defaults_pass_the_rule(self):
        self.assertEqual([m["id"] for m in deck.safe_macros()], [m["id"] for m in deck.MACROS])

    def test_forbidden_are_dropped(self):
        ok = {"id": "a", "label": "見回り", "steps": [{"open": "https://jarvis-dashboard-amber.vercel.app/kpi"}]}
        bad = [
            {**ok, "id": "b", "label": "承認まとめ"},
            {**ok, "id": "c", "note": "下書きを送信"},
            {**ok, "id": "d", "steps": [{"open": "https://x/削除"}]},
            {**ok, "id": "e", "label": "振込の確認"},
            {**ok, "id": "f", "steps": [{"tab": "money"}]},
            {**ok, "id": "g", "steps": [{"run": "x"}]},
            {**ok, "id": "h", "steps": []},
        ]
        self.assertEqual([m["id"] for m in deck.safe_macros([ok, *bad])], ["a"])

    def test_scenes_point_to_existing_macros_and_tabs(self):
        ids = {m["id"] for m in deck.MACROS}
        tabs = {c["id"] for c in deck.CATEGORIES}
        for s in deck.SCENES:
            self.assertTrue(set(s["macros"]) <= ids, s)
            self.assertIn(s["tab"], tabs)
            self.assertEqual(set(s["status"]), {"owner_turn", "schedule_stopped", "red_streak"})
        hours = set()
        for s in deck.SCENES:
            a, b = s["hours"]
            hours |= set(range(a, b)) if a <= b else set(range(a, 24)) | set(range(0, b))
        self.assertEqual(hours, set(range(24)))


class PressLogTest(unittest.TestCase):
    def test_candidates_need_three_days_and_skip_money(self):
        day = 86400 * 1000
        base = int(datetime(2026, 12, 1, 9, tzinfo=timezone.utc).timestamp() * 1000)
        lines = []
        for d in range(3):
            t = base + d * day
            lines += [{"key": "status:red_streak", "at": t}, {"key": "item:1", "at": t + 60_000},
                      {"key": "item:9", "at": t + 3_600_000}, {"key": "item:2", "at": t + 3_660_000}]
        lines.append({"key": "item:1", "at": base + 5 * day})  # 1回だけ
        p = tmpfile("\n".join(json.dumps(x) for x in lines) + "\nbroken\n", "press_log.jsonl")
        presses = deck.read_press_log(p, base + 6 * day)
        self.assertEqual(len(presses), 13)
        keys = {"item:1": {"short": "アイテム1", "category": "team"}, "item:9": {"category": "money"}, "item:2": {"category": "buy"}}
        c = deck.macro_candidates(presses, keys)
        self.assertEqual(c, [{"keys": ["status:red_streak", "item:1"], "days": 3, "labels": ["status:red_streak", "アイテム1"]}])

    def test_missing_log_is_empty(self):
        self.assertEqual(deck.read_press_log(Path("/nonexistent/press_log.jsonl")), [])


if __name__ == "__main__":
    unittest.main()
