"""Offline tests; all video and channel metadata below is synthetic."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
import subprocess

SPEC = importlib.util.spec_from_file_location("yt_knowledge", Path(__file__).resolve().parents[1] / "yt_knowledge.py")
yt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(yt)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # 窓の履歴・幅の調整が本物の ~/.jarvis_state に書かれないよう、一時フォルダへ向ける
        patcher = patch.dict(os.environ, {"SPARE_WINDOW_DIR": str(self.root / "spare_window")})
        patcher.start()
        self.addCleanup(patcher.stop)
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

    def usage(self, engine="claude", used=80, hours=12):
        reference = datetime(2026, 12, 14, tzinfo=timezone.utc)
        return reference, json.dumps({engine: {"age_min": 0, "weekly": {
            "used_percent": used, "resets_at_ts": (reference + timedelta(hours=hours)).timestamp()}}})

    def summary(self, **updates):
        return dict({"summary": "架空の融資と借換えについて説明します。" * 20,
                     "tags": ["融資", "借換え"], "key_numbers": [{"claim": "金利2%", "context": "架空の試算"}], "model": "offline-test"}, **updates)

    def test_usage_json_selects_engine_and_remaining(self):
        reference, raw = self.usage()
        result = yt.usage_window(raw, reference)
        self.assertTrue(result["open"])
        self.assertEqual((result["engine"], result["remaining_percent"]), ("claude", 20))
        reference, raw = self.usage("codex", 89)
        self.assertEqual(yt.usage_window(raw, reference)["engine"], "codex")

    def test_usage_thresholds_and_time_boundaries(self):
        for engine, used, hours in [("claude", 95, 1), ("codex", 90, 1), ("claude", 80, 24), ("claude", 80, 0), ("claude", 80, -1)]:
            reference, raw = self.usage(engine, used, hours)
            self.assertFalse(yt.usage_window(raw, reference)["open"])
        reference, raw = self.usage(used=85)
        self.assertFalse(yt.usage_window(raw, reference, {"claude": 85, "codex": 80})["open"])

    def test_usage_text_and_year_rollover(self):
        reference = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
        raw = "claude  5時間枠 21%（01/01 01:00 回復） / 週枠 80%（01/01 06:00 回復） ※0分前の値"
        self.assertTrue(yt.usage_window(raw, reference)["open"])
        self.assertIn("2027-01-01", yt.usage_window(raw, reference)["reset_at"])
        self.assertFalse(yt.usage_window(raw.replace("80%", "95%"), reference)["open"])

    def test_unreadable_malformed_and_stale_usage_fail_closed(self):
        reference, raw = self.usage()
        item = json.loads(raw)
        for broken in ["", "{}", "[]", "claude 読めない", raw.replace('"age_min": 0', '"age_min": 99'), raw.replace('"used_percent": 80', '"used_percent": NaN'), raw.replace('"resets_at_ts":', '"other":')]:
            self.assertFalse(yt.usage_window(broken, reference)["open"], broken)
        item["claude"]["weekly"]["used_percent"] = True
        self.assertFalse(yt.usage_window(json.dumps(item), reference)["open"])

    def test_summary_validation_overwrite_and_queue(self):
        self.add()
        self.db.execute("UPDATE videos SET caption_status='available'")
        self.db.commit()
        yt.save_summary(self.db, "abcdefghijk", self.summary())
        payload = self.summary(model="replacement")
        yt.save_summary(self.db, "abcdefghijk", payload)
        row = self.db.execute("SELECT * FROM videos").fetchone()
        self.assertEqual(json.loads(row["summary_meta"])["model"], "replacement")
        self.assertEqual(yt.pending(self.db, "test", 10, True), [])
        for bad in [self.summary(summary="short"), self.summary(model=""), self.summary(tags="wrong"), self.summary(key_numbers=[{"claim": "1"}]), []]:
            with self.assertRaises(ValueError):
                yt.save_summary(self.db, "abcdefghijk", bad)
        with self.assertRaises(ValueError):
            yt.save_summary(self.db, "missing0000", payload)

    def test_search_japanese_cross_fields_source_and_literal_wildcards(self):
        self.add(title="融資ガイド")
        self.db.execute("UPDATE videos SET caption_text='前の文。借換えの手続きを検討。次の文。' ")
        self.db.commit()
        result = yt.search(self.db, self.root, ["融資", "借換え"])
        self.assertEqual(result["count"], 1)
        self.assertIn("借換え", result["results"][0]["caption_context"])
        self.assertEqual(yt.search(self.db, self.root, ["融資"], source="missing")["count"], 0)
        self.assertEqual(yt.search(self.db, self.root, ["%"])["count"], 0)
        self.assertEqual(yt.search(self.db, self.root, ["融資"], limit=0)["count"], 0)
        self.assertEqual(yt.search(self.db, self.root, ["ガイド"])["count"], 1)

    def test_search_hydrates_legacy_caption_and_summary(self):
        self.add()
        self.db.execute("UPDATE videos SET caption_status='available'")
        self.db.commit()
        (self.root / "captions").mkdir()
        (self.root / "captions/abcdefghijk.txt").write_text("既存字幕の借換え手順", encoding="utf-8")
        yt.save_summary(self.db, "abcdefghijk", self.summary())
        self.assertEqual(yt.search(self.db, self.root, ["既存字幕", "説明"])["count"], 1)
        self.assertIn("既存字幕", self.db.execute("SELECT caption_text FROM videos").fetchone()[0])

    def test_export_markdown_is_local_and_contains_only_summarized(self):
        self.add()
        self.add(vid="01234567890", title="Not summarized")
        self.db.execute("UPDATE videos SET caption_status='available'")
        self.db.commit()
        yt.save_summary(self.db, "abcdefghijk", self.summary())
        exports = yt.export_md(self.db, self.root)
        self.assertEqual(exports[0]["count"], 1)
        text = Path(exports[0]["path"]).read_text()
        self.assertIn("融資", text)
        self.assertNotIn("Not summarized", text)

    def test_newest_across_sources_uses_dates_then_listing_rank(self):
        yt.upsert(self.db, "test", [{"id": "abcdefghij0"}, {"id": "abcdefghij1"}])
        yt.upsert(self.db, "other", [{"id": "abcdefghij2"}])
        self.assertEqual({r["video_id"] for r in yt.pending(self.db, None, 2, newest=True)}, {"abcdefghij0", "abcdefghij2"})
        self.db.execute("UPDATE videos SET published_date='20261214' WHERE video_id='abcdefghij1'")
        self.assertEqual(yt.pending(self.db, None, 1, newest=True)[0]["video_id"], "abcdefghij1")

    def test_caption_budget_skips_start_and_bounds_subprocess(self):
        self.add()
        with patch.object(yt.time, "monotonic", return_value=100), patch.object(yt, "ytdlp") as call:
            result = yt.captions(self.db, self.root, None, 5, 4, deadline=105)
        call.assert_not_called()
        self.assertTrue(result["stopped_time_budget"])
        with patch.object(yt.time, "monotonic", return_value=100), patch.object(yt, "ytdlp", side_effect=subprocess.TimeoutExpired("test", 59)) as call:
            result = yt.captions(self.db, self.root, None, 5, 4, deadline=160)
        self.assertLessEqual(call.call_args.kwargs["timeout"], 60)
        self.assertTrue(result["stopped_time_budget"])

    def test_precheck_does_not_wake_without_work_or_on_usage_failure(self):
        reference, raw = self.usage()
        with patch.object(yt, "captions", return_value={"available": 0}), patch.object(yt.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, raw)), patch.object(yt, "usage_window", return_value={"open": True, "engine": "claude"}):
            result = yt.precheck(self.db, self.root)
        self.assertFalse(result["open"])
        self.assertEqual(result["reason"], "no_unsummarized_captions")
        with patch.object(yt, "captions", return_value={}), patch.object(yt.subprocess, "run", side_effect=subprocess.TimeoutExpired("usage", 10)):
            result = yt.precheck(self.db, self.root)
        self.assertFalse(result["open"])
        self.assertIn("TimeoutExpired", json.loads((self.root / "precheck-state.json").read_text())["reason"])

    def test_precheck_open_and_threshold_override(self):
        self.add()
        self.db.execute("UPDATE videos SET caption_status='available'")
        self.db.commit()
        with patch.object(yt, "captions", return_value={"available": 1}), patch.object(yt.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, '{}')), patch.object(yt, "usage_window", return_value={"open": True, "engine": "claude"}) as window, patch.dict(yt.os.environ, {"YT_KNOWLEDGE_CLAUDE_MAX_USED": "85"}):
            result = yt.precheck(self.db, self.root)
        self.assertTrue(result["open"])
        self.assertEqual(result["target_count"], 1)
        self.assertEqual(window.call_args.kwargs["thresholds"]["claude"], 85)

    def test_precheck_cli_exit_status_and_json(self):
        import io
        for opened, expected in ((True, 0), (False, 1)):
            output = io.StringIO()
            with patch.dict(yt.os.environ, {"YT_KNOWLEDGE_DIR": str(self.root)}), patch.object(yt.sys, "argv", ["yt_knowledge", "precheck", "--limit", "0"]), patch.object(yt, "precheck", return_value={"open": opened}), patch.object(yt.sys, "stdout", output):
                self.assertEqual(yt.main(), expected)
            self.assertEqual(json.loads(output.getvalue())["open"], opened)

    def test_phase0_database_migration_preserves_data_and_order(self):
        legacy = self.root / "legacy"
        legacy.mkdir()
        old = yt.sqlite3.connect(str(legacy / "yt_knowledge.db"))
        old.execute("CREATE TABLE videos(video_id TEXT PRIMARY KEY, title TEXT, summary TEXT, caption_status TEXT)")
        old.execute("CREATE TABLE video_sources(video_id TEXT,source TEXT,PRIMARY KEY(video_id,source))")
        old.execute("INSERT INTO videos VALUES ('abcdefghijk','Retained','Retained summary','available')")
        old.execute("INSERT INTO video_sources VALUES ('abcdefghijk','test')")
        old.commit()
        old.close()
        migrated = yt.connect(legacy)
        self.assertEqual(migrated.execute("SELECT summary FROM videos").fetchone()[0], "Retained summary")
        self.assertEqual(migrated.execute("SELECT list_position FROM video_sources").fetchone()[0], 0)
        self.assertIn("caption_text", {r[1] for r in migrated.execute("PRAGMA table_info(videos)")})
        migrated.close()


if __name__ == "__main__":
    unittest.main()
