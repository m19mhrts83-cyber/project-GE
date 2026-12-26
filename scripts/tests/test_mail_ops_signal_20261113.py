"""#ops のメール系の色を中身で決める（2026-11-13 松野さん）。"""
import os
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_mail_ops_signal as ms  # noqa: E402

TODAY = date(2026, 11, 13)  # 金曜


def item(i, lane="general", kind="skim", days_ago=0, **kw):
    d = TODAY - timedelta(days=days_ago)
    return {
        "id": str(i), "lane": lane, "kind": kind, "status": "pending",
        "received_at": d.strftime("%Y/%m/%d 09:00"), **kw,
    }


class ClassifyTests(unittest.TestCase):
    def test_only_skim_and_notices_never_red(self):
        items = [item(i, days_ago=10) for i in range(200)]
        items += [item(900 + i, kind="mail", days_ago=10, from_email="info@vpass.ne.jp",
                       subject="【Vpass】ご利用のお知らせ", original_body="配信停止はこちら")
                  for i in range(50)]
        s = ms.classify(items, TODAY)
        self.assertEqual(s["level"], "yellow")
        self.assertEqual(s["stale"], [])
        self.assertEqual(s["skim"], 200)
        self.assertEqual(s["other"], 50)

    def test_vendor_reply_not_red_but_counted(self):
        # 業者返信（516 の持ち物）は 116 の赤に入れず、数だけ別に出す（2026-12-19 続く赤の決まり②）
        items = [
            item("re-vendor-aaa", kind="mail", days_ago=10, from_email="sales@vendor.example",
                 subject="Re: お問い合わせ", original_body="ご連絡ありがとうございます。担当の者です。"),
            item("x1", kind="mail", days_ago=10, from_email="sales@vendor2.example",
                 subject="Re: ご相談", original_body="ご連絡ありがとうございます。",
                 payload={"re_vendor_reply": True}),
            item("x2", kind="mail", days_ago=0, payload={"re_vendor_reply": True}),
        ]
        s = ms.classify(items, TODAY)
        self.assertEqual(s["stale"], [])
        self.assertEqual(s["human"], [])
        self.assertEqual(s["vendor"], 3)
        self.assertEqual(s["vendor_stale"], 2)
        self.assertEqual(s["other"], 0)
        self.assertNotEqual(s["level"], "red")

    def test_vendor_line_in_daily_text(self):
        items = [
            item(1, lane="partner", kind="mail", days_ago=4, partner="P", subject="件"),
            item("re-vendor-b", kind="mail", days_ago=10),
        ]
        s = ms.classify(items, TODAY)
        self.assertEqual(s["level"], "red")
        text = ms.daily_text(s, desk_url="https://example.invalid/desk")
        self.assertIn("業者返信 1件", text)
        self.assertIn("516", text)

    def test_old_partner_is_red(self):
        s = ms.classify([item(1, lane="partner", kind="mail", days_ago=4, partner="日本総険",
                              subject="12/24満期 火災保険")], TODAY)
        self.assertEqual(s["level"], "red")
        self.assertEqual(len(s["stale"]), 1)

    def test_fresh_partner_is_yellow(self):
        s = ms.classify([item(1, lane="partner", kind="mail", days_ago=1, partner="A")], TODAY)
        self.assertEqual(s["level"], "yellow")

    def test_weekend_not_counted(self):
        # 月曜朝に金曜の分 → 平日1日
        self.assertEqual(ms.weekdays_between(date(2026, 11, 13), date(2026, 11, 16)), 1)

    def test_human_general_mail_counts(self):
        h = item(1, kind="mail", days_ago=7, from_email="taro@gmail.com",
                 subject="ご相談", original_body="松野様\nお世話になります")
        self.assertEqual(ms.classify([h], TODAY)["level"], "red")

    def test_openchat_and_activity_ignored(self):
        s = ms.classify([item(1, lane="openchat", kind="chat", days_ago=9),
                         item(2, lane="partner", kind="activity", days_ago=9)], TODAY)
        self.assertEqual(s["level"], "green")

    def test_small_backlog_green(self):
        self.assertEqual(ms.classify([item(1, days_ago=1)], TODAY)["level"], "green")


