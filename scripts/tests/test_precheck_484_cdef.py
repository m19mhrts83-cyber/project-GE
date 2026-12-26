"""アイテム484: 定時 C〜F の事前チェック。各台本を「見送り・起こす・読めない」の3通りで確かめる（通信しない）。"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import precheck_ai_usage_window as au  # noqa: E402
import precheck_property_research_117 as p117  # noqa: E402
import precheck_room600_night as r600  # noqa: E402
import precheck_weekly_alive as wa  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = 1_800_000_000.0


class Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.dir = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, data):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p


# ---------------------------------------------------------------- C 利用枠の声かけ

class AiUsageWindowTest(Tmp):
    def usage(self, tool, used, hours):
        return str(self.write("u.json", {tool: {"weekly": {"used_percent": used, "resets_at_ts": NOW + hours * 3600},
                                                "age_min": 0}}))

    def test_claude_skip_when_reset_far(self):
        line, code = au.run("claude", within_hours=30, usage_json=self.usage("claude", 56, 39), now=NOW)
        self.assertEqual(code, 1)
        self.assertTrue(line.startswith("seen=1 new=0 tool=claude"))

    def test_claude_wake_within_30h(self):
        line, code = au.run("claude", within_hours=30, usage_json=self.usage("claude", 56, 20), now=NOW)
        self.assertEqual(code, 0)
        self.assertIn("seen=1 new=1", line)

    def test_codex_skip_when_left_15_or_less(self):
        line, code = au.run("codex", within_hours=30, min_left=15, usage_json=self.usage("codex", 85, 10), now=NOW)
        self.assertEqual(code, 1)
        _, code = au.run("codex", within_hours=30, min_left=15, usage_json=self.usage("codex", 84, 10), now=NOW)
        self.assertEqual(code, 0)

    def test_unreadable_wakes(self):
        line, code = au.run("claude", within_hours=30, usage_json=str(self.dir / "none.json"), now=NOW)
        self.assertEqual(code, 0)
        self.assertIn("error=", line)
        bad = str(self.write("e.json", {"claude": {"error": "まだ記録なし"}}))
        self.assertEqual(au.run("claude", within_hours=30, usage_json=bad, now=NOW)[1], 0)
        # 回復時刻を過ぎた古い値は判断できない＝起こす
        self.assertEqual(au.run("claude", within_hours=30, usage_json=self.usage("claude", 10, -1), now=NOW)[1], 0)

    def grok_dir(self, pct):
        name = base64.b32encode(b"x.weekly-usage.cache").decode().rstrip("=").lower() + ".blob"
        self.write(f"g/{name}", {"value": {"reading": {"usage": {"percentUsed": pct, "nextResetMs": NOW * 1000},
                                                      "readAtMs": NOW * 1000}}})
        return str(self.dir / "g")

    def test_grok_three_ways(self):
        self.assertEqual(au.run("grok", over_used=50, grok_dir=self.grok_dir(50), now=NOW)[1], 1)
        self.assertEqual(au.run("grok", over_used=50, grok_dir=self.grok_dir(50.5), now=NOW)[1], 0)
        line, code = au.run("grok", over_used=50, grok_dir=str(self.dir / "nothing"), now=NOW)
        self.assertEqual(code, 0)
        self.assertIn("error=grok_cache", line)

    def test_main_needs_a_line(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            au.main(["--tool", "claude"])


# ---------------------------------------------------------------- D 600室 夜の材料

def hb_ok(now):
    return {"heartbeat": {"last_run_at": (now - timedelta(minutes=20)).isoformat(), "result": "ok_none",
                          "source_errors": [], "open_unnotified": 0, "stuck_offers": []},
            "ledger": {"open": 0, "open_unnotified": 0}}


class Room600NightTest(Tmp):
    NOW = datetime(2026, 12, 21, 21, 30, tzinfo=JST)  # 月曜

    def fill(self, needs_decision=0):
        self.write("zaim_bank_sync.json", {"off_list": {"needs_decision": needs_decision}})
        for fname, _ in r600.FRESHNESS.values():
            p = self.write(fname, {})
            t = self.NOW.timestamp() - 3600
            os.utime(p, (t, t))

    def test_skip_quiet_night(self):
        self.fill()
        line, code = r600.run(now=self.NOW, state_dir=self.dir, status_fn=lambda: hb_ok(self.NOW))
        self.assertEqual(code, 1)
        self.assertEqual(line, "seen=6 new=0")

    def test_wake_on_red_or_ask(self):
        self.fill(needs_decision=1)
        st = hb_ok(self.NOW)
        st["ledger"]["open"] = 1
        line, code = r600.run(now=self.NOW, state_dir=self.dir, status_fn=lambda: st)
        self.assertEqual(code, 0)
        self.assertIn("red_open", line)
        self.assertIn("needs_decision", line)

    def test_wake_on_friday_and_stale(self):
        self.fill()
        fri = datetime(2026, 12, 25, 21, 30, tzinfo=JST)
        line, code = r600.run(now=fri, state_dir=self.dir, status_fn=lambda: hb_ok(fri))
        self.assertEqual(code, 0)
        self.assertIn("friday", line)
        old = self.NOW.timestamp() - 9 * 86400
        os.utime(self.dir / "ai_usage_weekly.json", (old, old))
        line, code = r600.run(now=self.NOW, state_dir=self.dir, status_fn=lambda: hb_ok(self.NOW))
        self.assertEqual(code, 0)
        self.assertIn("stale:611_ai_usage_weekly", line)

    def test_unreadable_wakes(self):
        def broken():
            raise ValueError("x")
        line, code = r600.run(now=self.NOW, state_dir=self.dir, status_fn=broken)
        self.assertEqual(code, 0)
        self.assertIn("error=red_watch,613_zaim_bank_sync", line)


# ---------------------------------------------------------------- E 週次の生存確認

class WeeklyAliveTest(Tmp):
    NOW = datetime(2026, 12, 25, 21, 20, tzinfo=JST)

    def watch(self, rows, checked=None, errors=None):
        return self.write("sw.json", {"checked_at": (checked or self.NOW - timedelta(minutes=10)).isoformat(),
                                      "errors": errors or {}, "rows": rows})

    ROWS = [{"id": "launchd:a", "label": "300 a", "status": "ok", "state": "green"},
            {"id": "orca:b", "label": "300 b", "status": "ok", "state": "yellow"},
            {"id": "gha:c", "label": "100 c", "status": "failed", "state": "red"}]

    def test_skip_when_room_all_ok(self):
        line, code = wa.run("300", path=self.watch(self.ROWS), now=self.NOW)
        self.assertEqual((line, code), ("seen=2 new=0 room=300", 1))
        self.assertEqual(wa.run("300", path=self.watch(self.ROWS), now=self.NOW, include_yellow=True)[1], 0)

    def test_wake_when_stopped(self):
        line, code = wa.run("100", path=self.watch(self.ROWS), now=self.NOW)
        self.assertEqual(code, 0)
        self.assertEqual(line, "seen=1 new=1 room=100 ids=gha:c")

    def test_unreadable_wakes(self):
        self.assertEqual(wa.run("300", path=self.dir / "none.json", now=self.NOW)[1], 0)
        line, code = wa.run("300", path=self.watch(self.ROWS, checked=self.NOW - timedelta(hours=5)), now=self.NOW)
        self.assertEqual(code, 0)
        self.assertIn("schedule_watch_stale", line)
        self.assertEqual(wa.run("300", path=self.watch(self.ROWS, errors={"gha": "x"}), now=self.NOW)[1], 0)
        self.assertIn("no_rows_for_room", wa.run("900", path=self.watch(self.ROWS), now=self.NOW)[0])


# ---------------------------------------------------------------- F 117 物件調査代行

class Fake117:
    def __init__(self, targets=(), pending=(), result="うまくいった", plan_error=None):
        self.targets, self.pending, self.result, self.plan_error = list(targets), list(pending), result, plan_error

    def load_plan(self):
        if self.plan_error:
            raise SystemExit(self.plan_error)
        return {"daily_limit": 5}

    def state_dir(self):
        return Path("/nonexistent")

    def read_json(self, path, default):
        return self.pending

    def step04_select(self, run, plan, limit):
        run["stages"]["n05"] = {"result": self.result, "skipped": {"dup": 2, "backlog": 0, "over_cap": 0},
                                "from_deals": {"found": len(self.targets), "skipped": {"researched": 3}}}
        return self.targets


class Research117Test(unittest.TestCase):
    def test_skip_when_nothing(self):
        self.assertEqual(p117.run(Fake117()), ("seen=5 new=0 pending=0", 1))

    def test_wake_with_candidate_or_pending(self):
        line, code = p117.run(Fake117(targets=[{"target_key": "a"}]))
        self.assertEqual((line, code), ("seen=6 new=1 pending=0", 0))
        self.assertEqual(p117.run(Fake117(pending=[{"x": 1}]))[1], 0)

    def test_unreadable_wakes(self):
        line, code = p117.run(Fake117(result="だめ"))
        self.assertEqual(code, 0)
        self.assertIn("error=candidates_unreadable", line)
        line, code = p117.run(Fake117(plan_error="担当表を読めない"))
        self.assertEqual(code, 0)
        self.assertIn("error=117_SystemExit", line)


if __name__ == "__main__":
    unittest.main()
