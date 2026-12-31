"""116 の続く赤: 🟢 の戻り・了承だけの返信メール・未提示の拾い出し（KPI アイテム589）。例は全て架空。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_chat_ack as ack  # noqa: E402
import jarvis_mail_action_slack_post as ma  # noqa: E402
import jarvis_mail_ops_signal as ms  # noqa: E402
import jarvis_night_triage_ops_report as rep  # noqa: E402
import jarvis_red_streaks as rs  # noqa: E402

QUOTE = (
    "\n\n-----Original Message-----\nFrom: 山田\nSent: Sunday, November 1, 2026 10:45 PM\nSubject: 書類のお持ち込み\n\n"
    "11月2日（月）の11時30分ごろに伺います。ご都合はいかがでしょうか。"
)


class MailAckTests(unittest.TestCase):
    def test_ack_only(self):
        for head in (
            "山田 太郎　様\n\nかしこまりました。\n11/2　11：30　よろしくお願いいたします。\n\n\n見本商工会\n佐藤",
            "山田様\n\nお世話になります。\n\nご質問の件、ご教示頂きありがとうございました。\n引き続き募集させて頂きます。\n\n株式会社見本\n佐藤",
        ):
            self.assertTrue(ack.is_mail_ack_only(head + QUOTE), head)

    def test_kept(self):
        for head in (
            "かしこまりました。\n11/2　14：00　よろしくお願いいたします。",  # 違う時刻
            "かしこまりました。\n11/3　11：30　よろしくお願いいたします。",  # 違う日
            "承知しました。\n鍵の場所を教えてください。",
            "承知しました。\n印鑑もお持ちください",  # 句点の無い依頼を署名とみなさない
            "承知しました。\n通帳の写しも必要です",
            "募集を停止しました。",
            "引き続き募集させて頂きます。\n賃料は下げられますか？",
            "",
        ):
            self.assertFalse(ack.is_mail_ack_only(head + QUOTE), head)

    def test_without_quote_is_kept(self):
        self.assertFalse(ack.is_mail_ack_only("承知しました。"))

    def test_not_red_but_counted(self):
        row = {"id": "x", "lane": "partner", "kind": "mail", "status": "pending", "partner": "見本",
               "received_at": "2026/11/02 09:00", "subject": "Re: 見本", "original_body": "承知しました。" + QUOTE}
        s = ms.classify([row], date(2026, 11, 20))
        self.assertEqual((s["stale"], s["human"], s["other"]), ([], [], 1))


class RecoveryTests(unittest.TestCase):
    BASE = {"stale": [], "owner_wait": [], "human": [{}], "level": "yellow", "total": 60,
            "skim": 59, "other": 0, "reminder": 0, "vendor": 0}

    def test_green_closes_the_same_signal(self):
        red = {**self.BASE, "stale": [{"partner": "見本", "subject": "件", "_date": "2026-11-02", "_age": 4}]}
        r = rs.parse_message(ms.daily_text(red, desk_url="https://example.invalid/desk"))[0]
        g = rs.parse_message(ms.recovered_text(self.BASE))[0]
        self.assertEqual((r.key, r.color), (ms.RED_SIGNAL_KEY, "red"))
        self.assertEqual((g.key, g.color), (ms.RED_SIGNAL_KEY, "green"))

    def run_report(self, s, *, open_, source="supabase", stale_days=0):
        with mock.patch.object(sys, "argv", ["x"]), mock.patch.object(ms, "expire_old_skim", return_value=0), \
                mock.patch.object(ms, "fetch_pending", return_value=([], source)), \
                mock.patch.object(ms, "load_vendor_senders", return_value=ms.VendorSenders()), \
                mock.patch.object(ms, "classify", return_value=s), \
                mock.patch.object(ms, "red_streak_open", return_value=open_), \
                mock.patch.object(ms, "weekly_text", return_value="週次"), \
                mock.patch.object(rep, "queue_stale_days", return_value=stale_days), \
                mock.patch("builtins.print") as p:
            rep.main()
        return "\n".join(str(c.args[0]) for c in p.call_args_list if c.args)

    def test_posts_once_when_open(self):
        self.assertIn("(recovered)", self.run_report(self.BASE, open_=True))
        self.assertNotIn("(recovered)", self.run_report(self.BASE, open_=False))

    def test_no_green_while_owner_wait_or_data_is_old(self):
        self.assertNotIn("(recovered)", self.run_report({**self.BASE, "owner_wait": [{}]}, open_=True))
        self.assertNotIn("(recovered)", self.run_report(self.BASE, open_=True, source="queue.json"))
        self.assertNotIn("(recovered)", self.run_report(self.BASE, open_=True, stale_days=3))

    def test_unreadable_means_no_green(self):
        with mock.patch.object(ms, "_sb", return_value=None):
            self.assertFalse(ms.red_streak_open())


class BacklogTests(unittest.TestCase):
    def test_vendor_and_notices_do_not_fill_the_slots(self):
        rows = [{"id": f"re-vendor-{i}", "kind": "mail", "lane": "general"} for i in range(30)]
        rows += [{"id": "chat1", "kind": "chat", "lane": "partner", "original_body": "資料のご準備をお願いします。"}]
        self.assertEqual([x["id"] for x in ma.pick_unshown_backlog(rows)], ["chat1"])

    def test_limit(self):
        rows = [{"id": str(i), "kind": "chat", "lane": "partner", "original_body": "確認できますか？"} for i in range(50)]
        self.assertEqual(len(ma.pick_unshown_backlog(rows)), ma.UNSHOWN_BACKLOG_LIMIT)


if __name__ == "__main__":
    unittest.main()
