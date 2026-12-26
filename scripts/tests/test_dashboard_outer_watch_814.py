"""814 外側の番人: 架空の値だけ。ネット・Slack には出ない。"""
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_dashboard_outer_watch_814 as w  # noqa: E402
import jarvis_dashboard_trial_814 as t  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 23, 7, 0, tzinfo=JST)


def meta(hours=3, **over):
    iso = (NOW - timedelta(hours=hours)).isoformat()
    d = {s["key"]: iso for s in t.SCREENS}
    d.update(over)
    return d


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def evaluate(m, reason="ok", team_hours=48):
    """/agent-team の同期時刻は架空のファイルで渡す（None＝ファイルなし）。"""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "agentTeamSyncState.json"
        if team_hours is not None:
            p.write_text(json.dumps({"checked_at": (NOW - timedelta(hours=team_hours)).isoformat()}),
                         encoding="utf-8")
        return w.evaluate(m, reason, NOW, p)


class AgentTeam(unittest.TestCase):
    def test_limit_is_8_days(self):
        self.assertFalse(evaluate(meta(), team_hours=24 * 8)["notify"])
        r = evaluate(meta(), team_hours=24 * 8 + 1)
        self.assertTrue(r["notify"])
        self.assertEqual(r["verdict"], t.STALE)
        self.assertIn("/agent-team", r["problems"][0])

    def test_unreadable_is_not_ok(self):
        r = evaluate(meta(), team_hours=None)
        self.assertTrue(r["notify"])
        self.assertEqual(r["verdict"], t.UNKNOWN)

    def test_message_points_to_the_broken_side(self):
        team_only = w.build_message(evaluate(meta(), team_hours=24 * 10))
        self.assertIn("agent-team-sync", team_only)
        self.assertNotIn("Mac の push", team_only)
        screens_only = w.build_message(evaluate(None, "鍵なし"))
        self.assertIn("Mac の push", screens_only)
        self.assertNotIn("agent-team-sync", screens_only)


class Evaluate(unittest.TestCase):
    def test_fresh_is_silent(self):
        r = evaluate(meta())
        self.assertEqual(r["verdict"], t.OK)
        self.assertFalse(r["notify"])

    def test_stale_notifies(self):
        old = (NOW - timedelta(hours=40)).isoformat()
        r = evaluate(meta(triage_pushed_at=old))
        self.assertTrue(r["notify"])
        self.assertIn("triage", r["problems"][0])

    def test_finance_40h_is_still_ok(self):
        old = (NOW - timedelta(hours=40)).isoformat()
        self.assertFalse(evaluate(meta(finance_pushed_at=old))["notify"])

    def test_limits_match_decision(self):
        for screen, hours, notify in (("triage", 29, False), ("triage", 31, True),
                                      ("finance", 47, False), ("finance", 49, True)):
            old = (NOW - timedelta(hours=hours)).isoformat()
            r = evaluate(meta(**{f"{screen}_pushed_at": old}))
            self.assertEqual(r["notify"], notify, f"{screen} {hours}h")

    def test_unreadable_is_not_ok(self):
        r = evaluate(None, "読めない:URLError")
        self.assertTrue(r["notify"])

    def test_missing_key_is_not_ok(self):
        m = meta()
        del m["cards_pushed_at"]
        self.assertTrue(evaluate(m)["notify"])

    def test_message_has_no_secret_shape(self):
        msg = w.build_message(evaluate(None, "鍵なし"))
        self.assertIn("🔴", msg)
        self.assertNotIn("http", msg)


class Fetch(unittest.TestCase):
    def test_no_secret(self):
        m, reason = w.fetch_sync_meta({})
        self.assertIsNone(m)
        self.assertIn("鍵なし", reason)

    def test_get_only_and_parse(self):
        seen = {}

        def opener(req, timeout):
            seen["method"] = req.get_method()
            seen["url"] = req.full_url
            return FakeResp(json.dumps([{"key": "triage_pushed_at", "value": "x",
                                         "updated_at": "2026-12-23T01:00:00.45606+00:00"}]).encode())

        m, reason = w.fetch_sync_meta({"JARVIS_SUPABASE_URL": "https://example.invalid",
                                       "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}, opener)
        self.assertEqual(seen["method"], "GET")
        self.assertIn("/rest/v1/sync_meta", seen["url"])
        self.assertEqual(reason, "ok")
        self.assertIn("2026-12-23T01:00:00", m["triage_pushed_at"])

    def test_failure_hides_reason_detail(self):
        def opener(req, timeout):
            raise OSError("secret-host")

        m, reason = w.fetch_sync_meta({"JARVIS_SUPABASE_URL": "https://example.invalid",
                                       "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}, opener)
        self.assertIsNone(m)
        self.assertNotIn("secret-host", reason)


if __name__ == "__main__":
    unittest.main()