class TextTests(unittest.TestCase):
    def test_daily_text_has_explicit_red_and_names(self):
        s = ms.classify([item(1, lane="partner", kind="mail", days_ago=6, partner="リリーフコミット",
                              subject="先日のお礼と確認事項について"),
                         item(2, days_ago=1)], TODAY)
        t = ms.daily_text(s, desk_url="https://x/desk")
        self.assertEqual(t.splitlines()[1][:5], "判定: 🔴")
        self.assertIn("リリーフコミット", t)
        self.assertIn("https://x/desk", t)

    def test_weekly_pick_three_to_five(self):
        items = [item(i, lane="partner", kind="mail", days_ago=i, partner=f"P{i}") for i in range(1, 9)]
        s = ms.classify(items, TODAY)
        with mock.patch.object(ms, "datetime") as dt:
            dt.now.return_value = datetime(2026, 11, 13, 5, 0)
            picks = ms.weekly_pick(s, items)
        self.assertEqual(len(picks), 5)
        self.assertEqual(picks[0]["partner"], "P8")  # 古い順

    def test_weekly_pick_fills_to_three(self):
        items = [item(1, lane="partner", kind="mail", days_ago=1, partner="A"),
                 item(2, kind="mail", days_ago=5, from_email="info@x.jp", original_body="配信停止"),
                 item(3, kind="mail", days_ago=3, from_email="info@y.jp", original_body="配信停止")]
        s = ms.classify(items, TODAY)
        self.assertEqual(len(ms.weekly_pick(s, items)), 3)


class ExpireTests(unittest.TestCase):
    def test_no_creds_no_expire(self):
        with mock.patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": ""}):
            self.assertEqual(ms.expire_old_skim(), 0)

    def test_night_triage_local_skim_expires_at_7_days(self):
        import jarvis_night_triage as nt
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 13, 5, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        items = [item(1, days_ago=8), item(2, days_ago=3), item(3, kind="mail", days_ago=8),
                 item(4, lane="partner", kind="mail", days_ago=22)]
        n = nt.expire_stale_pending(items, now=now)
        self.assertEqual(n, 2)
        self.assertEqual([i["status"] for i in items], ["skipped", "pending", "pending", "skipped"])


class AutoReplyTests(unittest.TestCase):
    """問い合わせフォームの自動返信は要対応の色に入れない（2026-11-26）。架空文のみ。"""

    def _mail(self, subject, **kw):
        return item(1, kind="mail", days_ago=14, from_email="noreply@example.com",
                    subject=subject, original_body="ご担当者様 問い合わせを受け付けました", **kw)

    def test_auto_reply_subjects_are_not_stale(self):
        for subj in ("【自動返信】お問い合わせありがとうございます", "お問い合わせありがとうございます",
                     "ご予約を受け付けました", "Auto-Reply: sample"):
            s = ms.classify([self._mail(subj)], TODAY)
            self.assertEqual(s["level"], "green", subj)
            self.assertEqual(s["stale"], [], subj)
            self.assertEqual(s["other"], 1, subj)

    def test_auto_submitted_header_wins(self):
        s = ms.classify([self._mail("確認のご連絡", payload={"auto_submitted": "auto-replied"})], TODAY)
        self.assertEqual(s["stale"], [])

    def test_ambiguous_still_counts(self):
        # 語がなく、ヘッダも no → 従来どおり数える
        m = self._mail("見積の件", payload={"auto_submitted": "no"})
        m["from_email"] = "taro@gmail.com"  # public-ok 架空のテスト用
        s = ms.classify([m], TODAY)
        self.assertEqual(s["level"], "red")

    def test_partner_with_same_words_still_counts(self):
        p = item(2, lane="partner", kind="mail", days_ago=14, partner="架空商事",
                 subject="お問い合わせありがとうございます")
        self.assertEqual(ms.classify([p], TODAY)["level"], "red")


