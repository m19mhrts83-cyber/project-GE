"""週1の1問・見直し待ちの口の決まり。ネットワークは呼ばない。"""
import unittest
from datetime import date

from scripts.jarvis_decisions_review_due import is_due
from scripts.jarvis_owner_checkin import checkin_row, parse_alloc, parse_yes_no


class OwnerCheckinTest(unittest.TestCase):
    def test_alloc(self):
        self.assertEqual(parse_alloc("space=5,ai_team=20"), {"space": 5.0, "ai_team": 20.0})
        with self.assertRaises(ValueError):
            parse_alloc("tv=3")
        with self.assertRaises(ValueError):
            parse_alloc("space=999")

    def test_week_is_pulled_to_monday(self):
        row = checkin_row("2026-12-12", "space=5", "yes", "x")  # 土曜 → その週の月曜
        self.assertEqual(row["week_start"], "2026-12-07")
        self.assertIs(row["space_step"], True)
        self.assertIsNone(parse_yes_no(None))
        with self.assertRaises(ValueError):
            parse_yes_no("maybe")

    def test_review_due(self):
        today = date(2026, 12, 12)
        self.assertTrue(is_due({"review_on": "2026-12-12"}, today))
        self.assertFalse(is_due({"review_on": "2026-12-13"}, today))
        self.assertFalse(is_due({"review_on": "2026-12-01", "reviewed_on": "2026-12-05"}, today))
        self.assertFalse(is_due({}, today))


if __name__ == "__main__":
    unittest.main()
