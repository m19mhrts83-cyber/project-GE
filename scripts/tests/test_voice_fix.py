import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_fix as vf  # noqa: E402

ROWS = [
    {"id": 1, "wrong_text": "ABさん", "correct_text": "XYさん", "status": "confirmed"},
    {"id": 2, "wrong_text": "AB", "correct_text": "QQ", "status": "proposed"},
    {"id": 3, "wrong_text": "CD", "correct_text": "EF", "status": "proposed"},
    {"id": 4, "wrong_text": "CD", "correct_text": "GH", "status": "proposed"},
    {"id": 5, "wrong_text": "ZZ", "correct_text": "YY", "status": "rejected"},
    {"id": 6, "wrong_text": "XY", "correct_text": "NO", "status": "confirmed"},
]


class ApplyTest(unittest.TestCase):
    def test_confirmed_replaced_longest_first(self):
        out, hits = vf.apply_text("ABさんと話した", ROWS)
        self.assertEqual(out, "XYさんと話した")  # 置き換え後の XY を再度置き換えない
        self.assertEqual(hits[0]["status"], "confirmed")

    def test_proposed_only_marked_with_all_candidates(self):
        out, _ = vf.apply_text("AB と CD", ROWS)
        self.assertEqual(out, "AB〔→QQ?〕 と CD〔→EF／GH?〕")

    def test_rejected_ignored(self):
        out, hits = vf.apply_text("ZZ", ROWS)
        self.assertEqual((out, hits), ("ZZ", []))

    def test_count(self):
        _, hits = vf.apply_text("ABさん ABさん", ROWS)
        self.assertEqual(hits[0]["count"], 2)

    def test_empty_dict(self):
        self.assertEqual(vf.apply_text("abc", []), ("abc", []))


class MiscTest(unittest.TestCase):
    def test_output_path_keeps_original(self):
        self.assertEqual(vf.output_path(Path("a/議事録.md")), Path("a/議事録.voicefix.md"))

    def test_lookup_both_sides(self):
        self.assertEqual([r["id"] for r in vf.lookup_rows("XY", ROWS)], [1, 6])

    def test_normalize(self):
        r = vf.normalize_row({"wrong": "a", "correct": "b", "status": "confirmed"})
        self.assertEqual(r["confirmed_by"], "matsuno")
        with self.assertRaises(ValueError):
            vf.normalize_row({"wrong": "a", "correct": "a"})
        with self.assertRaises(ValueError):
            vf.normalize_row({"wrong": "a", "correct": "b", "kind": "x"})


if __name__ == "__main__":
    unittest.main()
