#!/usr/bin/env python3
"""オプチャ md → DB → 公開 → 埋め込み の突き合わせと夜の点検 N9（DB・ネットワーク不要）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_night_precheck_openchat as oc  # noqa: E402
import jarvis_openchat_reconcile as rc  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 8, 21, 10, tzinfo=JST)


def md(i, content="本文"):
    return {"id": i, "content": content}


def db(i, status="ready", created="2026-12-01T00:00:00+00:00", source="line_openchat"):
    return {"id": i, "ingest_status": status, "created_at": created, "source_system": source}


class ReconcileTests(unittest.TestCase):
    def test_all_present_and_searchable(self):
        c = rc.reconcile([md("a"), md("b")], [db("a"), db("b", "excluded")], set(), NOW)
        self.assertEqual(c["missing_in_db"], 0)
        self.assertEqual((c["md_ready"], c["md_excluded"]), (1, 1))
        self.assertEqual(c["searchable_semantic"], 1)
        self.assertEqual(c["staging_all"], 0)

    def test_missing_counted_separately_from_duplicate_blocks(self):
        entries = [md("a"), md("a"), md("b", "x"), md("b", "y"), md("c")]
        c = rc.reconcile(entries, [db("a"), db("b")], set(), NOW)
        self.assertEqual(c["md_entries"], 5)
        self.assertEqual(c["md_ids"], 3)
        self.assertEqual(c["md_dup_blocks"], 2)  # 同じ id の重複は抜けではない
        self.assertEqual(c["md_dup_variant_ids"], 1)  # 本文の後半だけ違う重複
        self.assertEqual(c["missing_in_db"], 1)

    def test_staging_and_attachment_rows(self):
        rows = [db("a", "staging"), db("att", source="line_openchat_attachment"), db("old")]
        c = rc.reconcile([md("a")], rows, set(), NOW)
        self.assertEqual(c["md_staging"], 1)
        self.assertEqual(c["staging_all"], 1)
        self.assertEqual(c["db_other_rows"], 1)  # 添付は md に無くてよい
        self.assertEqual(c["db_md_rows_not_in_md"], 1)

    def test_embedding_wait_vs_stale_uses_created_at(self):
        fresh = (NOW - timedelta(hours=3)).isoformat()
        rows = [db("new", created=fresh), db("old")]
        c = rc.reconcile([md("new"), md("old")], rows, {"new", "old"}, NOW)
        self.assertEqual(c["ready_no_embedding"], 2)
        self.assertEqual(c["ready_no_embedding_stale"], 1)
        self.assertEqual(c["searchable_semantic"], 0)

    def test_run_failure_writes_failed_not_zero(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(rc, "RECONCILE_HEALTH", Path(d) / "h.json"), \
                mock.patch.object(rc, "run", side_effect=RuntimeError("x")):
            self.assertEqual(rc.main(["--write-health"]), 1)
            v = json.loads((Path(d) / "h.json").read_text())
            self.assertEqual(v["state"], "failed")
            self.assertNotIn("counts", v)

    def test_run_ok_writes_counts_only(self):
        result = {"at": NOW.isoformat(), "state": "ok",
                  "counts": rc.reconcile([md("a")], [db("a")], set(), NOW)}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(rc, "RECONCILE_HEALTH", Path(d) / "h.json"), \
                mock.patch.object(rc, "run", return_value=result):
            self.assertEqual(rc.main(["--write-health"]), 0)
            v = json.loads((Path(d) / "h.json").read_text())
            self.assertEqual(v["counts"]["md_ids"], 1)
            self.assertTrue(all(isinstance(x, int) for x in v["counts"].values()))


def health(hours_ago=1.0, state="ok", **counts):
    base = rc.reconcile([md("a")], [db("a")], set(), NOW)
    base.update(counts)
    return {"at": (NOW - timedelta(hours=hours_ago)).isoformat(), "state": state, "counts": base}


class NightN9Tests(unittest.TestCase):
    def test_ok(self):
        ab, info = oc.check_n9(health(), NOW, True)
        self.assertEqual(ab, [])
        self.assertTrue(any("突き合わせ" in x for x in info))

    def test_missing_record_is_red(self):
        ab, _ = oc.check_n9(None, NOW, True)
        self.assertTrue(ab)

    def test_not_run_red_and_yellow(self):
        ab, _ = oc.check_n9(health(hours_ago=rc.NIGHT_RED_HOURS + 1), NOW, True)
        self.assertTrue(any("実行されていない" in x for x in ab))
        ab, info = oc.check_n9(health(hours_ago=rc.NIGHT_YELLOW_HOURS + 1), NOW, True)
        self.assertEqual(ab, [])
        self.assertTrue(any("黄" in x for x in info))

    def test_failed_is_red(self):
        ab, _ = oc.check_n9({"at": NOW.isoformat(), "state": "failed", "reason": "APIError"}, NOW, True)
        self.assertTrue(any("読めなかった" in x for x in ab))

    def test_gaps_are_red(self):
        for key, word in (("missing_in_db", "DB に無い"), ("staging_all", "staging"),
                          ("ready_no_embedding_stale", "埋め込み"), ("md_routes_missing", "md が無い")):
            ab, _ = oc.check_n9(health(**{key: 2}), NOW, True)
            self.assertTrue(any(word in x for x in ab), key)

    def test_fresh_embedding_wait_is_not_red(self):
        ab, _ = oc.check_n9(health(ready_no_embedding=80), NOW, True)
        self.assertEqual(ab, [])

    def test_past_day_skipped(self):
        ab, info = oc.check_n9(None, NOW, False)
        self.assertEqual(ab, [])
        self.assertTrue(info)


class RunnerWiringTests(unittest.TestCase):
    def test_runner_reconciles_after_publish_before_resume(self):
        text = (REPO / "launchd" / "openchat_md_db_sync_runner.sh").read_text(encoding="utf-8")
        i_pub = text.index("jarvis_openchat_publish.py\" --apply")
        i_rec = text.index("jarvis_openchat_reconcile.py\" --write-health")
        i_resume = text.index("\n  resume_watch\n")
        self.assertLess(i_pub, i_rec)
        self.assertLess(i_rec, i_resume)


if __name__ == "__main__":
    unittest.main()
