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


class MacPushKeepsM19m(unittest.TestCase):
    """Mac の 05:00 夜間トリアージ（account=admin 固定）が m19m 宛の行を admin に戻さない。"""

    def _push(self, remote_row, local_item):
        import json
        import tempfile

        try:
            import jarvis_dashboard_push as dp
        except ModuleNotFoundError:  # supabase 未導入の環境
            self.skipTest("supabase 未導入")
        up = []

        class Q:
            def __init__(self, t):
                self.t = t

            def select(self, *_):
                return self

            def in_(self, *_):
                return self

            def upsert(self, rows, **_):
                if self.t == "triage_items":
                    up.extend(rows)
                return self

            def execute(self):
                return type("R", (), {"data": [remote_row] if remote_row else []})()

        class SB:
            def table(self, t):
                return Q(t)

        with tempfile.TemporaryDirectory() as d:
            qp = Path(d) / "queue.json"
            qp.write_text(json.dumps({"items": [local_item]}), encoding="utf-8")
            with mock.patch.object(dp, "QUEUE_PATH", qp):
                dp.push_triage(SB())
        return up[0]

    def test_remote_m19m_is_kept(self):
        remote = {"id": "gha-1", "status": "pending", "kind": "mail", "account": "m19m", "payload": {"mailbox_account": "admin"}}
        row = self._push(remote, {"id": "gha-1", "account": "admin", "kind": "skim", "lane": "general"})
        self.assertEqual((row["account"], row["kind"], row["payload"]["mailbox_account"]), ("m19m", "mail", "admin"))

    def test_plain_admin_unchanged(self):
        row = self._push(None, {"id": "gha-2", "account": "admin", "kind": "skim", "lane": "general"})
        self.assertEqual((row["account"], row["kind"]), ("admin", "skim"))
        self.assertNotIn("mailbox_account", row["payload"])


class MacQueueKeepsToAccount(unittest.TestCase):
    """jarvis_night_triage.queue_item_fields が to_account を書き写す（落とすと push の m19m の枝が通らない）。"""

    def test_to_account_copied_and_reaches_row(self):
        try:
            import jarvis_night_triage as nt
            import jarvis_dashboard_push as dp  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("依存パッケージ未導入")
        c = {"id": "x1", "lane": "general", "account": "admin", "to_account": "m19m", "subject": "件名", "from_email": "a@b.example"}
        it = nt.queue_item_fields(c, {"status": "pending", "kind": "skim"})
        self.assertEqual(it["to_account"], "m19m")
        helper = MacPushKeepsM19m()
        helper.skipTest = self.skipTest
        row = helper._push(None, it)
        self.assertEqual((row["account"], row["payload"]["mailbox_account"]), ("m19m", "admin"))
