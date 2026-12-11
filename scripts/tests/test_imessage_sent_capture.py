"""iMessage 取込が自分の送信文（is_from_me=1）も残し、二重に書かないこと（2026-12-11）。架空データのみ。"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"))

import imessage_to_yoritoori as m  # noqa: E402

MD_HEAD = "# やり取り\n\n## やり取り（時系列）\n\n"
PHONE = "+819000000001"


def apple_ns(dt: datetime) -> int:
    return int((dt.timestamp() - m.APPLE_EPOCH) * 1_000_000_000)


def make_chat_db(rows):
    """rows: [(rowid, text, dt, is_from_me, handle_id, assoc_type)]"""
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, date INTEGER,
          attributedBody BLOB, handle_id INTEGER, is_from_me INTEGER, associated_message_type INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, transfer_name TEXT,
          mime_type TEXT, is_sticker INTEGER);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        """
    )
    conn.execute("INSERT INTO handle VALUES (1, ?)", (PHONE,))
    conn.execute("INSERT INTO handle VALUES (2, '+819099999999')")
    conn.execute("INSERT INTO chat_handle_join VALUES (10, 1)")
    for rowid, text, dt, fm, hid, assoc in rows:
        conn.execute(
            "INSERT INTO message VALUES (?,?,?,NULL,?,?,?)",
            (rowid, text, apple_ns(dt), hid, fm, assoc),
        )
        conn.execute("INSERT INTO chat_message_join VALUES (10, ?)", (rowid,))
    return conn


class SentCaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "P1").mkdir()
        self.md = base / "P1" / m.YORITOORI_FILENAME
        self.md.write_text(MD_HEAD, encoding="utf-8")
        self.processed = base / "processed.json"
        self.patches = [
            mock.patch.object(m, "BASE_DIR", base),
            mock.patch.object(m, "PROCESSED_JSON", self.processed),
            mock.patch.object(m, "mirror_yoritoori_md_to_gitrepos", lambda p: None),
        ]
        for p in self.patches:
            p.start()
        self.p2p = {m.normalize_phone(PHONE): {"name": "架空パートナー", "folder": "P1", "phones": [PHONE]}}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_sent_and_received_get_labels(self):
        conn = make_chat_db([
            (1, "受け取った文です", datetime(2026, 12, 1, 10, 0), 0, 1, 0),
            (2, "こちらから送った文です", datetime(2026, 12, 1, 10, 5), 1, 1, 0),
        ])
        self.assertEqual(m.sync_new_messages(conn, self.p2p), 2)
        text = self.md.read_text(encoding="utf-8")
        self.assertIn("｜架空パートナー｜相手から返信（SMS/iMessage）｜", text)
        self.assertIn("### 2026/12/01 10:05｜架空パートナー｜自分から送信（SMS/iMessage）｜", text)
        # 2回目は処理済み ROWID で何もしない
        self.assertEqual(m.sync_new_messages(conn, self.p2p), 0)
        self.assertEqual(text.count("自分から送信"), self.md.read_text(encoding="utf-8").count("自分から送信"))

    def test_sent_with_zero_handle_resolved_from_chat(self):
        conn = make_chat_db([(1, "ハンドル0の送信", datetime(2026, 12, 1, 9, 0), 1, 0, 0)])
        self.assertEqual(m.sync_new_messages(conn, self.p2p), 1)
        self.assertIn("自分から送信（SMS/iMessage）", self.md.read_text(encoding="utf-8"))

    def test_reaction_not_saved_as_sent(self):
        conn = make_chat_db([(1, "「X」にいいねしました", datetime(2026, 12, 1, 9, 0), 1, 1, 2000)])
        self.assertEqual(m.sync_new_messages(conn, self.p2p), 0)
        self.assertNotIn("自分から送信", self.md.read_text(encoding="utf-8"))

    def test_sent_already_written_by_send_script_is_skipped(self):
        # yoritoori_send.py は送る前に「自分から送信」＋件名（iMessage）で書く
        self.md.write_text(
            MD_HEAD
            + "### 2026/12/01 10:03｜架空パートナー｜自分から送信｜要約\n\n"
            + "**件名**: （iMessage）\nこちらから 送った文です\n\n---\n",
            encoding="utf-8",
        )
        conn = make_chat_db([(5, "こちらから送った文です", datetime(2026, 12, 1, 10, 5), 1, 1, 0)])
        self.assertEqual(m.sync_new_messages(conn, self.p2p), 0)
        text = self.md.read_text(encoding="utf-8")
        self.assertNotIn("SMS/iMessage", text)
        # 二重で省いた時も ROWID は進める
        self.assertIn('"max_rowid": 5', self.processed.read_text())

    def test_other_sent_label_variant_counts(self):
        self.md.write_text(
            MD_HEAD + "### 2026/12/01 10:05｜架空パートナー｜こちらから送信（iMessage）｜要約\n\n同じ文\n\n---\n",
            encoding="utf-8",
        )
        self.assertTrue(m.sent_already_recorded(self.md.read_text(), "2026/12/01 10:06", "同じ文"))

    def test_far_apart_same_text_is_not_duplicate(self):
        self.md.write_text(
            MD_HEAD + "### 2026/12/01 08:00｜架空パートナー｜自分から送信｜要約\n\nよろしくお願いします\n\n---\n",
            encoding="utf-8",
        )
        self.assertFalse(m.sent_already_recorded(self.md.read_text(), "2026/12/01 10:00", "よろしくお願いします"))

    def test_received_with_same_text_is_not_treated_as_sent(self):
        self.md.write_text(
            MD_HEAD + "### 2026/12/01 10:00｜架空パートナー｜相手から返信（SMS/iMessage）｜要約\n\n了解です\n\n---\n",
            encoding="utf-8",
        )
        self.assertFalse(m.sent_already_recorded(self.md.read_text(), "2026/12/01 10:01", "了解です"))

    def test_backfill_inserts_in_date_order_and_is_idempotent(self):
        self.md.write_text(
            MD_HEAD
            + "### 2026/12/03 10:00｜架空パートナー｜相手から返信（SMS/iMessage）｜新\n\n新しい\n\n---\n\n"
            + "### 2026/11/01 10:00｜架空パートナー｜相手から返信（SMS/iMessage）｜古\n\n古い\n\n---\n",
            encoding="utf-8",
        )
        conn = make_chat_db([(1, "間に入る送信", datetime(2026, 11, 15, 12, 0), 1, 1, 0)])
        c = m.backfill_sent(conn, self.p2p, since=datetime(2026, 11, 1), limit=100, dry_run=True)
        self.assertEqual(c["appended"], 1)
        self.assertNotIn("間に入る送信", self.md.read_text(encoding="utf-8"))

        c = m.backfill_sent(conn, self.p2p, since=datetime(2026, 11, 1), limit=100, dry_run=False)
        self.assertEqual(c["appended"], 1)
        text = self.md.read_text(encoding="utf-8")
        self.assertLess(text.index("新しい"), text.index("間に入る送信"))
        self.assertLess(text.index("間に入る送信"), text.index("古い"))

        c = m.backfill_sent(conn, self.p2p, since=datetime(2026, 11, 1), limit=100, dry_run=False)
        self.assertEqual((c["appended"], c["duplicate"]), (0, 1))

    def test_backfill_ignores_received(self):
        conn = make_chat_db([(1, "受信は補わない", datetime(2026, 11, 15, 12, 0), 0, 1, 0)])
        c = m.backfill_sent(conn, self.p2p, since=datetime(2026, 11, 1), limit=100, dry_run=False)
        self.assertEqual(c["scanned"], 0)


if __name__ == "__main__":
    unittest.main()
