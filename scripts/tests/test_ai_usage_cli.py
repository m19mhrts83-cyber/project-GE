import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_usage_cli as c

NOW = 1795220000.0


def ev(ts, limit_id, primary, secondary):
    return json.dumps({"timestamp": ts, "payload": {"rate_limits": {
        "limit_id": limit_id, "primary": primary, "secondary": secondary}}})


class CodexTests(unittest.TestCase):
    def test_skips_null_premium_event_and_uses_codex_window(self):
        lines = [
            ev("2026-11-21T01:00:00Z", "codex", {"used_percent": 60.0, "resets_at": NOW + 3600},
               {"used_percent": 98.0, "resets_at": NOW + 99999}),
            ev("2026-11-21T02:00:00Z", "premium", None, None),  # 後ろにある空の枠は無視
        ]
        best, err = c.pick_codex([(lines, NOW)], NOW)
        self.assertEqual(best[0]["primary"]["used_percent"], 60.0)
        self.assertIsNone(err)

    def test_usage_limit_error_detected(self):
        lines = [json.dumps({"timestamp": "2026-11-21T03:00:00Z",
                             "msg": "hit your usage limit. try again at 2:20 AM."})]
        best, err = c.pick_codex([(lines, NOW)], NOW)
        self.assertIsNone(best)
        self.assertEqual(err["retry"], "2:20 AM")

    def test_read_codex_goes_past_many_null_files(self):
        with tempfile.TemporaryDirectory() as d:
            real = os.path.join(d, "real.jsonl")
            with open(real, "w") as fh:
                fh.write(ev("2026-11-21T01:00:00Z", "codex", {"used_percent": 42.0, "resets_at": NOW + 3600},
                            {"used_percent": 10.0, "resets_at": NOW + 99999}) + "\n")
            os.utime(real, (NOW - 3600, NOW - 3600))
            files = []
            for i in range(50):
                f = os.path.join(d, "null%d.jsonl" % i)
                with open(f, "w") as fh:
                    fh.write(json.dumps({"timestamp": "2026-11-21T05:00:00Z",
                                         "payload": {"rate_limits": None}}) + "\n")
                os.utime(f, (NOW - 10, NOW - 10))
                files.append(f)
            files.append(real)
            out = c.read_codex(NOW, files=files)
            self.assertEqual(out["five_hour"]["used_percent"], 42.0)

    def test_no_none_percent_text(self):
        out = {"codex": {"five_hour": {"used_percent": None, "resets_at_ts": None},
                         "weekly": {"used_percent": None, "resets_at_ts": None}, "age_min": 5}}
        text = c.render(out, NOW)
        self.assertNotIn("None", text)
        self.assertIn("読めない", text)


class DisplayTests(unittest.TestCase):
    def test_stale_marked_unusable(self):
        w = {"used_percent": 10, "resets_at_ts": NOW + 100}
        t = c.line_text("claude", [("5時間枠", w)], NOW, 3285)
        self.assertIn("古い", t)
        self.assertIn("割り振りに使えない", t)

    def test_limited_and_recovered(self):
        self.assertIn("制限中", c.window_text("週枠", {"used_percent": 100, "resets_at_ts": NOW + 100}, NOW, 1))
        self.assertIn("回復済み", c.window_text("週枠", {"used_percent": 100, "resets_at_ts": NOW - 100}, NOW, 1))

    def test_cursor_parse(self):
        r = c.parse_cursor({"billingCycleEnd": "1796537629000", "planUsage": {"totalPercentUsed": 100},
                            "displayMessage": "x"})
        self.assertEqual(r["used_percent"], 100)
        self.assertEqual(r["resets_at_ts"], 1796537629)



