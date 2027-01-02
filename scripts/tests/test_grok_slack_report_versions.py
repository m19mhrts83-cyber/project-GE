"""週報の版照合。Slack・Drive・実 state に触れない。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_slack_report_apply as g
import jarvis_bucho_inbox_poll as poll


class ReportVersionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = self.root / "inbox"
        self.archive = self.root / "archive"
        self.inbox.mkdir()
        self.archive.mkdir()
        self.state = self.root / "state" / "grok_bridge_inbox.json"
        self.state.parent.mkdir()
        self.state.write_text(json.dumps({"seen": {"other.md": "timestamp"}, "pending": []}))
        self.patch(g, "INBOX_STATE_PATH", self.state)
        self.patch(g, "folder", side_effect=lambda name: self.inbox if name == "inbox_from_grok" else self.archive)
        # No subprocess / real Slack call, even if a test forgets its own mock.
        self.post = self.patch(g, "post_slack", return_value={"ok": True})
        # 版照合の確認なので #report の出し分け（アイテム885）は旧の出し方にして投稿を数える
        env = patch.dict("os.environ", {g.QUIET_ENV: "0"})
        env.start()
        self.addCleanup(env.stop)

    def patch(self, *args, **kwargs):
        mock = patch.object(*args, **kwargs)
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def item(self, name, rev=None, source="coach", week="2026-W51", **extra):
        meta = {"action": "slack_report", "source": source, "title": "週報"}
        if rev is not None:
            meta.update(week_id=week, rev=str(rev))
        meta.update(extra)
        path = self.inbox / name
        path.write_text("---\n" + "\n".join(f"{k}: {v}" for k, v in meta.items()) + "\n---\n本文\n")
        return path, meta, "本文"

    def apply(self, items=None, dry_run=False, archive_done=False):
        return g.apply_reports(g.iter_targets() if items is None else items,
                               dry_run=dry_run, archive_done=archive_done)

    def test_legacy_keeps_posting_without_revision_state(self):
        item = self.item("legacy.md")
        before = self.state.read_bytes()
        self.apply([item])
        self.apply([item])
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.state.read_bytes(), before)

    def test_rev_one_then_two_then_old_and_same_revision_renamed(self):
        self.apply([self.item("first.md", 1)])
        self.apply([self.item("correction.md", 2, supersedes="first.md")])
        old = self.apply([self.item("old-copy.md", 1)])
        duplicate = self.apply([self.item("new-copy.md", 2)])
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(old[0]["post"]["reason"], "older_than_delivered")
        self.assertEqual(duplicate[0]["post"]["reason"], "already_delivered")
        self.assertIn("【訂正版】週報", self.post.call_args.args[1])
        state = json.loads(self.state.read_text())
        self.assertEqual(state["seen"], {"other.md": "timestamp"})
        self.assertEqual(next(iter(state["slack_report_versions"].values()))["rev"], 2)

    def test_simultaneous_arrivals_both_orders_and_numeric_order(self):
        for revs in [(1, 2), (2, 1), (2, 10)]:
            with self.subTest(revs=revs):
                self.state.write_text("{}")
                self.post.reset_mock()
                items = [self.item(f"{rev}.md", rev) for rev in revs]
                result = self.apply(items)
                self.assertEqual(self.post.call_count, 1)
                self.assertEqual(result[0]["file"], f"{max(revs)}.md")
                self.assertTrue(result[1]["post"]["skipped"])

    def test_simultaneous_same_rev_posts_once(self):
        result = self.apply([self.item("a.md", 2), self.item("b.md", 2)])
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(result[1]["post"]["reason"], "already_delivered")

    def test_sender_and_week_are_independent(self):
        self.apply([self.item("a.md", 10)])
        self.apply([self.item("b.md", 1, source="other"),
                    self.item("c.md", 1, week="2026-W52")])
        self.assertEqual(self.post.call_count, 3)

    def test_channel_is_not_part_of_revision_identity(self):
        self.apply([self.item("a.md", 2)])
        self.apply([self.item("b.md", 1, channel="ops")])
        self.assertEqual(self.post.call_count, 1)

    def test_newer_failure_never_sends_or_archives_old(self):
        self.post.return_value = {"ok": False}
        result = self.apply([self.item("old.md", 1), self.item("new.md", 2)], archive_done=True)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(result[1]["post"]["reason"], "newer_in_inbox")
        self.assertTrue((self.inbox / "old.md").exists())
        self.assertNotIn("slack_report_versions", json.loads(self.state.read_text()))
        self.post.return_value = {"ok": True}
        self.apply(archive_done=True)
        self.assertEqual(self.post.call_count, 2)
        self.assertFalse(list(self.inbox.iterdir()))
        self.assertEqual(len(list(self.archive.iterdir())), 2)

    def test_post_failure_allows_retry(self):
        item = self.item("retry.md", 1)
        self.post.return_value = {"ok": False}
        self.apply([item])
        self.post.return_value = {"ok": True}
        self.apply([item])
        self.apply([item])
        self.assertEqual(self.post.call_count, 2)

    def test_archive_failure_still_remembers_delivery(self):
        item = self.item("delivered.md", 1)
        archive = self.patch(g, "archive_path", side_effect=OSError("unavailable"))
        result = self.apply([item], archive_done=True)
        self.assertIn("archive_error", result[0])
        archive.side_effect = None
        self.apply([item])
        self.assertEqual(self.post.call_count, 1)

    def test_dry_run_does_not_write_state_or_archive(self):
        items = [self.item("old.md", 1), self.item("new.md", 2)]
        before = self.state.read_bytes()
        self.apply(items, dry_run=True, archive_done=True)
        self.assertEqual(self.post.call_count, 1)
        self.assertTrue(self.post.call_args.kwargs["dry_run"])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(len(list(self.inbox.iterdir())), 2)

    def test_filename_fallback_and_quoted_frontmatter(self):
        item = self.item("coach_2026-W51_rev2.md")
        self.apply([item])
        duplicate = self.item("quoted.md", 2)
        duplicate[0].write_text("---\naction: slack_report\nsource: 'coach'\nweek_id: '2026-W51'\nrev: '2'\n---\n本文")
        result = self.apply()
        self.assertEqual(self.post.call_count, 1)
        self.assertTrue(all(r["post"].get("skipped") for r in result))

    def test_invalid_version_fails_without_posting(self):
        for meta in [{"week_id": "2026-W51"}, {"week_id": "2026-W51", "rev": "bad"},
                     {"week_id": "2026-W51", "rev": "0"},
                     {"week_id": "2026-W51", "rev": "1", "source": ""}]:
            with self.subTest(meta=meta):
                item = self.item("invalid.md", **meta)
                result = self.apply([item])
                self.assertFalse(result[0]["post"]["ok"])
        self.post.assert_not_called()

    def test_corrupt_state_fails_closed(self):
        for raw in ["broken", "[]", '{"slack_report_versions": {"key": {"rev": "2"}}}']:
            with self.subTest(raw=raw):
                self.state.write_text(raw)
                with self.assertRaises((ValueError, json.JSONDecodeError)):
                    self.apply([self.item("a.md", 1)])
        self.post.assert_not_called()

    def test_weather_correction_has_visible_heading(self):
        text = g.build_text({"bot": "天気", "supersedes": "old.md", "title": "週報"}, "本文", "x.md")
        self.assertIn("*【訂正版】週報*", text)

    def test_poll_stale_snapshot_keeps_delivered_revision(self):
        self.patch(poll, "INBOX_STATE_PATH", self.state)
        self.patch(poll, "STATE_DIR", self.state.parent)
        snapshot = poll.load_state()
        self.apply([self.item("a.md", 2)])
        poll.save_state(snapshot)
        self.apply([self.item("b.md", 1)])
        self.assertEqual(self.post.call_count, 1)

    def test_poll_does_not_reset_corrupt_delivery_state(self):
        self.patch(poll, "INBOX_STATE_PATH", self.state)
        self.patch(poll, "STATE_DIR", self.state.parent)
        self.state.write_text("broken")
        with self.assertRaises(ValueError):
            poll.load_state()
        with self.assertRaises(ValueError):
            poll.save_state({"seen": {}})
        self.assertEqual(self.state.read_text(), "broken")


if __name__ == "__main__":
    unittest.main()
