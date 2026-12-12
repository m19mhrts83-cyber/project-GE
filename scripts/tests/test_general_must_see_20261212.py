"""skim に落ちていた「支払い未確認・期限つき周知・情報漏えい」の通知を mail に上げる（2026-12-12）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_night_triage_general as g  # noqa: E402

FROM = "info@news.example.com"


class MustSee(unittest.TestCase):
    def test_raised_to_mail(self):
        for subj in (
            "お支払いが確認できませんでした",
            "【重要】お支払いが確認できません",
            "【周知】12/17(木）23:59までに、活動報告をお願いします",
            "12月17日までに提出をお願いします",
            "当行委託先が提供するサービスへの不正アクセスによるお客さま情報の漏えいについて",
            "個人情報の流出に関するお知らせ",
        ):
            self.assertEqual(g.classify_general_kind(subj, "", FROM), "mail", subj)

    def test_noreply_sender_still_raised(self):
        self.assertEqual(g.classify_general_kind("お支払いが確認できませんでした", "", "noreply@card.example.com"), "mail")

    def test_promo_and_ordinary_stay_skim(self):
        for subj in (
            "【12/24まで✨】最大1万円分ギフト券！冬期講習応援キャンペーン",
            "12/31までに申し込むとポイント2倍",
            "カードを2枚持つメリットをご存じですか？",
            "「まあ仕方ない」を手放す物件選び",
            "【電子交付通知】汎用累投売買報告書",
        ):
            self.assertEqual(g.classify_general_kind(subj, "", FROM), "skim", subj)


class Caution(unittest.TestCase):
    def test_reason_and_payload_marks(self):
        self.assertEqual(g.must_see_reason("お支払いが確認できませんでした"), "payment")
        self.assertEqual(g.must_see_reason("個人情報の流出に関するお知らせ"), "leak")
        self.assertEqual(g.must_see_reason("12月17日までに提出をお願いします"), "deadline")
        self.assertIsNone(g.must_see_reason("ご利用明細のお知らせ"))
        import jarvis_gha_gmail_triage as t

        pl = t._with_must_see({}, "mail", "お支払いが確認できませんでした")
        self.assertTrue(pl["needs_review"])
        self.assertEqual(pl["must_see"], "payment")
        self.assertIn("フィッシング", pl["caution"])
        pl = t._with_must_see({}, "mail", "12月17日までに提出をお願いします")
        self.assertEqual(pl, {"must_see": "deadline"})
        self.assertEqual(t._with_must_see({}, "skim", "お支払いが確認できませんでした"), {})


if __name__ == "__main__":
    unittest.main()