class LiveReadTests(unittest.TestCase):
    CLAUDE_RESP = {"rate_limits_available": True, "rate_limits": {
        "five_hour": {"utilization": 0, "resets_at": None},
        "seven_day": {"utilization": 40, "resets_at": "2026-12-01T22:00:00.5+00:00"},
        "limits": [{"kind": "weekly_scoped", "percent": 9, "resets_at": "2026-12-01T22:00:00+00:00",
                    "scope": {"model": {"display_name": "M"}}}],
        "spend": {"used": {"amount_minor": 1}}}}

    @staticmethod
    def _boom():
        raise RuntimeError("だめ")

    def _saved(self, d, age_min):
        p = os.path.join(d, "claude.json")
        with open(p, "w") as fh:
            json.dump({"saved_at": NOW - age_min * 60, "rate_limits": {
                "seven_day": {"used_percentage": 10, "resets_at": NOW + 999}}}, fh)
        return p

    def test_claude_parse_keeps_only_windows(self):
        rl = c.parse_claude_usage(self.CLAUDE_RESP)
        self.assertEqual(sorted(rl), ["five_hour", "seven_day", "seven_day_model"])
        self.assertEqual(rl["seven_day_model"]["label"], "M")
        self.assertIsInstance(rl["seven_day"]["resets_at"], float)
        with self.assertRaises(RuntimeError):
            c.parse_claude_usage({"rate_limits_available": False})

    def test_claude_live_replaces_old_record(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._saved(d, 600)
            out = c.read_claude(NOW, p, live=lambda: c.parse_claude_usage(self.CLAUDE_RESP))
            self.assertEqual((out["weekly"]["used_percent"], out["age_min"]), (40, 0))

    def test_claude_fresh_record_is_not_refetched(self):
        with tempfile.TemporaryDirectory() as d:
            out = c.read_claude(NOW, self._saved(d, 3), live=self._boom)
            self.assertNotIn("live_error", out)

    def test_claude_live_failure_keeps_old_record_and_says_why(self):
        with tempfile.TemporaryDirectory() as d:
            out = c.read_claude(NOW, self._saved(d, 600), live=self._boom)
            self.assertEqual(out["age_min"], 600)
            text = c.render({"claude": out}, NOW)
            self.assertIn("割り振りに使えない", text)
            self.assertIn("直接読めなかった", text)
            missing = c.read_claude(NOW, os.path.join(d, "none.json"), live=self._boom)
            self.assertIn("直接も読めない", missing["error"])

    def test_codex_live_and_limit(self):
        res = {"ordinaryUsageAllowed": False, "rateLimits": {
            "primary": {"usedPercent": 100, "resetsAt": NOW + 60},
            "secondary": {"usedPercent": 20, "resetsAt": NOW + 999}, "rateLimitReachedType": "rate_limit_reached"}}
        out = c.read_codex(NOW, files=[], live=lambda: c.parse_codex_live(res))
        self.assertEqual((out["weekly"]["used_percent"], out["age_min"], out["limited"]), (20, 0, True))
        self.assertIn("制限中", c.render({"codex": out}, NOW))

    def test_codex_live_failure_falls_back_to_logs(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.jsonl")
            with open(f, "w") as fh:
                fh.write(ev("2026-11-21T01:00:00Z", "codex", {"used_percent": 42.0, "resets_at": NOW + 3600},
                            {"used_percent": 10.0, "resets_at": NOW + 99999}) + "\n")
            out = c.read_codex(NOW, files=[f], live=self._boom)
            self.assertEqual(out["five_hour"]["used_percent"], 42.0)
            self.assertIn("だめ", out["live_error"])
        self.assertIn("直接も読めない", c.read_codex(NOW, files=[], live=self._boom)["error"])

    def test_cli_env_drops_api_key(self):
        os.environ["ANTHROPIC_API_KEY"] = "x"
        try:
            self.assertNotIn("ANTHROPIC_API_KEY", c._cli_env())
        finally:
            del os.environ["ANTHROPIC_API_KEY"]

    def test_json_rpc_waits_for_matching_reply(self):
        script = "import sys,json\nfor l in sys.stdin:\n print('noise');print(json.dumps({'id':json.loads(l)['id']}),flush=True)"
        with tempfile.TemporaryDirectory() as d:
            old, c.STATE_DIR = c.STATE_DIR, d
            try:
                r = c._json_rpc([sys.executable, "-c", script], [({"id": 7}, lambda x: x.get("id") == 7)])
                self.assertEqual(r, [{"id": 7}])
                with self.assertRaises(RuntimeError):
                    c._json_rpc([sys.executable, "-c", "pass"], [({"id": 1}, lambda x: True)], timeout=5)
            finally:
                c.STATE_DIR = old


class CursorTokenExpiryTest(unittest.TestCase):
    @staticmethod
    def _jwt(exp):
        import base64
        b = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
        return f"{b({'alg': 'none'})}.{b({'exp': exp})}.sig"

    def test_fresh_token_not_expiring(self):
        self.assertFalse(c._cursor_token_expiring(self._jwt(2000), now=1000))

    def test_near_expiry_is_expiring(self):
        self.assertTrue(c._cursor_token_expiring(self._jwt(1100), now=1000))

    def test_expired_is_expiring(self):
        self.assertTrue(c._cursor_token_expiring(self._jwt(900), now=1000))

    def test_unreadable_token_is_expiring(self):
        self.assertTrue(c._cursor_token_expiring("opaque-token", now=1000))


class CursorFallbackTest(unittest.TestCase):
    """2026-12-27: cursor-agent のログインが消え、月枠が丸ごと「読めない」になった件。"""
    SEEN = 1798243211  # 2026-12-26T09:00:11+09:00
    STATE = {"total_pct_used": 84.0, "auto_fetched_at": "2026-12-26T09:00:11+0900", "billing_cycle_end": "2027-01-06"}

    @staticmethod
    def _logged_out():
        raise RuntimeError("キーチェーンに Cursor ログインなし")

    def _read(self, state, now, live=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w") as fh:
                json.dump(state, fh)
            return c.read_cursor_monthly(now, live=live or self._logged_out, path=p)

    def test_live_wins(self):
        out = self._read(self.STATE, self.SEEN + 60, live=lambda: {"used_percent": 10, "resets_at_ts": 1})
        self.assertEqual((out["monthly"]["used_percent"], out["age_min"], "live_error" in out), (10, 0, False))

    def test_falls_back_with_age_and_reason(self):
        now = self.SEEN + 40 * 3600
        out = self._read(self.STATE, now)
        self.assertEqual((out["monthly"]["used_percent"], out["age_min"]), (84.0, 2400))
        text = c.render({"cursor": out}, now)
        self.assertIn("割り振りに使えない", text)
        self.assertIn("ログインなし", text)

    def test_no_usable_record_keeps_error(self):
        for state, now in ((self.STATE, self.SEEN + 12 * 86400),  # 請求月が替わった後
                           ({k: v for k, v in self.STATE.items() if k != "total_pct_used"}, self.SEEN + 60), ([], self.SEEN)):
            with self.assertRaisesRegex(RuntimeError, "ログインなし"):
                self._read(state, now)

    def test_old_record_is_refreshed_by_web(self):
        now = c.time.time()
        def st(age_h, pct):
            t = c.datetime.datetime.fromtimestamp(now - age_h * 3600, c.datetime.timezone.utc)
            return {"total_pct_used": pct, "auto_fetched_at": t.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "billing_cycle_end": (t + c.datetime.timedelta(days=9)).date().isoformat()}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "s.json")
            calls = []

            def web():
                calls.append(1)
                p.write_text(json.dumps(st(0, 85.0)))
            for before in (st(12, 84.0), {}):
                p.write_text(json.dumps(before))
                out = c.read_cursor_monthly(now, live=self._logged_out, path=str(p), web=web)
                self.assertEqual((out["monthly"]["used_percent"], out["age_min"]), (85.0, 0))
            c.read_cursor_monthly(now, live=self._logged_out, path=str(p), web=web)  # 新しい控えは使い回す
            self.assertEqual(len(calls), 2)

            def broken():
                raise RuntimeError(c.CURSOR_WEB_LOGIN_HINT)
            p.write_text(json.dumps(st(12, 84.0)))
            text = c.render({"cursor": c.read_cursor_monthly(now, live=self._logged_out, path=str(p), web=broken)}, now)
            for want in ("割り振りに使えない", "84%", "cursor-agent login", "jarvis_cursor_usage_fetch.py --login"):
                self.assertIn(want, text)

    def test_refresh_reports_failure_and_waits(self):
        with tempfile.TemporaryDirectory() as d:
            s = Path(d, "f.py")

            def run(status, **kw):
                s.write_text(f"print('{{\"status\": {{\"summary\": {status}}}}}')")
                c.refresh_cursor_web(script=str(s), python=sys.executable, state_dir=d, **kw)
            run(200)
            with self.assertRaisesRegex(RuntimeError, "--login"):
                run(401)
            with self.assertRaisesRegex(RuntimeError, "30分は待つ"):
                run(200)
            os.remove(Path(d, "cursor_web_failed"))
            s.write_text("import time; time.sleep(30)")
            with self.assertRaisesRegex(RuntimeError, "--login"):
                c.refresh_cursor_web(script=str(s), python=sys.executable, state_dir=d, timeout=0.5)

if __name__ == "__main__":
    unittest.main()
