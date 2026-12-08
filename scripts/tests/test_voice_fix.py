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


CTX = [
    {"id": 10, "wrong_text": "Zapier", "correct_text": "GitHub", "status": "confirmed", "word_only": True,
     "skip_if_near": ["IFTTT", "Zap"], "near_chars": 10},
    {"id": 11, "wrong_text": "Cloud", "correct_text": "Claude", "status": "proposed", "word_only": True},
    {"id": 12, "wrong_text": "m4a.py", "correct_text": "jarvis_transcribe_m4a.py", "status": "confirmed", "word_only": True},
]


class ContextTest(unittest.TestCase):
    def test_word_only(self):
        out, _ = vf.apply_text("iCloud と Cloud", CTX)
        self.assertEqual(out, "iCloud と Cloud〔→Claude?〕")

    def test_word_only_does_not_double_replace_path(self):
        out, _ = vf.apply_text("jarvis_transcribe_m4a.py と m4a.py", CTX)
        self.assertEqual(out, "jarvis_transcribe_m4a.py と jarvis_transcribe_m4a.py")

    def test_skip_if_near_counts_skipped_and_keeps_status(self):
        out, hits = vf.apply_text("Zapier と IFTTT を比べる。Zapierに上げて", CTX)
        self.assertEqual(out, "Zapier と IFTTT を比べる。GitHubに上げて")
        self.assertEqual((hits[0]["count"], hits[0]["skipped"]), (1, 1))
        self.assertEqual(CTX[0]["status"], "confirmed")

    def test_near_ignores_match_itself(self):
        out, _ = vf.apply_text("Zapier に上げた", CTX)  # skip 語 Zap は Zapier 自身の中なので数えない
        self.assertEqual(out, "GitHub に上げた")

    def test_url_and_code_protected(self):
        rows = [dict(CTX[0], skip_if_near=[])]
        text = "https://zapier.example/Zapier と `Zapier` と Zapier"
        out, _ = vf.apply_text(text, rows)
        self.assertEqual(out, "https://zapier.example/Zapier と `Zapier` と GitHub")

    def test_fix_text_read_failure_returns_original(self):
        orig = vf.fetch_rows
        vf.fetch_rows = lambda status=None: (_ for _ in ()).throw(RuntimeError("no key"))
        try:
            out, hits, err = vf.fix_text("Zapier")
        finally:
            vf.fetch_rows = orig
        self.assertEqual((out, hits), ("Zapier", []))
        self.assertIn("no key", err)



class CurateHookTest(unittest.TestCase):
    """714 議事録: Notion に載せる前に confirmed だけ置き換え、proposed は印なしで数える。"""

    def test_curate_voice_fix(self):
        import jarvis_meeting_minutes_curate as curate
        rows = [{"id": 1, "wrong_text": "AB", "correct_text": "XY", "status": "confirmed"},
                {"id": 2, "wrong_text": "CD", "correct_text": "EF", "status": "proposed"}]
        orig = vf.fetch_rows
        vf.fetch_rows = lambda status=None: rows
        try:
            body, title, v = curate._voice_fix("AB と CD", "[SB] AB の件", count=False, enabled=True)
        finally:
            vf.fetch_rows = orig
        self.assertEqual((body, title), ("XY と CD", "[SB] XY の件"))
        self.assertEqual(v["status"], "applied")
        self.assertEqual(v["proposed_seen"], ["CD→EF?×1"])
        self.assertEqual(curate._voice_fix("AB", "t", count=False, enabled=False)[0], "AB")

    def test_curate_unavailable_keeps_body(self):
        import jarvis_meeting_minutes_curate as curate
        orig = vf.fetch_rows
        vf.fetch_rows = lambda status=None: (_ for _ in ()).throw(RuntimeError("no key"))
        try:
            body, _, v = curate._voice_fix("AB", "t", count=False, enabled=True)
        finally:
            vf.fetch_rows = orig
        self.assertEqual((body, v["status"]), ("AB", "unavailable"))


class RealWordTest(unittest.TestCase):
    ROWS = [{"id": 20, "wrong_text": "Zapier", "correct_text": "GitHub", "status": "confirmed", "real_word": True, "word_only": True},
            {"id": 21, "wrong_text": "AB", "correct_text": "XY", "status": "confirmed"}]

    def test_real_word_confirmed_only_marked(self):
        out, hits = vf.apply_text("Zapier と AB", self.ROWS)
        self.assertEqual(out, "Zapier〔→GitHub?〕 と XY")
        self.assertEqual({h["wrong_text"]: h["replaced"] for h in hits}, {"Zapier": False, "AB": True})

    def test_real_word_marked_even_for_publishing(self):
        out, _ = vf.apply_text("Zapier と AB", self.ROWS, mark_proposed=False)
        self.assertEqual(out, "Zapier〔→GitHub?〕 と XY")


if __name__ == "__main__":
    unittest.main()
