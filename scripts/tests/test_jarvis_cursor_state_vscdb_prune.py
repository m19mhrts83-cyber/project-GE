"""jarvis_cursor_state_vscdb_prune.py のテスト。

一時フォルダに作った小さな SQLite だけを使う。本物の Cursor の DB・プロセスには触らない
（ホームも一時フォルダに差し替え、Cursor の起動確認は必ず差し替える）。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_cursor_state_vscdb_prune as prune  # noqa: E402

DAY_MS = 86_400_000


def make_db(path: Path) -> None:
    now = int(time.time() * 1000)
    new, old = now - 2 * DAY_MS, now - 90 * DAY_MS
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
    con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
    con.execute("CREATE TABLE composerHeaders (composerId TEXT, createdAt INTEGER, lastUpdatedAt INTEGER)")
    con.executemany("INSERT INTO ItemTable VALUES (?, ?)", [("theme", "dark"), ("bubbleId:old:x", "setting")])
    con.executemany(
        "INSERT INTO composerHeaders VALUES (?, ?, ?)", [("new", old, new), ("old", old, old)]
    )
    con.executemany(
        "INSERT INTO cursorDiskKV VALUES (?, ?)",
        [
            ("composerData:new", json.dumps({"createdAt": old, "lastUpdatedAt": new}).encode()),
            ("composerData:old", json.dumps({"createdAt": old, "lastUpdatedAt": old}).encode()),
            ("composerData:nodate", "{}"),
            ("composerData:broken", None),
            ("bubbleId:new:1", "n" * 100),
            ("bubbleId:old:1", "o" * 100),
            ("bubbleId:old:2", None),
            ("bubbleId:nodate:1", "k"),
            ("checkpointId:new:1", "c"),
            ("agentKv:blob:1", "a"),
            ("inlineDiff:1", "d"),
            ("otherKey", "z"),
        ],
    )
    con.commit()
    con.close()


def dump(path: Path) -> dict:
    con = sqlite3.connect(str(path))
    try:
        return {
            t: sorted(con.execute(f"SELECT * FROM {t}").fetchall(), key=lambda r: r[0])
            for t in ("ItemTable", "cursorDiskKV", "composerHeaders")
        }
    finally:
        con.close()


def kv_keys(path: Path) -> set:
    return {row[0] for row in dump(path)["cursorDiskKV"]}


KEPT = {
    "composerData:new", "composerData:nodate", "composerData:broken",
    "bubbleId:new:1", "bubbleId:nodate:1", "otherKey",
}


class PruneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        # 空白・#・% を含むパスでも開けること
        self.db = self.dir / "Application Support #1 50%" / "state.vscdb"
        self.db.parent.mkdir()
        make_db(self.db)
        env = {k: v for k, v in os.environ.items() if k != prune.DB_ENV}
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(prune.Path, "home", return_value=self.dir / "home"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *args, running=False, db=True):
        argv = (["--db", str(self.db)] if db else []) + list(args)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(prune, "cursor_running", return_value=running), \
                redirect_stdout(out), redirect_stderr(err):
            rc = prune.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def backups(self):
        return sorted(self.db.parent.glob("state.vscdb.jarvis-prune-backup.*"))

    def test_dry_run_changes_nothing(self):
        before = self.db.read_bytes()
        for extra in ([], ["--apply"]):  # 両方付けたら dry-run が優先
            rc, out, _ = self.run_main("--dry-run", *extra, running=True)
            self.assertEqual(rc, 0)
            self.assertIn("delete bubbleId: 2 rows", out)
            self.assertIn("delete composerData: 1 rows", out)
            self.assertIn("delete ancillary caches: 1 rows", out)
            self.assertIn("dry-run only", out)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_apply_keeps_recent_chats_and_item_table(self):
        before = dump(self.db)
        rc, _, _ = self.run_main("--apply", "--keep-days", "30")
        self.assertEqual(rc, 0)
        after = dump(self.db)
        self.assertEqual(after["ItemTable"], before["ItemTable"])
        self.assertEqual({r[0] for r in after["composerHeaders"]}, {"new"})
        self.assertEqual(kv_keys(self.db), KEPT | {"agentKv:blob:1"})
        kept = {r[0]: r[1] for r in after["cursorDiskKV"]}
        self.assertEqual(kept["bubbleId:new:1"], "n" * 100)

    def test_keep_days_moves_the_line(self):
        self.run_main("--apply", "--keep-days", "120")
        self.assertTrue({"bubbleId:old:1", "bubbleId:old:2", "composerData:old"} <= kv_keys(self.db))
        self.run_main("--apply", "--keep-days", "1")
        self.assertNotIn("bubbleId:new:1", kv_keys(self.db))

    def test_purge_options(self):
        self.run_main("--apply", "--no-purge-checkpoints", "--also-purge-agentkv")
        self.assertEqual(kv_keys(self.db), KEPT | {"checkpointId:new:1"})

    def test_backup_restores_original(self):
        before = dump(self.db)
        self.run_main("--apply")
        self.assertNotEqual(dump(self.db), before)
        (backup,) = self.backups()
        shutil.copy2(backup, self.db)
        self.assertEqual(dump(self.db), before)

    def test_apply_refuses_when_cursor_running_or_unknown(self):
        before = self.db.read_bytes()
        for running in (True, None):
            rc, _, err = self.run_main("--apply", running=running)
            self.assertEqual(rc, 3)
            self.assertIn("ERROR", err)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_bad_arguments(self):
        self.assertEqual(self.run_main()[0], 2)
        with self.assertRaises(SystemExit):
            self.run_main("--apply", "--keep-days", "-1")

    def test_db_location_order(self):
        rc, _, err = self.run_main("--dry-run", db=False)
        self.assertEqual(rc, 1)
        self.assertIn(str(self.dir / "home" / "Library"), err)
        with mock.patch.dict(os.environ, {prune.DB_ENV: str(self.db)}):
            rc, out, _ = self.run_main("--dry-run", db=False)
            self.assertEqual(rc, 0)
            self.assertIn(str(self.db), out)
            # --db が環境変数より優先
            rc, _, err = self.run_main("--dry-run", "--db", str(self.dir / "none"), db=False)
            self.assertEqual(rc, 1)


class CursorRunningTests(unittest.TestCase):
    def test_pgrep_result(self):
        for rc, want in ((0, True), (1, False), (3, None)):
            with mock.patch.object(
                prune.subprocess, "run", return_value=subprocess.CompletedProcess([], rc)
            ):
                self.assertIs(prune.cursor_running(), want)
        with mock.patch.object(prune.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(prune.cursor_running())


class HandoverTests(unittest.TestCase):
    def test_no_personal_path_in_code(self):
        text = (SCRIPTS / "jarvis_cursor_state_vscdb_prune.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertNotIn("selenium", text.lower())


if __name__ == "__main__":
    unittest.main()
