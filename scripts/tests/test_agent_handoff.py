"""4者の交代ログ（記録口・週次の集計・ホークの残量の読み）。ネット不要。"""
import base64
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_handoff_log as log  # noqa: E402
import agent_handoff_weekly as wk  # noqa: E402
import jarvis_ai_usage_snapshot as snap  # noqa: E402

NOW = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)  # 日曜 12:00 JST


class LogRowTests(unittest.TestCase):
    def test_handoff_row(self):
        a = log.parse_args(["--task", "S1", "--from", "hawk", "--to", "orca", "--model", "Claude Sonnet",
                            "--reason", "残量18%", "--test"])
        r = log.build_row(a, NOW)
        self.assertEqual(r["kind"], "handoff")
        self.assertEqual(r["from_agent"], "ホーク")
        self.assertEqual(r["to_agent"], "Orca")
        self.assertEqual(r["result"], "done")
        self.assertTrue(r["is_test"])
        self.assertTrue(r["idem_key"].endswith(":test"))

    def test_presence_row(self):
        r = log.build_row(log.parse_args(["--absent", "ジュゲム", "--reason", "枠切れ"]), NOW)
        self.assertEqual((r["kind"], r["from_agent"], r["result"]), ("presence", "ジュゲム", "absent"))
        self.assertNotIn("to_agent", r)

    def test_missing_fields(self):
        with self.assertRaises(ValueError):
            log.build_row(log.parse_args(["--task", "S1", "--from", "ホーク"]), NOW)
        with self.assertRaises(ValueError):
            log.build_row(log.parse_args(["--task", "S1", "--from", "ホーク", "--to", "番頭", "--result", "ok"]), NOW)

    def test_dry_run_does_not_post(self):
        self.assertEqual(log.main(["--task", "S2", "--from", "ホーク", "--to", "番頭", "--dry-run"]), 0)


def h(days_ago, reason, frm="ホーク", to="Orca", task="S1", result="done", test=False):
    return {"happened_at": (NOW - timedelta(days=days_ago)).isoformat(), "kind": "handoff", "task": task,
            "from_agent": frm, "to_agent": to, "reason": reason, "result": result, "is_test": test}


class WeeklyTests(unittest.TestCase):
    def test_zero(self):
        rep = wk.summarize([], NOW)
        self.assertEqual(rep["this_week"]["count"], 0)
        self.assertEqual(len(rep["weeks"]), wk.WEEKS)
        self.assertIn("0件", rep["suggestions"][0])

    def test_reason_numbers_merge_and_repeat(self):
        rows = [h(0, "残量18%"), h(1, "残量12%"), h(2, "残量5%"), h(1, "試し", test=True)]
        rep = wk.summarize(rows, NOW)
        self.assertEqual(rep["this_week"]["count"], 3)  # 試しは数えない
        self.assertEqual(rep["this_week"]["reasons"][0], {"reason": "残量N%", "count": 3})
        self.assertEqual(rep["repeats"][0]["reason"], "残量N%")
        self.assertIn("ホーク", rep["suggestions"][0])

    def test_two_weeks_in_a_row_and_failed(self):
        rows = [h(0, "締切に返事なし", frm="ジュゲム", to="番頭", task="食い違いチェック", result="failed"),
                h(8, "締切に返事なし", frm="ジュゲム", to="番頭")]
        rep = wk.summarize(rows, NOW)
        self.assertEqual(rep["repeats"][0]["prev_week"], 1)
        self.assertTrue(any("2週続けて" in s for s in rep["suggestions"]))
        self.assertTrue(any("うまくいかなかった" in s for s in rep["suggestions"]))
        self.assertLessEqual(len(rep["suggestions"]), 3)


class GrokUsageTests(unittest.TestCase):
    def _write(self, d: Path, name: str, body: dict):
        fn = base64.b32encode(name.encode()).decode().rstrip("=").lower() + ".blob"
        (d / fn).write_text(json.dumps(body), encoding="utf-8")

    def test_reads_weekly_cache(self):
        now = NOW.timestamp()
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            self._write(d, "sand.client.slice.account.x.usage.section-offer", {"x": 1})
            self._write(d, "sand.client.slice.account.x.weekly-usage.cache", {"schemaVersion": 3, "value": {
                "kind": "present", "reading": {"usage": {"percentUsed": 42.5, "nextResetMs": (now + 86400) * 1000},
                                               "readAtMs": (now - 600) * 1000}}})
            g = snap.read_grok_usage(now, d)
            self.assertEqual(g["used_percent"], 42.5)
            row = snap.grok_metric_row(g, now)
            self.assertEqual((row["metric"], row["entity"], row["recorded_at"]), ("ai_usage_now_pct", "grok_bot", "2026-12-06"))
            self.assertEqual(snap.read_grok_usage(now + 3 * 86400, d), None)  # 古い値は写さない

    def test_missing_dir(self):
        self.assertIsNone(snap.read_grok_usage(NOW.timestamp(), Path("/nonexistent/grok")))



class S1ArrivalTests(unittest.TestCase):
    def test_days_and_candidate(self):
        at = ["2026-12-06T02:08:00Z", "2026-12-06T03:24:00Z", "2026-11-30T02:07:00Z", "2026-11-29T02:40:00Z"]
        d = wk.s1_arrivals(at, NOW)
        self.assertEqual(len(d), 28)
        self.assertEqual(d[0], {"date": "2026-12-06", "weekday": "日", "count": 2, "first": "11:08", "last": "12:24"})
        gap = next(x for x in d if x["date"] == "2026-12-05")
        self.assertEqual((gap["count"], gap["first"], gap["last"]), (0, None, None))
        c = wk.s1_switch_candidate(d)
        self.assertEqual((c["latest_first"], c["candidate"], c["days_with_arrival"]), ("11:40", "12:10", 3))
        self.assertIsNone(wk.s1_switch_candidate(wk.s1_arrivals([], NOW)))


if __name__ == "__main__":
    unittest.main()
