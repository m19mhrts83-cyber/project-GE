"""admin 受信箱に転送で届いた m19m 宛メールの見分け（アイテム443・2026-12-12）。

実アドレスはコードに書かない。テストは架空の gmail アドレスを環境変数で渡す。
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_account as a  # noqa: E402

def addr(local, dom):
    return local + "@" + dom


ME = addr("taro.example77", "gmail.com")


class Detect(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"JARVIS_M19M_ADDRESS": ME, "JARVIS_M19M_PEOPLE_DOMAINS": "juku.example.com"})
        p.start()
        self.addCleanup(p.stop)

    def test_to_is_m19m(self):
        self.assertEqual(a.detect_to_account({"to": ME}), "m19m")

    def test_dots_and_plus_ignored(self):
        self.assertEqual(a.detect_to_account({"to": "Taro <" + addr("tar.o.example77+x", "googlemail.com") + ">"}), "m19m")

    def test_cc_and_original_to(self):
        self.assertEqual(a.detect_to_account({"to": "list@x.example", "cc": ME}), "m19m")
        self.assertEqual(a.detect_to_account({"to": "undisclosed-recipients:;", "x-original-to": ME}), "m19m")

    def test_admin_addressed_stays_admin(self):
        self.assertEqual(a.detect_to_account({"to": addr("admin", "livingsupport-matsu.co.jp") + ", " + ME}), "admin")
        self.assertEqual(a.detect_to_account({"to": "someone@x.example"}), "admin")

    def test_unset_env_is_admin(self):
        with mock.patch.dict(os.environ, {"JARVIS_M19M_ADDRESS": ""}):
            self.assertEqual(a.detect_to_account({"to": ME}), "admin")

    def test_people_notice_raised_only_for_m19m(self):
        self.assertEqual(a.row_fields("m19m", "skim", "x@juku.example.com", "メッセージが届きました"), ("m19m", "mail", "admin"))
        self.assertEqual(a.row_fields("m19m", "skim", "x@y.example", "【重要】明日の面談について"), ("m19m", "mail", "admin"))
        self.assertEqual(a.row_fields("m19m", "skim", addr("x", "town.ed.jp"), "お知らせ"), ("m19m", "mail", "admin"))
        self.assertEqual(a.row_fields("m19m", "skim", "x@news.example", "中学入試いよいよ本番")[1], "skim")
        self.assertEqual(a.row_fields("admin", "skim", "x@y.example", "明日の面談について"), ("admin", "skim", "admin"))

    def test_people_promo_not_raised(self):
        self.assertEqual(a.row_fields("m19m", "skim", "x@y.example", "【体験授業】冬期講習の入会キャンペーン")[1], "skim")

    def test_mailbox_of(self):
        self.assertEqual(a.mailbox_of({"account": "m19m", "payload": {"mailbox_account": "admin"}}), "admin")
        self.assertEqual(a.mailbox_of({"account": "estate", "payload": {}}), "estate")


if __name__ == "__main__":
    unittest.main()