class RedRuleTests20261223(unittest.TestCase):
    """116 続く赤の決まり②⑤（2026-12-23）: 511 の催促下書きと、判断待ちが長い物は赤にしない。"""

    def _partner(self, i, **kw):
        return item(i, lane="partner", kind="mail", days_ago=14, partner="架空商事", subject="ご相談", **kw)

    def test_fields_include_payload(self):
        self.assertIn("payload", ms._FIELDS.split(","))

    def test_inquiry_reminder_not_red(self):
        by_id = item("inquiry-reminder-abc", lane="realestate", kind="mail", days_ago=10,
                     from_email="info@estate.example", subject="Re: 物件資料のご依頼",
                     original_body="お世話になっております。先日お問い合わせした件について")
        by_payload = dict(by_id, id="x2", payload={"inquiry_reminder": {"state": "ready"}})
        s = ms.classify([by_id, by_payload], TODAY)
        self.assertEqual(s["stale"], [])
        self.assertEqual(s["reminder"], 2)
        self.assertEqual(s["other"], 0)
        self.assertIn("511", ms.daily_text({**s, "stale": []}, desk_url="https://x.example"))

    def test_card_shown_over_3_days_is_yellow(self):
        it = self._partner("p1", payload={"slack_ma_posted_at": "2026-11-09T05:05:05+0900"})
        s = ms.classify([it], TODAY)  # 11/9 → 11/13 は4日
        self.assertEqual(s["level"], "yellow")
        self.assertEqual(s["stale"], [])
        self.assertEqual([h["id"] for h in s["owner_wait"]], ["p1"])
        self.assertIn("判断待ち", ms.weekly_text(s, [], desk_url="https://x.example", expired=0))

    def test_card_shown_recently_still_red(self):
        it = self._partner("p2", payload={"slack_ma_posted_at": "2026-11-11T08:00:00+0900"})
        s = ms.classify([it], TODAY)  # 2日
        self.assertEqual(s["level"], "red")
        self.assertEqual(s["owner_wait"], [])

    def test_owner_chose_wait_is_yellow(self):
        it = self._partner("p3", payload={"loopware_stay_reason": "waiting",
                                          "loopware_hesitated_at": "2026-11-05T04:19:16.594Z"})
        self.assertEqual(ms.classify([it], TODAY)["level"], "yellow")

    def test_never_shown_stays_red(self):
        s = ms.classify([self._partner("p4", payload={})], TODAY)
        self.assertEqual(s["level"], "red")
        self.assertEqual(len(s["stale"]), 1)


class VendorLedgerTests20261224(unittest.TestCase):
    """差出人がアドレスだけの業者返信も、業者台帳のアドレス・会社ドメインで 516 の持ち物にする（2026-12-24）。"""

    V = ms.VendorSenders.from_vendors([
        {"contact_email": "info@mgmt-vendor.example", "contacted_at": "2026-10-30"},   # public-ok 架空
        {"contact_email": "someone@gmail.com", "precheck_sent_at": "2026-10-30"},       # public-ok 架空（フリーメールはアドレス一致だけ）
        {"email": "sales@re-vendor.example", "contacted_at": "2026-10-30"},             # public-ok 架空
        {"contact_email": "old@old-vendor.example", "contacted_at": "2025-07-27"},      # public-ok 架空（昔声をかけた）
        {"contact_email": "nodate@nodate.example"},                                     # public-ok 架空（声をかけた日なし）
        {"contact_email": ""},
    ])

    def _mail(self, frm, lane="general", kind="mail"):
        return item("m-" + frm, lane=lane, kind=kind, days_ago=10, from_email=frm, partner=frm,
                    subject="RE: ご相談の件", original_body="ご連絡ありがとうございます。担当の者です。")

    def test_domain_match_is_vendor(self):
        s = ms.classify([self._mail("tanto@mgmt-vendor.example")], TODAY, vendors=self.V)
        self.assertEqual(s["stale"], [])
        self.assertEqual((s["vendor"], s["vendor_stale"]), (1, 1))

    def test_display_name_form(self):
        self.assertTrue(self.V.match("担当 <SALES@re-vendor.example>"))

    def test_free_mail_needs_exact_address(self):
        self.assertTrue(self.V.match("someone@gmail.com"))  # public-ok 架空のテスト用
        self.assertFalse(self.V.match("other@gmail.com"))  # public-ok 架空のテスト用

    def test_without_ledger_still_red(self):
        s = ms.classify([self._mail("tanto@mgmt-vendor.example")], TODAY)
        self.assertEqual(len(s["stale"]), 1)

    def test_unknown_domain_still_red(self):
        s = ms.classify([self._mail("taro@other.example")], TODAY, vendors=self.V)
        self.assertEqual(len(s["stale"]), 1)

    def test_partner_lane_not_vendor(self):
        s = ms.classify([self._mail("tanto@mgmt-vendor.example", lane="partner")], TODAY, vendors=self.V)
        self.assertEqual(len(s["stale"]), 1)

    def test_skim_from_vendor_stays_skim(self):
        s = ms.classify([self._mail("news@re-vendor.example", kind="skim")], TODAY, vendors=self.V)
        self.assertEqual((s["skim"], s["vendor"]), (1, 0))

    def test_old_contact_stays_red(self):
        # 1年以上前に声をかけた会社からの、今の別用件のメールは 116 に残す
        s = ms.classify([self._mail("tanto@old-vendor.example")], TODAY, vendors=self.V)
        self.assertEqual(len(s["stale"]), 1)

    def test_no_contact_date_not_vendor(self):
        self.assertFalse(self.V.match("nodate@nodate.example"))

    def test_mail_before_contact_not_vendor(self):
        self.assertFalse(self.V.match("tanto@mgmt-vendor.example", date(2026, 10, 1)))

    def test_empty_ledger_is_falsy(self):
        self.assertFalse(ms.VendorSenders())


