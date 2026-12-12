"""611 使用量の見張り（ネット不要の部分）。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_ai_usage_watch as w  # noqa: E402

NOW = 1795350000.0  # 2026-11-22 頃
H, DAY = 3600, 86400


def row(agent, window, pct, reset_in, *, age=0, stale=False, note=None, label=None):
    return {"agent": agent, "window": window, "label": label or window, "used_percent": pct,
            "resets_at": w.iso(NOW + reset_in), "observed_at": w.iso(NOW - age * 60), "age_min": age,
            "stale": stale, "reset_passed": reset_in <= 0, "note": note}


def keys(alerts):
    return sorted(a["key"] for a in alerts)


class LiveTests(unittest.TestCase):
    def test_quiet_when_healthy(self):
        rows = [row("claude", "weekly", 30, 4 * DAY), row("claude", "five_hour", 20, H),
                row("codex", "weekly", 20, 5 * DAY), row("cursor", "monthly", 40, 10 * DAY)]
        self.assertEqual(w.judge_live(rows, NOW), [])

    def test_read_error_is_fetch_failure_with_login_command(self):
        rows = [{"agent": "codex", "window": "error", "note": "RuntimeError: x"}]
        a = w.judge_live(rows, NOW)[0]
        self.assertEqual(a["key"], "fetch:codex")
        self.assertEqual(a["cmd"], "codex login")

    def test_old_local_record_after_live_failure(self):
        note = "直接読めず手元の記録（RuntimeError: 25秒で返事なし）"
        rows = [row("claude", "five_hour", 10, H, age=600, stale=True, note=note),
                row("claude", "weekly", 10, 3 * DAY, age=600, stale=True, note=note)]
        self.assertEqual(keys(w.judge_live(rows, NOW)), ["fetch:claude"])  # 1者1件にまとめる

    def test_pace_over_runs_out_before_reset(self):
        # 週の約43%経過（残り4日）で 70% → 回復前に使い切る
        a = w.judge_live([row("claude", "weekly", 70, 4 * DAY)], NOW)
        self.assertEqual(keys(a), ["pace:claude:weekly"])
        self.assertIn("切れる見込み", a[0]["what"])

    def test_pace_not_early_in_period(self):
        self.assertEqual(w.judge_live([row("claude", "weekly", 30, 6.5 * DAY)], NOW), [])

    def test_codex_policy_line(self):
        a = w.judge_live([row("codex", "weekly", 92, 2 * DAY)], NOW)
        self.assertEqual(keys(a), ["policy:codex"])
        self.assertIn("ジュゲム専用", a[0]["next"])

    def test_cursor_no_pace_but_out_is_noted(self):
        self.assertEqual(w.judge_live([row("cursor", "monthly", 80, 20 * DAY)], NOW), [])
        self.assertEqual(keys(w.judge_live([row("cursor", "monthly", 100, 5 * DAY)], NOW)), ["policy:cursor"])

    def test_five_hour_high(self):
        self.assertEqual(keys(w.judge_live([row("claude", "five_hour", 95, H)], NOW)), ["five:claude:five_hour"])


class CursorWebTests(unittest.TestCase):
    def test_login_expired(self):
        st = {"auto_fetched_at": "2026-11-14T09:00:00+0900",
              "last_fetch_error": {"at": "2026-11-21T09:00:00+0900", "status": {"summary": 401, "grok": 401}}}
        a = w.judge_cursor_web(st, NOW)[0]
        self.assertEqual(a["key"], "fetch:cursor_web")
        self.assertIn("ログイン切れ", a["what"])
        self.assertIn("--login", a["cmd"])

    def test_stale_without_error(self):
        st = {"auto_fetched_at": w.iso(NOW - 10 * DAY)}
        self.assertEqual(keys(w.judge_cursor_web(st, NOW)), ["stale:cursor_web"])

    def test_ok(self):
        self.assertEqual(w.judge_cursor_web({"auto_fetched_at": w.iso(NOW - 2 * DAY)}, NOW), [])


class GrokTests(unittest.TestCase):
    def g(self, pct, age_h=1, reset_in=3 * DAY):
        return [{"source": "Grok Bot アプリ", "used_percent": pct, "observed_ts": NOW - age_h * H,
                 "resets_at_ts": NOW + reset_in}]

    def test_old_value_is_stale_not_policy(self):
        # 11/21 の 100% が2週間出ていた件: 古い値は方針の線に使わず「古い」と出す
        a = w.judge_grok(self.g(100, age_h=14 * 24), NOW)
        self.assertEqual(keys(a), ["stale:grok"])

    def test_stages(self):
        a20 = w.judge_grok(self.g(82), NOW)[0]
        a10 = w.judge_grok(self.g(93), NOW)[0]
        self.assertEqual((a20["key"], a20["stage"]), ("policy:grok", "remain20"))
        self.assertEqual((a10["key"], a10["stage"]), ("policy:grok", "remain10"))

    def test_muted_before_reset(self):
        # 12/12 松野さん: 回復まで24時間を切ったら 20%・10% もペースも出さない
        self.assertEqual(w.judge_grok(self.g(93, reset_in=23 * H), NOW), [])
        self.assertEqual(w.judge_grok(self.g(82, reset_in=10 * H), NOW), [])
        self.assertEqual(w.judge_grok(self.g(99, reset_in=12 * H), NOW), [])
        self.assertEqual(w.judge_grok(self.g(93, reset_in=25 * H), NOW)[0]["stage"], "remain10")

    def test_pace_still_shown_before_mute(self):
        # 経過60%で使用75% → 1.25倍。回復まで2.8日なのでペースは出る
        a = w.judge_grok(self.g(75, reset_in=int(2.8 * DAY)), NOW)
        self.assertEqual(keys(a), ["pace:grok:weekly"])

    def test_stale_still_shown_before_reset(self):
        a = w.judge_grok(self.g(50, age_h=72, reset_in=10 * H), NOW)
        self.assertEqual(keys(a), ["stale:grok"])

    def test_freshest_reading_wins(self):
        rs = self.g(100, age_h=300) + self.g(30, age_h=2, reset_in=5 * DAY)
        self.assertEqual(w.judge_grok(rs, NOW), [])


class PlanTests(unittest.TestCase):
    A = w.alert("fetch:cursor_web", "fetch", "cursor_web", "x", "y")

    def test_once_a_day_then_recovery(self):
        st = {}
        p = w.plan(st, [self.A], NOW)
        self.assertEqual(len(p["post"]), 1)
        st = w.apply_plan(st, [self.A], p, NOW, posted_ok=True)
        # 同じ日のうち（2時間後）: 出さない
        p2 = w.plan(st, [self.A], NOW + 2 * H)
        self.assertEqual(p2["post"], [])
        st = w.apply_plan(st, [self.A], p2, NOW + 2 * H, posted_ok=True)
        # 翌日: もう一度
        self.assertEqual(len(w.plan(st, [self.A], NOW + 30 * H)["post"]), 1)
        # 直った: 復旧1行・events に時間
        p3 = w.plan(st, [], NOW + 30 * H)
        self.assertEqual(p3["recovered"][0]["duration_min"], 30 * 60)
        self.assertIn("復旧", w.render_post(p3, NOW + 30 * H))
        st = w.apply_plan(st, [], p3, NOW + 30 * H, posted_ok=True)
        self.assertEqual(st["active"], {})
        self.assertEqual(st["events"][-1]["key"], "fetch:cursor_web")

    def test_stage_up_reposts_same_day(self):
        a20 = w.alert("policy:grok", "policy", "grok", "x", "y", stage="remain20")
        a10 = dict(a20, stage="remain10")
        st = w.apply_plan({}, [a20], w.plan({}, [a20], NOW), NOW, posted_ok=True)
        self.assertEqual(len(w.plan(st, [a10], NOW + H)["post"]), 1)
        self.assertEqual(w.plan(st, [a20], NOW + H)["post"], [])

    def test_failed_post_retries(self):
        p = w.plan({}, [self.A], NOW)
        st = w.apply_plan({}, [self.A], p, NOW, posted_ok=False)
        self.assertEqual(len(w.plan(st, [self.A], NOW + H)["post"]), 1)

    def test_post_has_command_block(self):
        a = w.alert("fetch:cursor_web", "fetch", "cursor_web", "取得失敗", "再ログイン", cmd=w.FETCH_CMD)
        text = w.render_post(w.plan({}, [a], NOW), NOW)
        self.assertIn(f"```{w.FETCH_CMD}```", text)
        self.assertNotIn("KEY", text)


class DecisionTests(unittest.TestCase):
    def test_alert_rows_are_bot_and_idempotent(self):
        p = w.plan({}, [w.alert("policy:codex", "policy", "codex", "残り8%", "振らない", stage="low10")], NOW)
        r1 = w.decision_rows(p, NOW)[0]
        r2 = w.decision_rows(p, NOW + 30)[0]
        self.assertEqual(r1["surface"], "ai_usage_watch")
        self.assertEqual(r1["payload"]["decided_by"], "bot")
        self.assertEqual(r1["payload"]["idem_key"], r2["payload"]["idem_key"])

    def test_respond_owner_vs_bot(self):
        st = {"active": {"fetch:cursor_web": {"kind": "fetch", "agent": "cursor_web", "since": "x"}}}
        o = w.respond_row("fetch:cursor_web", "owner", "再ログインした", None, st, NOW)
        b = w.respond_row("fetch:cursor_web", "大佐", "工兵を Cursor から Claude へ替えた", None, st, NOW)
        self.assertEqual(o["payload"]["decided_by"], "owner")
        self.assertEqual(b["payload"]["decided_by"], "bot")
        self.assertEqual(b["payload"]["actor"], "大佐")
        self.assertIsNone(o["note"])  # 理由は補作しない


class WeeklyTests(unittest.TestCase):
    def test_summary(self):
        def r(action, key, t, since, **pl):
            return {"action": action, "target_id": key, "decided_at": w.iso(t),
                    "payload": {"since": w.iso(since), "day": w.day_of(t), **pl}}
        rows = [
            r("alert", "fetch:cursor_web", NOW - 10 * DAY, NOW - 10 * DAY),  # 先週
            r("alert", "fetch:cursor_web", NOW - 3 * DAY, NOW - 3 * DAY),
            r("recovered", "fetch:cursor_web", NOW - 2 * DAY, NOW - 3 * DAY, duration_min=1440),
            r("alert", "pace:claude:weekly", NOW - 1 * DAY, NOW - 1 * DAY),
        ]
        rep = w.weekly_summary(rows, NOW)
        self.assertEqual(rep["alerts"]["episodes"], 2)
        self.assertEqual(rep["recovery"]["median_min"], 1440)
        self.assertIn("fetch:cursor_web", rep["repeats"])
        self.assertTrue(any("Chrome 取得" in s for s in rep["suggestions"]))
        self.assertIn("警告 2件", w.render_weekly(rep))

    def test_open_long_skips_planned_cursor_out(self):
        def r(key, since, stage=None):
            return {"action": "alert", "target_id": key, "decided_at": w.iso(NOW - DAY),
                    "payload": {"since": w.iso(since), "day": w.day_of(NOW - DAY), "stage": stage}}
        rep = w.weekly_summary([r("policy:cursor", NOW - 5 * DAY, "out")], NOW)
        self.assertFalse(any("3日以上" in s for s in rep["suggestions"]))
        rep = w.weekly_summary([r("fetch:codex", NOW - 5 * DAY)], NOW)
        self.assertTrue(any("3日以上" in s for s in rep["suggestions"]))

    def test_zero(self):
        rep = w.weekly_summary([], NOW)
        self.assertEqual(rep["suggestions"], ["警告0件。閾値・手順は今のまま"])


class ScreenTests(unittest.TestCase):
    def test_screen_stale(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "last.json"
            p.write_text(json.dumps({"pushed_at": NOW - 8 * H}))
            self.assertEqual(keys(w.judge_screen(NOW, p)), ["screen:ai_usage_now"])
            p.write_text(json.dumps({"pushed_at": NOW - H}))
            self.assertEqual(w.judge_screen(NOW, p), [])


if __name__ == "__main__":
    unittest.main()
