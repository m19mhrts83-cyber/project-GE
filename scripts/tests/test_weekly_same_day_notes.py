"""家族週報とアドバイザー週次が、同じ日の2つ目のノート（_2）も読むこと。中身は架空。"""
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_advisor_weekly_pack as advisor
import jarvis_family_journal_weekly as family

DAY = datetime(2030, 1, 9, tzinfo=family.JST)
END = datetime(2030, 1, 11, tzinfo=family.JST)


class SameDayNotes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "01_Journaling" / "★Journal"
        (self.root / "2030-01").mkdir(parents=True)

    def note(self, name, text):
        (self.root / "2030-01" / name).write_text(text, encoding="utf-8")

    def test_family_merges_both_notes_into_one_day(self):
        self.note("2030-01-09.md", "架空の朝の記録。睡眠は足りた。")
        self.note("2030-01-09_2.md", "## 本日の生ログ\n架空の夜の記録。塾の話。\n")
        with patch.object(family, "JOURNAL_ROOT", self.root):
            md = family.build_pack(7, END)["markdown"]
        self.assertIn("架空の朝の記録", md)
        self.assertIn("架空の夜の記録", md)
        self.assertIn("QOL:睡眠,塾", md)
        self.assertEqual(md.count("## 2030-01-09"), 1)
        self.assertIn("取得日数: 1 / 対象 7 日", md)

    def test_family_reads_second_note_even_without_first(self):
        self.note("2030-01-09_2.md", "架空の夜の記録。")
        md = family.build_pack(7, END, journal_root=self.root)["markdown"]
        self.assertIn("架空の夜の記録", md)

    def test_family_empty_first_note_does_not_hide_second(self):
        self.note("2030-01-09.md", "\n")
        self.note("2030-01-09_2.md", "架空の夜の記録。")
        md = family.build_pack(7, END, journal_root=self.root)["markdown"]
        self.assertIn("架空の夜の記録", md)
        self.assertIn("取得日数: 1 / 対象 7 日", md)

    def test_family_day_limit_is_shared(self):
        rows = [family.extract_day_digest(t, DAY) for t in ("短い記録", "長" * 5000)]
        out = family.merge_day_digests(rows)["excerpt"]
        self.assertTrue(out.startswith("短い記録"))
        self.assertLessEqual(len(out), family.PER_DAY_MAX)
        self.assertGreater(len(out), family.PER_DAY_MAX - 60)

    def test_family_single_note_is_unchanged(self):
        row = family.extract_day_digest("架空の記録", DAY)
        self.assertIs(family.merge_day_digests([row]), row)

    def test_advisor_reads_all_same_day_notes(self):
        self.note("2030-01-09.md", "first-note")
        self.note("2030-01-09_2.md", "second-note")
        self.note("2030-01-09_3.md", "third-note")
        with patch.object(advisor, "JOURNAL_ROOT", self.root):
            text = advisor.journal_text(date(2030, 1, 5), date(2030, 1, 11))
        self.assertEqual(text, "first-note\nsecond-note\nthird-note")


if __name__ == "__main__":
    unittest.main()
