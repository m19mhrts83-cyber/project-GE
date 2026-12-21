#!/usr/bin/env python3
"""業者リストの送信元メールを OWNER_EMAIL から読む（人に渡せる作り・12/21週 500室）。

ネットワーク・Mac・Supabase 不要。メールは example.com の架空。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_vendor_list as vl  # noqa: E402

NO_FILE = Path(tempfile.gettempdir()) / "no_such_env_jarvis_private_20261221"


class OwnerEmailTests(unittest.TestCase):
    def test_settings_value_wins(self):
        with mock.patch.dict("os.environ", {"OWNER_EMAIL": "env@example.com"}):
            self.assertEqual(vl.owner_email({"outreach_from": "ledger@example.com"}), "ledger@example.com")

    def test_env_used_when_settings_empty(self):
        with mock.patch.dict("os.environ", {"OWNER_EMAIL": "owner@example.com"}):
            self.assertEqual(vl.owner_email({}), "owner@example.com")

    def test_private_file_used_when_env_empty(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ".env.jarvis_private"
            p.write_text('# memo\nOWNER_EMAIL="file@example.com"\n', encoding="utf-8")
            with mock.patch.object(vl, "JARVIS_PRIVATE", p), mock.patch.dict("os.environ", {"OWNER_EMAIL": ""}):
                self.assertEqual(vl.owner_email(None), "file@example.com")

    def test_missing_stops_with_clear_message(self):
        with mock.patch.object(vl, "JARVIS_PRIVATE", NO_FILE), mock.patch.dict("os.environ", {"OWNER_EMAIL": ""}):
            with self.assertRaises(SystemExit) as cm:
                vl.owner_email({})
        self.assertIn("OWNER_EMAIL が未設定", str(cm.exception))
        self.assertIn("personal.example.env", str(cm.exception))

    def test_batch_fields_do_not_stop_when_missing(self):
        with mock.patch.object(vl, "JARVIS_PRIVATE", NO_FILE), mock.patch.dict("os.environ", {"OWNER_EMAIL": ""}):
            f = vl.outreach_from_fields({})
        self.assertTrue(f["outreach_from_missing"])
        self.assertEqual(f["outreach_from"], "")
        self.assertIn("OWNER_EMAIL", f["outreach_from_note"])
        with mock.patch.dict("os.environ", {"OWNER_EMAIL": "owner@example.com"}):
            self.assertEqual(vl.outreach_from_fields({}), {"outreach_from": "owner@example.com"})

    def test_form_contact_needs_email(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ".env.jarvis_private"
            p.write_text("PERSONAL_NAME=例 太郎\n", encoding="utf-8")
            with mock.patch.object(vl, "JARVIS_PRIVATE", p), mock.patch.dict("os.environ", {"OWNER_EMAIL": ""}):
                self.assertIsNone(vl.load_form_contact())
            p.write_text("PERSONAL_NAME=例 太郎\nOWNER_EMAIL=taro@example.com\n", encoding="utf-8")
            with mock.patch.object(vl, "JARVIS_PRIVATE", p), mock.patch.dict("os.environ", {"OWNER_EMAIL": ""}):
                self.assertEqual(vl.load_form_contact()["email"], "taro@example.com")

    def test_no_owner_address_in_code(self):
        src = (REPO / "scripts" / "jarvis_kurashift_vendor_list.py").read_text(encoding="utf-8")
        self.assertNotIn("@gmail.com", src)


if __name__ == "__main__":
    unittest.main()
