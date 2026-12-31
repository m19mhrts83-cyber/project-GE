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
        patcher = patch.dict(os.environ, {"SPARE_WINDOW_DIR": str(self.root / "spare_window"), "YT_KNOWLEDGE_PUSH": "off"})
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
        self.assertEqual((stat["total"], stat["captions_available"], stat["captions_none"], stat["captions_remaining"], stat["summaries_remaining"], stat["errors"]), (5, 2, 1, 2, 1, 1))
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
        self.assertEqual(yt.stats(self.db)["test"]["captions_remaining"], 1)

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
        yt.save_summary(self.db, "abcdefghijk", payload, replace=True)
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

    # ---- 1日1回の一覧と、入れ先ごとの送信（通信はすべて偽物） ----

    def channels(self, **stores):
        return {name: {"store": store, "ai_navi": False} for name, store in stores.items()}

    def configure(self, **sources):
        (self.root / "sources.yaml").write_text(json.dumps({"sources": {
            name: dict({"url": "https://www.youtube.com/@" + name, "category": "other"}, **extra)
            for name, extra in sources.items()}}), encoding="utf-8")

    def test_lists_refresh_once_a_day_and_retry_failures(self):
        self.configure(good={}, bad={})
        def fake(*args, timeout=None):
            if args[-1].endswith("@bad"):
                raise RuntimeError("temporary")
            return json.dumps({"entries": [{"id": "abcdefghijk", "title": "新着"}]})
        with patch.object(yt, "ytdlp", side_effect=fake):
            first = yt.refresh_lists(self.db, self.root, yt.time.monotonic() + 30)
            second = yt.refresh_lists(self.db, self.root, yt.time.monotonic() + 30)
        self.assertEqual(first, {"good": {"listed": 1, "new": 1}, "bad": {"error": "RuntimeError"}})
        self.assertEqual(second, {"bad": {"error": "RuntimeError"}})
        with patch.object(yt, "ytdlp") as call:
            self.assertEqual(yt.refresh_lists(self.db, self.root, yt.time.monotonic() + 1), {"bad": {"error": "time_budget"}})
        call.assert_not_called()

    def test_caption_run_records_publication_date(self):
        self.add()
        with patch.object(yt, "ytdlp", return_value='{"upload_date": "20261226"}'):
            yt.captions(self.db, self.root, "test", 1, 3)
        self.assertEqual(self.db.execute("SELECT published_date FROM videos").fetchone()[0], "20261226")

    def test_source_store_validation(self):
        self.configure(a={"store": "kamiooya", "ai_navi": False}, b={})
        self.assertEqual(yt.remote_store.stores_in(yt.sources(self.root)), ["kamiooya"])
        for bad in ({"store": "elsewhere"}, {"ai_navi": "false"}):
            self.configure(a=bad)
            with self.assertRaises(ValueError):
                yt.sources(self.root)

    def fake_remote(self, name="kamiooya"):
        remote = yt.remote_store.Remote(name, "https://example.invalid", "synthetic")
        remote.sent = []
        remote.upsert = lambda table, rows, timeout=30: remote.sent.append((table, [dict(r) for r in rows]))
        return remote

    def test_push_routes_by_channel_and_sends_only_changes(self):
        yt.upsert(self.db, "club", [{"id": "abcdefghij0", "title": "甲", "upload_date": "20261226"}])
        yt.upsert(self.db, "mine", [{"id": "abcdefghij1", "title": "乙"}])
        yt.upsert(self.db, "none", [{"id": "abcdefghij2", "title": "丙"}])
        self.db.execute("UPDATE videos SET caption_status='available',caption_text='字幕'")
        self.db.commit()
        channels = self.channels(club="kamiooya", mine="personal")
        channels["none"] = {}
        remote = self.fake_remote()
        result = yt.remote_store.push(self.db, remote, channels)
        self.assertEqual((result["videos_pushed"], result["captions_pushed"]), (1, 1))
        self.assertEqual([t for t, _ in remote.sent], ["yt_videos", "yt_captions"])
        video = remote.sent[0][1][0]
        self.assertEqual((video["video_id"], video["sources"], video["published_date"], video["ai_navi"]),
                         ("abcdefghij0", ["club"], "2026-12-26", False))
        self.assertEqual(remote.sent[1][1][0]["char_count"], 2)
        # 変わっていなければ送らない。一覧の取り直しだけでも送らない。
        yt.upsert(self.db, "club", [{"id": "abcdefghij0", "title": "甲", "view_count": 9}])
        self.assertEqual(yt.remote_store.push(self.db, remote, channels)["videos_changed"], 0)
        # 要約が付いたら動画の行だけ送る。
        yt.save_summary(self.db, "abcdefghij0", self.summary())
        result = yt.remote_store.push(self.db, remote, channels)
        self.assertEqual((result["videos_pushed"], result["captions_pushed"]), (1, 0))
        # 別の入れ先は別に数える。
        self.assertEqual(yt.remote_store.push(self.db, self.fake_remote("personal"), channels)["videos_pushed"], 1)

    def test_push_failure_keeps_rows_for_next_run_and_verify_reports(self):
        self.add()
        channels = self.channels(test="kamiooya")
        remote = self.fake_remote()
        def fail(*args, **kwargs):
            raise yt.remote_store.RemoteError("HTTP 500")
        good, remote.upsert = remote.upsert, fail
        with self.assertRaises(yt.remote_store.RemoteError):
            yt.remote_store.push(self.db, remote, channels)
        with patch.dict(os.environ, {"YT_KNOWLEDGE_PUSH": "on"}), patch.object(yt.remote_store.Remote, "for_store", return_value=remote):
            self.assertIn("HTTP 500", yt.remote_store.push_safely(self.db, channels)["kamiooya"]["error"])
        remote.upsert = good
        self.assertEqual(yt.remote_store.push(self.db, remote, channels)["videos_pushed"], 1)
        rows = {t: r for t, r in remote.sent}
        remote.fetch_all = lambda table, columns: rows.get(table, [])
        self.assertTrue(yt.remote_store.verify(self.db, remote, channels)["ok"])
        remote.fetch_all = lambda table, columns: []
        self.assertEqual(yt.remote_store.verify(self.db, remote, channels)["videos"]["missing"], 1)

    def test_push_stops_at_deadline_and_batches_by_size(self):
        self.add()
        remote = self.fake_remote()
        result = yt.remote_store.push(self.db, remote, self.channels(test="kamiooya"), deadline=yt.time.monotonic())
        self.assertTrue(result["stopped_time_budget"])
        self.assertEqual(remote.sent, [])
        rows = [{"body": "x" * 6}, {"body": "x" * 6}, {"body": "x"}]
        self.assertEqual([len(b) for b in yt.remote_store.batches(rows, 10, 10)], [1, 2])

    def test_remote_error_does_not_expose_response(self):
        def opener(request, timeout):
            raise yt.remote_store.urllib.error.HTTPError(request.full_url, 409, "secret detail", {}, None)
        remote = yt.remote_store.Remote("kamiooya", "https://example.invalid", "synthetic", opener=opener)
        with self.assertRaises(yt.remote_store.RemoteError) as caught:
            remote.request("GET", "yt_videos")
        self.assertEqual(str(caught.exception), "HTTP 409")

    def test_times_are_kept_and_lead_search_to_the_moment(self):
        raw = json.dumps({"events": [{"tStartMs": 1000, "segs": [{"utf8": "first words"}]},
                                     {"tStartMs": 3723000, "segs": [{"utf8": "needle here"}]}]})
        self.assertEqual(yt.caption_segments(raw, "json3"), [[1000, "first words"], [3723000, "needle here"]])
        vtt = "WEBVTT\n\n00:01:02.500 --> 00:01:04.000 align:start\nhello\n"
        self.assertEqual(yt.caption_segments(vtt, "vtt"), [[62500, "hello"]])
        self.add()

        def fake(*args, **kwargs):
            if "-o" not in args:
                return json.dumps({"automatic_captions": {"ja": [{"ext": "json3"}]}})
            Path(args[args.index("-o") + 1].replace("%(ext)s", "ja.json3")).write_text(raw, encoding="utf-8")
            return ""

        with patch.object(yt, "ytdlp", side_effect=fake), patch.object(yt.time, "sleep"):
            self.assertEqual(yt.captions(self.db, self.root, "test", 1, 3)["available"], 1)
        hit = yt.search(self.db, self.root, ["needle"])["results"][0]
        self.assertEqual((hit["time"], hit["time_url"]),
                         ("1:02:03", "https://www.youtube.com/watch?v=abcdefghijk&t=3723s"))
        self.assertIn("[1:02:03] needle here", yt.timed_caption(self.db, "abcdefghijk"))

    def test_backfill_fills_only_missing_dates_and_stops_on_repeated_errors(self):
        self.add(vid="abcdefghij0", upload_date="20200101")
        self.add(vid="abcdefghij1")
        self.db.execute("UPDATE videos SET summary='done', caption_status='available'")
        self.db.commit()
        with patch.object(yt, "ytdlp", return_value='{"upload_date": "20250203", "title": "other"}') as run:
            result = yt.backfill_dates(self.db, limit=10, interval=0)
        self.assertEqual((run.call_count, result["filled"], result["remaining"]), (1, 1, 0))
        rows = self.db.execute("SELECT published_date,title,summary FROM videos ORDER BY video_id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("20200101", "Synthetic title", "done"),
                                                    ("20250203", "Synthetic title", "done")])
        for i in range(2, 8):
            self.add(vid="abcdefghij" + str(i))
        with patch.object(yt, "ytdlp", side_effect=RuntimeError("boom")), patch.object(yt.time, "sleep"):
            result = yt.backfill_dates(self.db, limit=10, interval=0)
        self.assertEqual((result["attempted"], result["stopped_errors"], result["remaining"]), (3, True, 6))
        with patch.object(yt, "ytdlp", return_value="{}"), patch.object(yt.time, "sleep"):
            result = yt.backfill_dates(self.db, limit=3, interval=0)
        self.assertEqual((result["no_date"], result["remaining"]), (3, 6))
        # Videos never checked go first, so failures cannot block the queue.
        checked = self.db.execute("SELECT count(*) FROM videos WHERE published_date IS NULL "
                                  "AND date_checked_at IS NOT NULL").fetchone()[0]
        self.assertEqual(checked, 6)

    def test_saved_summary_is_not_overwritten_without_replace(self):
        self.add(duration=100)
        self.db.execute("UPDATE videos SET caption_status='available'")
        self.db.commit()
        payload = {"summary": "要約" * 150, "tags": [], "model": "m",
                   "key_numbers": [{"claim": "c", "context": "x", "start_sec": 42}]}
        yt.save_summary(self.db, "abcdefghijk", payload)
        with self.assertRaises(ValueError):
            yt.save_summary(self.db, "abcdefghijk", dict(payload, summary="別の" * 150))
        self.assertTrue(self.db.execute("SELECT summary FROM videos").fetchone()[0].startswith("要約"))
        yt.save_summary(self.db, "abcdefghijk", dict(payload, summary="別の" * 150), replace=True)
        self.assertTrue(self.db.execute("SELECT summary FROM videos").fetchone()[0].startswith("別の"))
        for bad in (-1, 101, "12"):
            with self.assertRaises(ValueError):
                yt.save_summary(self.db, "abcdefghijk", dict(payload, key_numbers=[
                    {"claim": "c", "context": "x", "start_sec": bad}]), replace=True)


    AI_URL = "https://www.youtube.com/channel/UCsynthetic"

    def add_ai(self, vid="abcdefghijk", chapters=((0, "opening"), (90, "handover")), **fields):
        info = dict({"id": vid, "title": "合成の題", "upload_date": "20261201", "duration": 600, "epoch": 1798400000,
                     "channel_id": "UCsynthetic", "availability": "public", "description": "合成の概要欄",
                     "chapters": [{"start_time": float(s), "title": t} for s, t in chapters]}, **fields)
        return yt.add_video(self.db, "ai_x", {"url": self.AI_URL, "captions": False}, vid, info)

    def ai_summary(self, basis="description_chapters", start=90, **notes):
        return {"summary": "題と目次だけから作った合成の要約。" * 8, "tags": ["AI"], "key_numbers": [], "model": "m",
                "summary_basis": basis, "ai_notes": dict({"kind": "knowhow", "evidence": [
                    {"claim": "引き継ぎメモの話", "start_sec": start}]}, **notes)}

    def test_source_without_captions_never_enters_the_hourly_run(self):
        self.configure(ai_x={"captions": False})
        with patch.object(yt, "ytdlp") as call:
            self.assertEqual(yt.refresh_lists(self.db, self.root, yt.time.monotonic() + 30), {})
            self.assertEqual(self.add_ai()["description"], "合成の概要欄")
            self.assertEqual(yt.captions(self.db, self.root, None, 5, 3)["attempted"], 0)
            # The policy is on the row, so a later listing by another source does not lift it.
            yt.upsert(self.db, "other", [{"id": "abcdefghijk"}])
            self.assertEqual(yt.captions(self.db, self.root, "other", 5, 3)["attempted"], 0)
        call.assert_not_called()
        stat = yt.stats(self.db)["ai_x"]
        self.assertEqual((stat["captions_remaining"], stat["captions_not_stored"], stat["summaries_remaining"]), (0, 1, 0))
        self.assertNotIn("合成の概要欄", "\n".join(self.db.iterdump()))
        with self.assertRaises(ValueError):
            self.add_ai(channel_id="UCanother")
        with self.assertRaises(ValueError):
            self.add_ai(availability="subscriber_only")
        self.configure(ai_x={"captions": "no"})
        with self.assertRaises(ValueError):
            yt.sources(self.root)

    def test_summary_without_captions_says_so_and_leads_to_a_chapter(self):
        self.add_ai()
        self.assertFalse(self.add_ai()["new"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM videos").fetchone()[0], 1)
        with self.assertRaises(ValueError):  # not passed off as caption-based
            yt.save_summary(self.db, "abcdefghijk", dict(self.ai_summary(), summary="要約" * 200, summary_basis="captions"))
        for bad in (self.ai_summary(start=91), self.ai_summary(basis="title_description", start=None),
                    self.ai_summary(basis="guess"), self.ai_summary(steps=["設定する"]), self.ai_summary(kind="rumor"),
                    self.ai_summary(verification="adopted"),
                    dict(self.ai_summary(), key_numbers=[{"claim": "c", "context": "x", "start_sec": 5}])):
            with self.assertRaises(ValueError):
                yt.save_summary(self.db, "abcdefghijk", bad)
        self.assertEqual(self.db.execute("SELECT count(*) FROM yt_ai_notes").fetchone()[0], 0)
        yt.save_summary(self.db, "abcdefghijk", self.ai_summary())
        row = self.db.execute("SELECT * FROM videos").fetchone()
        self.assertEqual((row["summary_basis"], row["caption_status"], row["caption_text"]),
                         ("description_chapters", "pending", None))
        for terms in (["引き継ぎメモ"], ["引き"]):  # FTS and LIKE
            hit = yt.search(self.db, self.root, terms, ai_only=True)["results"][0]
            self.assertEqual((hit["time"], hit["time_url"]), ("01:30", "https://www.youtube.com/watch?v=abcdefghijk&t=90s"))
        self.assertEqual((hit["summary_basis"], hit["verification"], hit["review_on"]),
                         ("description_chapters", "unverified", "2027-03-01"))
        self.assertEqual(yt.search(self.db, self.root, ["必ず何倍"], ai_only=True)["status"], "unknown")
        self.assertIn("字幕は未確認", Path(yt.export_md(self.db, self.root)[0]["path"]).read_text(encoding="utf-8"))

    def test_video_without_chapters_has_no_time(self):
        self.add(vid="01234567890")
        with self.assertRaises(ValueError):  # chapters were never looked at
            yt.save_summary(self.db, "01234567890", self.ai_summary(basis="title_description", start=None))
        self.add_ai(chapters=())
        for bad in (self.ai_summary(basis="description_chapters", start=None), self.ai_summary(basis="title_description", start=0)):
            with self.assertRaises(ValueError):
                yt.save_summary(self.db, "abcdefghijk", bad)
        yt.save_summary(self.db, "abcdefghijk", self.ai_summary(basis="title_description", start=None, kind="news"))
        hit = yt.search(self.db, self.root, ["引き継ぎ"])["results"][0]
        self.assertNotIn("time_url", hit)
        self.assertEqual((hit["evidence"][0]["start_sec"], hit["review_on"], hit["review_due"]),
                         (None, "2026-12-08", yt.today() >= "2026-12-08"))

    def test_caption_summary_is_not_downgraded(self):
        self.add_ai()
        self.db.execute("UPDATE videos SET caption_status='available',summary='字幕からの要約'")
        self.db.commit()
        with self.assertRaises(ValueError):
            yt.save_summary(self.db, "abcdefghijk", self.ai_summary(), replace=True)

    def test_transient_caption_is_read_checked_and_deleted(self):
        spoken = "これは合成の字幕なのでどこにも残してはいけない長い長い一文であり要約にそのまま写すと断られるはずの文です"
        def fake(*args, timeout=None):
            if "--dump-single-json" in args:
                return json.dumps({"availability": "public", "automatic_captions": {"ja": [{"ext": "json3"}]}})
            Path(args[args.index("-o") + 1].replace("%(ext)s", "ja.json3")).write_text(json.dumps({"events": [
                {"tStartMs": 42500, "segs": [{"utf8": spoken}]}]}), encoding="utf-8")
            return ""
        self.add_ai()
        yt.save_summary(self.db, "abcdefghijk", self.ai_summary())
        with tempfile.TemporaryDirectory() as folder, patch.object(yt, "ytdlp", side_effect=fake), patch.object(yt.time, "sleep"):
            with self.assertRaises(ValueError):
                yt.transient_caption(self.db, self.root, "abcdefghijk", self.root / "captions")
            path = Path(yt.transient_caption(self.db, self.root, "abcdefghijk", folder)["file"])
            self.assertEqual([p.name for p in Path(folder).iterdir()], [path.name])
            good = dict(self.ai_summary(basis="captions_transient", start=42, steps=["設定する"]), summary="要約" * 150)
            for bad in (dict(good, summary="要約" * 150 + spoken), self.ai_summary(basis="captions_transient", start=42),
                        dict(good, ai_notes=dict(good["ai_notes"], evidence=[{"claim": "c", "start_sec": 90}])),
                        dict(self.ai_summary(), summary="要約" * 150)):
                with self.assertRaises(ValueError):
                    yt.save_summary(self.db, "abcdefghijk", bad, replace=True, transient=path)
            with self.assertRaises(ValueError):  # no proof that a caption was read
                yt.save_summary(self.db, "abcdefghijk", good, replace=True)
            self.assertTrue(path.exists())
            self.assertTrue(yt.save_summary(self.db, "abcdefghijk", good, replace=True, transient=path)["caption_deleted"])
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertNotIn(spoken, "\n".join(self.db.iterdump()))
        row = self.db.execute("SELECT * FROM videos").fetchone()
        self.assertEqual((row["summary_basis"], row["caption_status"], row["caption_segments"]), ("captions_transient", "pending", None))
        stat = yt.stats(self.db)["ai_x"]
        self.assertEqual((stat["summaries_captions_transient"], stat["summaries_without_captions"]), (1, 0))
        with self.assertRaises(ValueError):  # not downgraded
            yt.save_summary(self.db, "abcdefghijk", self.ai_summary(), replace=True)
        self.add(vid="01234567890")
        with self.assertRaises(ValueError):  # ordinary sources keep using captions
            yt.transient_caption(self.db, self.root, "01234567890", tempfile.gettempdir())

    def test_push_sends_ai_notes_last_and_only_when_present(self):
        self.add()
        channels = self.channels(test="kamiooya", ai_x="kamiooya")
        remote = self.fake_remote()
        self.assertNotIn("ai_notes_changed", yt.remote_store.push(self.db, remote, channels))
        # Columns of yt_videos stay the same, so the existing table and rows are untouched.
        self.assertNotIn("summary_basis", remote.sent[0][1][0])
        self.add_ai(vid="01234567890")
        yt.save_summary(self.db, "01234567890", self.ai_summary())
        remote.sent.clear()
        self.assertEqual(yt.remote_store.push(self.db, remote, channels)["ai_notes_pushed"], 1)
        self.assertEqual([t for t, _ in remote.sent], ["yt_videos", "yt_ai_notes"])
        note = remote.sent[1][1][0]
        self.assertEqual((note["summary_basis"], note["evidence"][0]["start_sec"]), ("description_chapters", 90))
        channels["ai_x"] = {}
        self.assertNotIn("ai_notes_changed", yt.remote_store.push(self.db, self.fake_remote(), channels, full=True))


if __name__ == "__main__":
    unittest.main()
