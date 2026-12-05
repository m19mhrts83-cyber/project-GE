"""業者返信の全文表示（Slack）とやり取りフォルダ（OneDrive）— 2026-12-04 松野さん依頼。

テストデータは架空の業者名・アドレス（公開リポのため）。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis_vendor_mail_text import clean_mail_body, split_for_slack  # noqa: E402
import jarvis_vendor_thread_folder as vtf  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")

REPLY_WITH_QUOTE = """松野　様

お問合せいただきありがとうございます。
みどり不動産の山田でございます。

現時点ではご希望の条件に合う物件のご紹介が難しい状況です。

何卒よろしくお願い申し上げます。

-----------------------------------------------------------------------
みどり不動産株式会社
山田 花子
〒000-0000　架空県架空市1-2-3
TEL：000-000-0000
URL ：https://example.invalid/
-----------------------------------------------------------------------

-----Original Message-----
From: 松野真治 <me@example.invalid>
Sent: Thursday, November 26, 2026 9:14 AM
To: info@example.invalid
Subject: お問い合わせ

戸建て物件の情報提供のお願い
"""

GMAIL_JA_QUOTE = """ご返信ありがとうございます。
資料を添付します。

2026年12月3日(水) 10:00 松野真治 <me@example.invalid>:
> よろしくお願いします。
> 松野
"""


class CleanMailBodyTest(unittest.TestCase):
    def test_original_message_and_signature_are_folded(self):
        c = clean_mail_body(REPLY_WITH_QUOTE)
        self.assertIn("ご紹介が難しい状況です", c.text)
        self.assertNotIn("Original Message", c.text)
        self.assertNotIn("戸建て物件の情報提供", c.text)
        self.assertNotIn("TEL", c.text)
        self.assertGreater(c.quoted_lines, 0)
        self.assertGreater(c.signature_lines, 0)
        self.assertIn("省略", c.folded_note())

    def test_gmail_japanese_quote_header(self):
        c = clean_mail_body(GMAIL_JA_QUOTE)
        self.assertEqual(c.text, "ご返信ありがとうございます。\n資料を添付します。")

    def test_separator_in_middle_is_kept(self):
        body = "前文\n━━━━━━━━━━\n本文の続き（署名ではない）\n━━━━━━━━━━\n株式会社テスト\nTEL 000"
        c = clean_mail_body(body)
        self.assertIn("本文の続き", c.text)
        self.assertNotIn("TEL", c.text)

    def test_quote_only_mail_falls_back_to_original(self):
        c = clean_mail_body("> 引用だけ")
        self.assertEqual(c.text, "> 引用だけ")

    def test_html_only(self):
        c = clean_mail_body("<html><body><p>こんにちは</p><br>物件のご案内</body></html>")
        self.assertIn("こんにちは", c.text)
        self.assertNotIn("<p>", c.text)


class SplitForSlackTest(unittest.TestCase):
    def test_long_text_is_split_under_limit(self):
        text = "\n".join(f"{i} 行目 " + "あ" * 50 for i in range(200))
        parts, truncated = split_for_slack(text, limit=1000, max_parts=50)
        self.assertFalse(truncated)
        self.assertTrue(all(len(p) <= 1000 for p in parts))
        self.assertEqual("\n".join(parts), text)

    def test_truncated_flag(self):
        parts, truncated = split_for_slack("あ\n" * 5000, limit=100, max_parts=3)
        self.assertEqual(len(parts), 3)
        self.assertTrue(truncated)


class SlackPayloadTest(unittest.TestCase):
    def test_card_shows_full_body_and_reply_count(self):
        import jarvis_vendor_reply_slack_post as post

        long_tail = "\n".join(f"段落{i} " + "い" * 80 for i in range(60))
        row = {
            "id": "re-vendor-test",
            "partner": "みどり不動産",
            "subject": "Re: お問い合わせ",
            "received_at": "2026/12/03 09:20",
            "original_body": REPLY_WITH_QUOTE.replace("何卒", long_tail + "\n何卒"),
            "draft_text": "草案",
            "payload": {"vendor_id": "x-1", "vendor_thread": {"my_replies": 2, "folder": None}},
        }
        payload = post.build_payload(row, url_mode=False)
        texts = [b["text"]["text"] for b in payload["blocks"] if b.get("type") == "section"]
        joined = "\n".join(texts)
        self.assertIn("段落59", joined)  # 900 字で切らない
        self.assertNotIn("Original Message", joined)
        self.assertIn("返信 2 回", joined)
        self.assertTrue(all(len(t) <= 3000 for t in texts))
        self.assertLessEqual(len(payload["blocks"]), 50)


def _m(mid: str, day: int, direction: str, body: str = "本文") -> vtf.ThreadMessage:
    return vtf.ThreadMessage(mid, datetime(2026, 12, day, 9, 0, tzinfo=JST), direction, f"件名{mid}", body)


class ThreadFolderTest(unittest.TestCase):
    vendor = vtf.VendorTarget(email="info@example.invalid", name="みどり不動産", vendor_id="x-1")

    def test_first_outreach_is_not_counted(self):
        msgs = [_m("a", 1, "outbound"), _m("b", 2, "inbound"), _m("c", 3, "outbound"), _m("d", 4, "outbound")]
        self.assertEqual(vtf.count_my_replies(msgs), 2)
        self.assertEqual(vtf.count_my_replies([_m("a", 1, "outbound")]), 0)

    def test_below_threshold_makes_no_folder(self):
        msgs = [_m("b", 2, "inbound"), _m("c", 3, "outbound")]
        content, mine, added = vtf.plan_write(self.vendor, msgs, existing_content=None, threshold=3, today="2026-12-04")
        self.assertIsNone(content)
        self.assertEqual(mine, 1)

    def test_threshold_creates_thread_newest_first_and_appends_once(self):
        msgs = [_m("a", 1, "outbound"), _m("b", 2, "inbound", "最初の返信"), _m("c", 3, "outbound"),
                _m("d", 4, "inbound"), _m("e", 5, "outbound"), _m("f", 6, "outbound", "三回目")]
        content, mine, added = vtf.plan_write(self.vendor, msgs, existing_content=None, threshold=3, today="2026-12-04")
        self.assertEqual(mine, 3)
        self.assertEqual(added, 6)
        self.assertIn("<!-- vendor_email: info@example.invalid -->", content)
        self.assertIn("### 2026/12/06 09:00｜みどり不動産｜自分から送信｜三回目", content)
        self.assertLess(content.index("gmail:f"), content.index("gmail:b"))  # 新しい順
        # 2 回目は増えない
        again, _, added2 = vtf.plan_write(self.vendor, msgs, existing_content=content, threshold=3, today="2026-12-04")
        self.assertIsNone(again)
        self.assertEqual(added2, 0)
        # 新着 1 件は見出し直下に足す（しきい値に関係なく）
        more = msgs + [_m("g", 7, "inbound", "追加の返信")]
        nxt, _, added3 = vtf.plan_write(self.vendor, more, existing_content=content, threshold=99, today="2026-12-07")
        self.assertEqual(added3, 1)
        self.assertLess(nxt.index("gmail:g"), nxt.index("gmail:f"))

    def test_newsletter_and_double_delivery_are_dropped(self):
        msgs = [_m("a", 2, "inbound", "個別の返信"), _m("b", 3, "inbound", "メルマガ本文"),
                _m("c", 4, "outbound", "返事"), _m("d", 4, "outbound", "返事")]
        msgs[3].subject = msgs[2].subject
        kept = vtf.dedupe_and_filter(msgs, lambda subj, body: "メルマガ" in body)
        self.assertEqual([m.msg_id for m in kept], ["a", "c"])

    def test_scan_existing_and_folder_name(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            d = base / vtf.safe_folder_name("みどり 不動産/本店")
            d.mkdir()
            (d / vtf.YORITOORI_FILENAME).write_text(vtf.new_file_text(self.vendor, 3, 3, "2026-12-04"), encoding="utf-8")
            (base / "P101_相手").mkdir()
            found = vtf.scan_existing_folders(base)
            self.assertEqual(list(found), ["info@example.invalid"])
            self.assertEqual(d.name, "V_みどり不動産_本店")
            targets = vtf.merge_targets([], found)
            self.assertEqual(targets["info@example.invalid"].name, "みどり不動産")

    def test_threshold_setting_env(self):
        old = os.environ.get("JARVIS_VENDOR_THREAD_MIN_REPLIES")
        try:
            os.environ["JARVIS_VENDOR_THREAD_MIN_REPLIES"] = "5"
            self.assertEqual(vtf.min_replies_setting(), 5)
            self.assertEqual(vtf.min_replies_setting(2), 2)
            del os.environ["JARVIS_VENDOR_THREAD_MIN_REPLIES"]
            self.assertEqual(vtf.min_replies_setting(), 3)
        finally:
            if old is not None:
                os.environ["JARVIS_VENDOR_THREAD_MIN_REPLIES"] = old


class SharedSenderTest(unittest.TestCase):
    def test_shared_sender_is_not_a_target(self) -> None:
        rows = [
            {"id": "a", "from_email": "noreplyto@portal.example.invalid", "partner": "みどり不動産"},
            {"id": "b", "from_email": "info@example.invalid", "partner": "あおば不動産"},
        ]
        self.assertEqual(list(vtf.merge_targets(rows, {})), ["info@example.invalid"])


if __name__ == "__main__":
    unittest.main()
