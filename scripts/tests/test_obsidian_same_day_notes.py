"""同じ日に iPhone と ChatGPT の両方で書いた時、どちらも消えない（アイテム837）。Drive は偽物。"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_dashboard_lanes as lanes  # noqa: E402
import jarvis_glucon_journal_sync as glucon  # noqa: E402
import jarvis_obsidian_ogd_pull as pull  # noqa: E402
import jarvis_obsidian_ogd_retag as retag  # noqa: E402
import jarvis_quiet_edge_journal_sync as quiet  # noqa: E402
import jarvis_weekly_review_314 as weekly  # noqa: E402

DAY = "01_Journaling/★Journal/2026-12/2026-12-31"
RID = "745b07d2-9a30-4cc7-b7cf-9110c14f8e64"
REVIEW = f'---\nreview_id: "{RID}"\n---\nレビュー\n'.encode()


class SameDayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v = Path(tmp.name)
        (self.v / DAY).parent.mkdir(parents=True)

    def pull(self, incoming):
        data = self.v / "data.json"
        data.write_text(json.dumps({"refreshToken": "x"}))
        item = {"id": "i", "modifiedTime": datetime(2099, 1, 1, tzinfo=timezone.utc).isoformat(),
                "properties": {"path": f"{DAY}.md"}, "md5Checksum": "different"}
        with patch.multiple(pull, VAULT=self.v, DATA_JSON=data, access_token=lambda t: "t",
                            list_tagged=lambda s, p: [item], download_bytes=lambda s, i: incoming), \
             patch.object(sys, "argv", ["pull"]):
            self.assertEqual(pull.main(), 0)

    def test_iphone_note_over_a_review_keeps_both(self):
        (self.v / f"{DAY}.md").write_bytes(REVIEW)
        self.pull("iPhone".encode())
        self.assertEqual((self.v / f"{DAY}.md").read_bytes(), b"iPhone")
        self.assertEqual((self.v / f"{DAY}_2.md").read_bytes(), REVIEW)

    def test_review_edited_on_iphone_and_plain_note_are_just_updated(self):
        for before in (REVIEW, b"plain"):
            (self.v / f"{DAY}.md").write_bytes(before)
            self.pull(REVIEW + b"more")
            self.assertFalse((self.v / f"{DAY}_2.md").exists())

    def test_create_only_never_overwrites_the_drive_copy(self):
        (self.v / f"{DAY}.md").write_bytes(REVIEW)
        data = self.v / "data.json"
        data.write_text(json.dumps({"refreshToken": "x"}))
        with patch.multiple(retag, VAULT=self.v, DATA_JSON=data, access_token=lambda t: "t",
                            find_by_path=lambda s, p: {"id": "i", "md5Checksum": "iphone"}), \
             patch.object(retag, "update_file", side_effect=AssertionError("overwrite")), \
             patch.object(sys, "argv", ["retag", "--create-only", f"{DAY}.md"]):
            self.assertEqual(retag.main(), 3)

    def test_readers_see_month_folders_second_notes_and_any_year(self):
        root = self.v / "01_Journaling/★Journal"
        (root / "2027-01").mkdir()
        for rel in ("2026-12/2026-12-31.md", "2026-12/2026-12-31_2.md", "2027-01/2027-01-01.md", "2026-12-30.md", "メモ.md"):
            (root / rel).write_text("x")
        self.assertEqual([c["title"] for c in lanes.parse_journal_dir(root, 3)],
                         ["Journal 2027-01-01", "Journal 2026-12-31_2", "Journal 2026-12-31"])
        for mod in (glucon, quiet):
            self.assertEqual(mod.DATE_RE.match("2026-12-31_2.md").group(1), "2026-12-31")
            self.assertIsNone(mod.DATE_RE.match("2026-11-12_745b07d2_生ログ.md"))
        rows = [{"recorded_at": "2026-12-31", "char_count": n} for n in (3, 9, 5)]
        self.assertEqual(glucon.longest_per_day(rows), [rows[1]])
        self.assertIn("1 件", weekly.stray_journal_flag(self.v))
        (root / "2026-12-30.md").unlink()
        self.assertIsNone(weekly.stray_journal_flag(self.v))


if __name__ == "__main__":
    unittest.main()
