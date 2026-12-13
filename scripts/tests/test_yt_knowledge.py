"""Offline tests; all video and channel metadata below is synthetic."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("yt_knowledge", Path(__file__).resolve().parents[1] / "yt_knowledge.py")
yt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(yt)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = yt.connect(self.root)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add(self, vid="abcdefghijk", **fields):
        yt.upsert(self.db, "test", [{"id": vid, "title": "Synthetic title", **fields}])

    def test_upsert_preserves_progress_and_source_membership(self):
        self.add(upload_date="20260101")
        self.db.execute("UPDATE videos SET caption_status='available',summary='done'")
        self.add(title="Updated")
        yt.upsert(self.db, "second", [{"id": "abcdefghijk"}])
        rows = self.db.execute("SELECT * FROM videos").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Updated")
        self.assertEqual(rows[0]["published_date"], "20260101")
        self.assertEqual(rows[0]["summary"], "done")
        self.assertEqual(yt.stats(self.db)["second"]["captions_available"], 1)

    def test_vtt_strips_metadata_timing_markup_and_rolling_duplicates(self):
        raw = 'WEBVTT\nKind: captions\n\nNOTE ignored\n\n00:00:00.000 --> 00:00:01.000\n<c>Hello &amp; world</c>\n\n2\n00:00:01.000 --> 00:00:02.000\nHello &amp; world\n<00:00:01.100>Next\n'
        self.assertEqual(yt.plain_caption(raw, "vtt"), "Hello & world\nNext\n")

    def test_json3_text(self):
        raw = json.dumps({"events": [{"segs": [{"utf8": "A"}, {"utf8": " B"}]}, {"segs": [{"utf8": "A B\nC"}]}, {"wWinId": 1}]})
        self.assertEqual(yt.plain_caption(raw, "json3"), "A B\nC\n")

    def test_stats_next_batch_and_limit(self):
        for i in range(5):
            self.add(vid="abcdefghij" + str(i))
        self.db.execute("UPDATE videos SET caption_status='available' WHERE video_id IN ('abcdefghij0','abcdefghij1')")
        self.db.execute("UPDATE videos SET summary='done' WHERE video_id='abcdefghij0'")
        self.db.execute("UPDATE videos SET caption_status='none' WHERE video_id='abcdefghij2'")
        self.db.execute("UPDATE videos SET caption_status='error' WHERE video_id='abcdefghij3'")
        self.db.commit()
        stat = yt.stats(self.db)["test"]
        self.assertEqual((stat["total"], stat["captions_available"], stat["captions_none"], stat["unprocessed"], stat["errors"]), (5, 2, 1, 2, 1))
        self.assertEqual([r["video_id"] for r in yt.pending(self.db, "test", 1, True)], ["abcdefghij1"])
        self.assertEqual(len(yt.pending(self.db, "test", 0, True)), 0)
        self.assertEqual(yt.pending(self.db, "missing", 10), [])

    def test_caption_selection(self):
        track = [{"ext": "json3"}]
        self.assertEqual(yt.select_caption({"subtitles": {"ja": track}, "automatic_captions": {"ja": track}}), ("manual", "ja"))
        self.assertEqual(yt.select_caption({"automatic_captions": {"ja-orig": track}}), ("automatic", "ja-orig"))
        self.assertIsNone(yt.select_caption({"automatic_captions": {"en": track, "ja-en": []}}))

    def test_caption_none_is_terminal_but_failure_remains_unprocessed(self):
        self.add()
        with patch.object(yt, "ytdlp", return_value='{}'):
            result = yt.captions(self.db, self.root, "test", 1, 3)
        self.assertEqual(result["none"], 1)
        self.assertEqual(yt.pending(self.db, "test", 10), [])
        self.add(vid="01234567890")
        with patch.object(yt, "ytdlp", side_effect=RuntimeError("temporary network error")):
            result = yt.captions(self.db, self.root, "test", 1, 3)
        self.assertEqual(result["error"], 1)
        self.assertEqual(yt.stats(self.db)["test"]["unprocessed"], 1)

    def test_download_only_subtitles_and_save_plaintext(self):
        self.add()
        def fake(*args):
            self.assertIn("--skip-download", args)
            self.assertNotIn("--cookies-from-browser", args)
            if "--dump-single-json" in args:
                return json.dumps({"subtitles": {"ja": [{"ext": "json3"}]}})
            self.assertIn("--write-subs", args)
            output = Path(args[args.index("-o") + 1].replace("%(ext)s", "ja.json3"))
            output.write_text(json.dumps({"events": [{"segs": [{"utf8": "Synthetic caption"}]}]}))
            return ""
        with patch.object(yt, "ytdlp", side_effect=fake), patch.object(yt.time, "sleep"):
            result = yt.captions(self.db, self.root, "test", 1, 3)
        self.assertEqual(result["available"], 1)
        self.assertEqual((self.root / "captions/abcdefghijk.txt").read_text(), "Synthetic caption\n")
        self.assertEqual(yt.pending(self.db, "test", 10), [])

    def test_rate_limit_stops_batch(self):
        self.add()
        self.add(vid="01234567890")
        with patch.object(yt, "ytdlp", side_effect=RuntimeError("HTTP Error 429")) as call:
            result = yt.captions(self.db, self.root, "test", 30, 3)
        self.assertEqual(call.call_count, 1)
        self.assertTrue(result["stopped_rate_limit"])
        self.assertEqual(yt.stats(self.db)["test"]["captions_none"], 0)

    def test_known_members_only_not_requested(self):
        self.add(availability="subscriber_only")
        with patch.object(yt, "ytdlp") as call:
            yt.captions(self.db, self.root, "test", 30, 3)
        call.assert_not_called()

    def test_nested_playlists(self):
        self.assertEqual(list(yt.entries({"entries": [None, {"entries": [{"id": "abcdefghijk"}]}]})), [{"id": "abcdefghijk"}])
        result = list(yt.entries({"channel": "Synthetic channel", "entries": [{"id": "abcdefghijk"}]}))
        self.assertEqual(result[0]["channel"], "Synthetic channel")

    def test_sources_example_and_validation(self):
        with self.assertRaisesRegex(ValueError, "Created"):
            yt.sources(self.root)
        self.assertTrue((self.root / "sources.yaml").exists())
        self.assertIn("example", yt.sources(self.root))


if __name__ == "__main__":
    unittest.main()
