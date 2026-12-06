import json
import shutil
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_uiux_week as w  # noqa: E402

CARD = {
    "apps": [{"key": "dashboard"}, {"key": "kurashift"}, {"key": "loopware"}],
    "evaluations": [{"date": "2026-11-13", "improvements": {
        "dashboard": [{"axis": "focus", "gap": "g1", "next": "n1"},
                      {"axis": "clarity", "gap": "g2", "next": "n2", "status": "done", "done_on": "2026-12-01"}],
        "kurashift": [{"axis": "visual", "gap": "g3", "next": "n3"}],
        "loopware": [],
    }}],
}


class WeekTest(unittest.TestCase):
    def test_week_of_month(self):
        self.assertEqual(w.week_of_month(date(2026, 12, 1)), 1)
        self.assertEqual(w.week_of_month(date(2026, 12, 7)), 2)
        self.assertEqual(w.week_of_month(date(2026, 12, 14)), 3)
        self.assertEqual(w.week_of_month(date(2026, 12, 21)), 4)
        self.assertEqual(w.week_of_month(date(2026, 12, 28)), 5)

    def test_first_run_override_only_first_week(self):
        self.assertEqual(w.pick(date(2026, 12, 7), CARD)["app"], "dashboard")
        self.assertEqual(w.pick(date(2026, 12, 9), CARD)["app"], "dashboard")
        self.assertEqual(w.pick(date(2026, 12, 14), CARD)["app"], "loopware")

    def test_regular_weeks(self):
        self.assertEqual(w.pick(date(2027, 1, 4), CARD)["app"], "kurashift")  # 第2週
        self.assertEqual(w.pick(date(2027, 1, 11), CARD)["app"], "loopware")
        self.assertEqual(w.pick(date(2027, 1, 18), CARD)["mode"], "rescore")

    def test_pending_skips_done(self):
        r = w.pick(date(2026, 12, 7), CARD)
        self.assertEqual([p["axis"] for p in r["pending"]], ["focus"])
        self.assertEqual(r["pending"][0]["status"], "todo")

    def test_mark_done_and_cli(self):
        tmp = Path(__file__).parent / "_uiux_week_tmp.json"
        try:
            tmp.write_text(json.dumps(CARD, ensure_ascii=False), encoding="utf-8")
            rc = w.main(["mark", "--scorecard", str(tmp), "--app", "dashboard", "--axis", "focus",
                         "--status", "done", "--pr", "https://example.com/pr/1", "--date", "2026-12-10"])
            self.assertEqual(rc, 0)
            data = json.loads(tmp.read_text(encoding="utf-8"))
            m = data["evaluations"][0]["improvements"]["dashboard"][0]
            self.assertEqual((m["status"], m["done_on"], m["pr"]), ("done", "2026-12-10", "https://example.com/pr/1"))
            self.assertEqual(w.pending(data, "dashboard"), [])
        finally:
            tmp.unlink(missing_ok=True)

    def test_mark_unknown_axis(self):
        with self.assertRaises(SystemExit):
            w.mark(json.loads(json.dumps(CARD)), "dashboard", "nope", "done", None, "2026-12-10")

    def test_real_scorecard_pick(self):
        r = w.pick(date(2026, 12, 7), w.load())
        self.assertEqual(r["app"], "dashboard")
        self.assertTrue(r["pending"])


if __name__ == "__main__":
    unittest.main()
