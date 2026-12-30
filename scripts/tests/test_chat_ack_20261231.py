"""116 の赤の判定ずれ: お礼・了承だけ／ファイルだけのチャット、AIナビの承認依頼の自動通知。例は全て架空。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_chat_ack as ack  # noqa: E402
import jarvis_mail_human as mh  # noqa: E402
import jarvis_mail_ops_signal as ms  # noqa: E402
import jarvis_night_triage as nt  # noqa: E402
import jarvis_night_triage_general as gen  # noqa: E402

FAKE_SETTINGS = {"OWNER_NAME": "山田", "PERSONAL_NAME": "山田 太郎"}
NAVI = "【神大家AIナビ】新規登録の承認をお願いします"


def line(text: str, who: str = "鈴木一郎", at: str = "2026/12/01 10:00") -> str:
    return f"<details>\n<summary>本文</summary>\n\n{at}  {who}  {text}\n\n</details>\n\n---"


FILE_CHRLINE = "<details>\n<summary>本文</summary>\n\n[ファイル]\n\n</details>\n\n**添付ファイル**: 2026-12-01/見本.zip（添付フォルダに保存）\n\n---"
FILE_CHATWORK = "<details>\n<summary>本文を開く</summary>\n\n見本_12_1.png\n\n</details>\n\n**添付ファイル**: 2026-12-01/見本_12_1.png（添付フォルダに保存）\n\n---"


class AckTests(unittest.TestCase):
    def test_ack_only(self):
        for text in (
            "承知しました！ありがとうございます！",
            "大丈夫ですよ！",
            "あちらは別の倉庫で使っているので、大丈夫ですよ！",
            "かしこまりました、\nご丁寧にありがとうございます♪",
            "承知いたしました。\nよろしくお願いいたします。",
            "佐藤 花子さん\n承知しました！\nやってみます🤚",
            "@鈴木 了解です🙇‍♀️",
            "はい！問題ありません。",
            "ＯＫです！",
        ):
            self.assertTrue(ack.is_ack_only(line(text)), text)
            self.assertTrue(ack.is_ack_only(text), text)

    def test_question_request_schedule_or_news_is_kept(self):
        for text in (
            "承知しました！ありがとうございます！鍵はどちらにありますか？",
            "ありがとうございます。図面を送ってください。",
            "ありがとうございます。ご確認よろしくお願いします。",
            "了解です。来週の打ち合わせはいつがよいでしょうか",
            "承知しました。日程の候補をください",
            "大丈夫ですか",
            "大丈夫でしょうか？",
            "3万円で大丈夫です",
            "ご返信いただけると助かります",
            "ありがとうございます。ただ、鍵が見つかりません。",
            "ありがとうございます。\n退去の連絡が入りました。",
            "承知しました、進めてください",
            "よろしくお願いします",
            "オープンしました！",
            "",
        ):
            self.assertFalse(ack.is_ack_only(line(text)), text)

    def test_file_only(self):
        for body in (FILE_CHRLINE, FILE_CHATWORK, line("[ファイル]"),
                     line("[画像]（受信添付: 2026-12-01/LINE_1.jpg）"),
                     "**添付ファイル**: 2026-12-01/見本.pdf\n\n---"):
            self.assertTrue(ack.is_file_only(body), body)
            self.assertFalse(ack.is_ack_only(body), body)
        self.assertFalse(ack.is_file_only(line("[ファイル] ご確認ください")))
        self.assertFalse(ack.is_file_only(line("見積の見本.pdf を直してください")))
        self.assertFalse(ack.is_file_only(""))


class SettingsCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(nt, "_setting", side_effect=lambda k: FAKE_SETTINGS.get(k, ""))
        p.start()
        self.addCleanup(p.stop)
        nt.reset_settings_cache()
        self.addCleanup(nt.reset_settings_cache)


class CandidateTests(SettingsCase):
    def room(self, *msgs):
        """(時刻, 発言者, 文) を古い順に。ファイルは新しい順なので逆にして渡す。"""
        out = []
        for at, who, text in msgs:
            body = text if text.startswith("<details>") else line(text, who, at)
            out.append({"folder": "P999_見本", "partner_name": "見本", "received_at": at,
                        "channel": "LINE（見本・受信）", "summary": "", "subject": "", "body": body})
        return nt.find_unreplied_chat(out[::-1], 0)

    def test_ack_only_is_not_candidate(self):
        self.assertEqual(self.room(("2026/12/01 09:00", "山田太郎", "この内容で進めます"),
                                   ("2026/12/01 10:00", "鈴木一郎", "承知しました！ありがとうございます！")), [])
        self.assertEqual(self.room(("2026/12/01 10:00", "鈴木一郎", "大丈夫ですよ！")), [])

    def test_own_ack_still_closes_the_room(self):
        self.assertEqual(self.room(("2026/12/01 09:00", "鈴木一郎", "鍵を送ってください"),
                                   ("2026/12/01 10:00", "山田太郎", "承知しました")), [])

    def test_question_before_ack_or_file_is_kept(self):
        for tail in ("ありがとうございます！", FILE_CHRLINE):
            got = self.room(("2026/12/01 09:00", "鈴木一郎", "鍵はどこにありますか？"),
                            ("2026/12/01 10:00", "鈴木一郎", tail))
            self.assertEqual(len(got), 1)
            self.assertIn("鍵はどこ", got[0]["body"])

    def test_chat_before_ack_is_not_revived(self):
        self.assertEqual(self.room(("2026/12/01 09:00", "鈴木一郎", "お店が開きました"),
                                   ("2026/12/01 10:00", "鈴木一郎", "ありがとうございます！")), [])
        # 答え済みの質問・何日も前の質問へは戻らない
        self.assertEqual(self.room(("2026/12/01 08:00", "鈴木一郎", "鍵はどこにありますか？"),
                                   ("2026/12/01 09:00", "山田太郎", "棚にあります"),
                                   ("2026/12/01 10:00", "鈴木一郎", "ありがとうございます！")), [])
        self.assertEqual(self.room(("2026/11/20 08:00", "鈴木一郎", "鍵はどこにありますか？"),
                                   ("2026/12/01 10:00", "鈴木一郎", "ありがとうございます！")), [])

    def test_file_only_stays_as_candidate(self):
        got = self.room(("2026/12/01 08:00", "鈴木一郎", "佐藤さん大丈夫ですか？"),
                        ("2026/12/01 09:00", "鈴木一郎", "お大事にしてください"),
                        ("2026/12/01 10:00", "鈴木一郎", FILE_CHRLINE))
        self.assertEqual(len(got), 1)
        self.assertIn("[ファイル]", got[0]["body"])

    def test_ack_with_question_is_candidate(self):
        got = self.room(("2026/12/01 10:00", "鈴木一郎", "承知しました！次はいつにしますか？"))
        self.assertEqual(len(got), 1)


class SignalTests(SettingsCase):
    TODAY = date(2026, 12, 31)

    def row(self, body, **kw):
        return {"id": "x", "lane": "partner", "kind": "chat", "status": "pending", "partner": "見本",
                "received_at": "2026/11/02 09:00", "subject": "[LINE] 見本", "original_body": body, **kw}

    def test_ack_and_file_are_reference_not_red(self):
        rows = [self.row(line("承知しました！ありがとうございます！")), self.row(line("大丈夫ですよ！")),
                self.row(FILE_CHRLINE), self.row(FILE_CHATWORK, kind="", subject="[Chatwork] 見本")]
        s = ms.classify(rows, self.TODAY)
        self.assertEqual((s["stale"], s["human"], s["other"], s["total"]), ([], [], 4, 4))
        self.assertNotEqual(s["level"], "red")

    def test_old_question_stays_red(self):
        # 30日を超えても一律には外さない
        s = ms.classify([self.row(line("承知しました。鍵はどちらですか？"))], self.TODAY)
        self.assertEqual(s["level"], "red")

    def test_mail_is_not_judged_as_chat(self):
        s = ms.classify([self.row("承知しました。", kind="mail", subject="Re: 見本")], self.TODAY)
        self.assertEqual(s["level"], "red")

    def test_navi_approval_notice_is_reference(self):
        rows = [self.row("新規登録がありました。", kind="mail", subject=NAVI),
                self.row("新規登録がありました。", kind="mail", lane="general", subject=NAVI,
                         from_email="notice.sample@gmail.com")]  # public-ok: 架空の見本
        s = ms.classify(rows, self.TODAY)
        self.assertEqual((s["stale"], s["other"]), ([], 2))

    def test_human_reply_to_notice_stays(self):
        s = ms.classify([self.row("この方は承認しますか？", kind="mail", subject="Re: " + NAVI)], self.TODAY)
        self.assertEqual(s["level"], "red")


class NaviNoticeIntakeTests(unittest.TestCase):
    def test_intake(self):
        self.assertTrue(mh.is_navi_approval_notice(NAVI))
        self.assertTrue(nt.is_noise_mail(NAVI, "新規登録がありました。"))
        self.assertFalse(nt.is_noise_mail("Re: " + NAVI, "この方は承認しますか？"))
        kw = {"partner_emails": set(), "partner_domains": set()}
        self.assertEqual(gen.metadata_exclusion_reason("見本 <notice.sample@gmail.com>", NAVI, **kw), "noise")  # public-ok: 架空の見本


if __name__ == "__main__":
    unittest.main()