class RedRuleTests20261225(unittest.TestCase):
    """カードの出し直しで判断待ちの日数を戻さない・[Grok調査] は人のメールにしない（2026-12-25）。"""

    def _partner(self, i, **kw):
        kw.setdefault("subject", "ご相談")
        return item(i, lane="partner", kind="mail", days_ago=14, partner="架空商事", **kw)

    def test_first_posted_wins_over_repost(self):
        it = self._partner("p1", payload={"slack_ma_first_posted_at": "2026-11-06T08:00:00+0900",
                                          "slack_ma_posted_at": "2026-11-12T13:00:00+0900"})
        s = ms.classify([it], TODAY)
        self.assertEqual(s["stale"], [])
        self.assertEqual(len(s["owner_wait"]), 1)

    def test_repost_only_still_counts_from_latest(self):
        it = self._partner("p2", payload={"slack_ma_posted_at": "2026-11-12T13:00:00+0900"})
        self.assertEqual(ms.classify([it], TODAY)["level"], "red")

    def test_grok_handoff_not_human(self):
        it = self._partner("g1", subject="[Grok調査] 架空市 架空町 400万")
        s = ms.classify([it], TODAY)
        self.assertEqual(s["stale"], [])
        self.assertEqual(s["other"], 1)

    def test_grok_word_elsewhere_still_counts(self):
        it = self._partner("g2", subject="Re: [Grok調査] の件で相談")
        self.assertEqual(ms.classify([it], TODAY)["level"], "red")


class FirstPostedKeptTests20261225(unittest.TestCase):
    """カードを出し直しても、初めて出した日は残る。"""

    def _stamp(self, pl):
        import jarvis_mail_action_slack_post as mp
        return mp._stamp_posted_payload(pl, score=1, summary="s", slack_channel=None, slack_ts=None,
                                        digest_channel=None, digest_ts=None)

    def test_first_post(self):
        out = self._stamp({})
        self.assertEqual(out["slack_ma_first_posted_at"], out["slack_ma_posted_at"])

    def test_repost_keeps_old_date(self):
        out = self._stamp({"slack_ma_posted_at": "2026-12-19T08:34:05+0900"})
        self.assertEqual(out["slack_ma_first_posted_at"], "2026-12-19T08:34:05+0900")
        out2 = self._stamp(out)
        self.assertEqual(out2["slack_ma_first_posted_at"], "2026-12-19T08:34:05+0900")


if __name__ == "__main__":
    unittest.main()
