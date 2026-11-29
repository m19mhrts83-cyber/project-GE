import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
import os
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("inbox", SCRIPTS / "jarvis_obsidian_review_inbox.py")
inbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inbox)


class MonthlyJournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name)
        self.patcher = patch.object(inbox, "VAULT", self.vault)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.item = dict(review_id="745b07d2-9a30-4cc7-b7cf-9110c14f8e64",
                         review_date="2026-11-12", raw_log="生ログ  \n\n", tactical_review="レビュー")

    def test_month_boundary_and_body_preservation(self):
        paths = inbox.write_review(self.item)
        self.assertEqual(paths, ["01_Journaling/★Journal/2026-11/2026-11-12.md"])
        text = (self.vault / paths[0]).read_text()
        self.assertIn("## 生ログ\n\n" + self.item["raw_log"] + "\n\n## 戦術レビュー", text)
        self.assertIn(self.item["tactical_review"], text)
        self.assertEqual(inbox.write_review({**self.item, "review_date": "2026-12-01"}),
                         ["01_Journaling/★Journal/2026-12/2026-12-01.md"])

    def test_retry_is_safe_and_different_content_never_overwrites(self):
        path = self.vault / inbox.write_review(self.item)[0]
        original = path.read_bytes()
        inbox.write_review(self.item)
        with self.assertRaises(inbox.InboxError):
            inbox.write_review({**self.item, "tactical_review": "別の内容"})
        self.assertEqual(path.read_bytes(), original)

    def test_second_note_for_same_day_only_when_allowed_and_retry_is_idempotent(self):
        first = inbox.write_review(self.item, allow_second_note=True)
        other = {**self.item, "review_id": "9b6a6b45-9a30-4cc7-b7cf-9110c14f8e64", "tactical_review": "別の版"}
        with self.assertRaises(inbox.InboxError):
            inbox.write_review(other)
        second = inbox.write_review(other, allow_second_note=True)
        self.assertEqual(second, ["01_Journaling/★Journal/2026-11/2026-11-12_2.md"])
        self.assertEqual(inbox.write_review(other, allow_second_note=True), second)
        self.assertEqual(inbox.write_review(self.item, allow_second_note=True), first)

    def test_symlink_parent_rejected_without_creating_outside_directory(self):
        outside = self.vault / "outside"
        outside.mkdir()
        (self.vault / "01_Journaling").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(inbox.InboxError):
            inbox.write_review(self.item)
        self.assertEqual(list(outside.iterdir()), [])

    def test_reads_only_holds_reviews_but_returns_search_results(self):
        request = {"id": "745b07d2-9a30-4cc7-b7cf-9110c14f8e65",
                   "request_type": "search", "request_payload": {"query": "example"}}
        calls = []

        def api(url, key, **kwargs):
            calls.append((url, kwargs))
            if kwargs.get("method", "GET") == "GET":
                return {"items": [self.item], "vault_read_items": [request]}
            return {"ok": True}

        with patch.dict(os.environ, {"OBSIDIAN_REVIEW_POLL_KEY": "poll", "OBSIDIAN_VAULT_POLL_KEY": "read"}), \
             patch.object(sys, "argv", ["inbox", "--reads-only"]), \
             patch.object(inbox, "api_request", side_effect=api), \
             patch.object(inbox, "process_request", return_value={"result_count": 0}), \
             patch.object(inbox, "write_review", side_effect=AssertionError("review write forbidden")):
            self.assertEqual(inbox.main(), 0)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1][0].endswith("/api/obsidian-vault/inbox"))
        self.assertEqual(calls[1][1]["payload"]["request_id"], request["id"])
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_hold_date_keeps_that_day_pending_and_saves_others(self):
        held = {**self.item, "review_id": "a35d74c8-9a30-4cc7-b7cf-9110c14f8e64", "review_date": "2026-11-19"}
        acks = []

        def api(url, key, **kwargs):
            if kwargs.get("method", "GET") == "GET":
                return {"items": [held, self.item], "vault_read_items": []}
            acks.append(kwargs["payload"]["review_id"])
            return {"ok": True}

        with patch.dict(os.environ, {"OBSIDIAN_REVIEW_POLL_KEY": "poll"}), \
             patch.object(sys, "argv", ["inbox", "--hold-date", "2026-11-19", "--no-ogd-push"]), \
             patch.object(inbox, "api_request", side_effect=api):
            self.assertEqual(inbox.main(), 0)
        self.assertEqual(acks, [self.item["review_id"]])
        self.assertFalse((self.vault / "01_Journaling/★Journal/2026-11/2026-11-19.md").exists())
        self.assertTrue((self.vault / "01_Journaling/★Journal/2026-11/2026-11-12.md").exists())

    def test_monthly_notes_missing_from_ogd_map(self):
        inbox.write_review(self.item)
        inbox.write_review({**self.item, "review_date": "2026-11-13"})
        data = self.vault / ".obsidian/plugins/google-drive-sync/data.json"
        data.parent.mkdir(parents=True)
        data.write_text('{"driveIdToPath": {"x": "01_Journaling/★Journal/2026-11/2026-11-12.md"}}')
        self.assertEqual(inbox.monthly_notes_missing_from_ogd(self.vault),
                         ["01_Journaling/★Journal/2026-11/2026-11-13.md"])

    def test_ogd_upload_is_throttled_unless_a_review_was_saved(self):
        inbox.write_review(self.item)
        data = self.vault / ".obsidian/plugins/google-drive-sync/data.json"
        data.parent.mkdir(parents=True)
        data.write_text('{"driveIdToPath": {}}')
        stamp = self.vault / "stamp"
        runs = []

        def run(cmd, **kwargs):
            runs.append(cmd[2:])
            return inbox.subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(inbox, "OGD_STAMP", stamp), patch.object(inbox.subprocess, "run", side_effect=run):
            self.assertTrue(inbox.push_monthly_notes_to_ogd(force=False))
            self.assertTrue(inbox.push_monthly_notes_to_ogd(force=False))
            self.assertTrue(inbox.push_monthly_notes_to_ogd(force=True))
        self.assertEqual(runs, [["01_Journaling/★Journal/2026-11/2026-11-12.md"]] * 2)


if __name__ == "__main__":
    unittest.main()
