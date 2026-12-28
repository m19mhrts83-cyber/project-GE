"""人に渡せる作り（アイテム455・12/28週）: 業者返信の下書きと問合せの送信元メールを設定から読む。見本の値だけ。"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

FAKE = "owner@example.com"
NO_FILE = {"JARVIS_ENV_FILE": "/nonexistent/.env"}


def _no_private_files():
    # 手元の .env.jarvis_private を読まないように、探す先を空にする
    return mock.patch("pathlib.Path.read_text", side_effect=OSError("no file"))


class VendorReplyDraftTest(unittest.TestCase):
    def setUp(self):
        import jarvis_kurashift_vendor_reply_triage as t

        self.t = t
        self.tpl = {
            "settings": {"from_name": "見本 太郎", "from_email": "", "signature": "見本 太郎\n{from_email}"},
            "templates": {"question_ack": "{vendor_name} 様\nご質問ありがとうございます。{from_email} 宛に。\n{signature}",
                          "generic": "{vendor_name} 様\n{signature}"},
        }

    def test_from_email_comes_from_env(self):
        with mock.patch.object(self.t, "load_template", return_value=self.tpl), \
                mock.patch.dict(os.environ, {"GMAIL_ESTATE_EMAIL": FAKE}):
            out = self.t.render_draft("見本不動産", "ご質問です", "確認")
        self.assertIn(f"{FAKE} 宛に", out)
        self.assertTrue(out.endswith(f"見本 太郎\n{FAKE}"))
        self.assertNotIn("{from_email}", out)

    def test_no_email_means_no_draft(self):
        with mock.patch.object(self.t, "load_template", return_value=self.tpl), \
                mock.patch.dict(os.environ, {"GMAIL_ESTATE_EMAIL": "", **NO_FILE}), _no_private_files():
            self.assertEqual(self.t.render_draft("見本不動産", "ご質問です", "確認"), "")

    def test_template_file_has_no_address(self):
        import re

        text = (SCRIPTS.parent / "config" / "kurashift_re_vendor_reply_template.yaml").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text))
        self.assertIn("{from_email}", text)


class InquiryAccountEmailTest(unittest.TestCase):
    def test_reads_env_and_blank_when_unset(self):
        import jarvis_kurashift_re_inquiry as inq

        with mock.patch.dict(os.environ, {"GMAIL_ESTATE_EMAIL": FAKE, "GMAIL_ADMIN_EMAIL": "admin@example.com"}):
            self.assertEqual(inq.account_email("estate"), FAKE)
            self.assertEqual(inq.account_email("admin"), "admin@example.com")
            self.assertEqual(inq.estate_email(), FAKE)
        with mock.patch.dict(os.environ, {"GMAIL_ESTATE_EMAIL": "", **NO_FILE}), _no_private_files():
            self.assertEqual(inq.account_email("estate"), "")
        self.assertEqual(inq.account_email("unknown"), "")


if __name__ == "__main__":
    unittest.main()
