import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_obsidian_review_inbox as inbox  # noqa: E402

REL = "01_Journaling/★Journal/2099-12/2099-12-31.md"
ITEM = {"review_id": "745b07d2-9a30-4cc7-b7cf-9110c14f8e64", "review_date": "2099-12-31",
        "raw_log": "# 朝\n\n## 戦術レビュー\n\n😀  \n", "tactical_review": "## 結論\n\nい\n\n", "save_error": None}


class ReviewReceiptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name).resolve()
        for p in (patch.object(inbox, "VAULT", self.vault), patch.object(inbox.time, "sleep"),
                  patch.dict(os.environ, {"OBSIDIAN_REVIEW_POLL_KEY": "poll", "OBSIDIAN_VAULT_POLL_KEY": ""})):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, get, on_drive=frozenset(), argv=(), fail_ack=False):
        posts = []

        def api(url, key, **kw):
            if kw.get("method", "GET") == "GET":
                return get
            posts.append(kw["payload"])
            if fail_ack:
                raise inbox.InboxError("handoff API HTTP 500")
            return {"ok": True}

        with patch.object(sys, "argv", ["inbox", *argv]), patch.object(inbox, "api_request", side_effect=api), \
             patch.object(inbox, "push_monthly_notes_to_ogd", return_value=True), \
             patch.object(inbox, "pull_same_day_notes"), \
             patch.object(inbox, "notes_on_drive", side_effect=lambda paths: set(paths) & set(on_drive)):
            code = inbox.main()
        return code, posts

    def test_hash_matches_the_server_side_value(self):
        # apps/jarvis-dashboard/tests/obsidianReviewInbox.test.mjs と同じ値
        self.assertEqual(inbox.receipt_of("生ログ😀\n", "戦術"),
                         "6c46bdbe3f5c4a50ab50cba64de779fafa7f09189f52183f370d490c736321f2")

    def test_readback_survives_headings_in_the_body_and_detects_a_change(self):
        inbox.write_review(ITEM)
        note = self.vault / REL
        n = len(ITEM["raw_log"])
        self.assertEqual(inbox.readback_sha256(note, n), inbox.receipt_of(ITEM["raw_log"], ITEM["tactical_review"]))
        note.write_text(note.read_text(encoding="utf-8").replace("結論", "結諭"), encoding="utf-8")
        self.assertNotEqual(inbox.readback_sha256(note, n), inbox.receipt_of(ITEM["raw_log"], ITEM["tactical_review"]))
        note.write_text("別のノート", encoding="utf-8")
        self.assertIsNone(inbox.readback_sha256(note, n))

    def test_save_reports_readback_then_drive(self):
        code, posts = self.run_main({"items": [ITEM]}, on_drive={REL})
        self.assertEqual(code, 0)
        self.assertEqual(posts, [
            {"review_id": ITEM["review_id"], "saved_paths": [REL],
             "readback_sha256": inbox.receipt_of(ITEM["raw_log"], ITEM["tactical_review"])},
            {"review_id": ITEM["review_id"], "drive_ok": True}])

    def test_drive_is_not_reported_until_confirmed_and_is_checked_on_later_polls(self):
        waiting = {"items": [], "drive_pending": [{"review_id": ITEM["review_id"], "saved_paths": [REL]}]}
        self.assertEqual(self.run_main(waiting), (0, []))
        self.assertEqual(self.run_main(waiting, on_drive={REL})[1], [{"review_id": ITEM["review_id"], "drive_ok": True}])
        self.assertEqual(self.run_main(waiting, on_drive={REL}, argv=["--reads-only"])[1], [])

    def test_different_note_is_reported_once(self):
        inbox.write_review({**ITEM, "raw_log": "先の版"})
        code, posts = self.run_main({"items": [ITEM]})
        self.assertEqual((code, posts), (1, [{"review_id": ITEM["review_id"], "save_error": "different_note_exists"}]))
        self.assertEqual(self.run_main({"items": [{**ITEM, "save_error": "different_note_exists"}]})[1], [])

    def test_network_error_is_not_reported_as_a_save_error(self):
        code, posts = self.run_main({"items": [ITEM]}, fail_ack=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(posts), 1)
        self.assertNotIn("save_error", posts[0])

    def test_notes_on_drive_reads_only_matching_lines(self):
        out = f"ok      {REL}\nwould-up other.md\nuploaded=0 updated=0 already_ok=1 missing_local=0\n"
        with patch.object(inbox.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, out, "")) as run:
            self.assertEqual(inbox.notes_on_drive([REL, "other.md"]), {REL})
        self.assertIn("--dry-run", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
