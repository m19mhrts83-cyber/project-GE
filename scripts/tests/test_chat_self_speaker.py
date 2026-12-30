#!/usr/bin/env python3
"""LINE グループの最後の発言者が自分なら未返信候補にしない（ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_night_triage as nt  # noqa: E402
from jarvis_night_triage import chat_last_speaker_is_self, find_unreplied_chat  # noqa: E402

# 本人の名前は設定から読む。テストは架空の値で固定する。
FAKE_SETTINGS = {"OWNER_NAME": "山田", "PERSONAL_NAME": "山田 太郎", "COMPANY_NAME": "株式会社サンプル商事"}

SELF_BODY = """<details>
<summary>本文</summary>

2026/10/28 20:12  山田太郎  お疲れさまです！ 担当は佐藤花子さんです。よろしくお願いします。

</details>"""

PARTNER_LAST = """2026/10/28 19:00  山田太郎  確認お願いします
2026/10/28 20:30  鈴木一郎  確認しました、明日回答します"""

PLAIN = """内容確認しました！
101の方ですが、11月27日の退去予定になりました。"""


def _entry(body: str, at: str) -> dict:
    return {
        "folder": "P999_サンプル管理",
        "partner_name": "サンプル管理",
        "received_at": at,
        "channel": "LINE（グループ受信）",
        "summary": body.splitlines()[-1][:60],
        "subject": "",
        "body": body,
    }


class ChatSelfSpeakerTest(unittest.TestCase):
    def setUp(self) -> None:
        p = mock.patch.object(nt, "_setting", side_effect=lambda k: FAKE_SETTINGS.get(k, ""))
        p.start()
        self.addCleanup(p.stop)
        nt.reset_settings_cache()
        self.addCleanup(nt.reset_settings_cache)

    def test_self_last(self) -> None:
        self.assertTrue(chat_last_speaker_is_self(SELF_BODY))

    def test_partner_last(self) -> None:
        self.assertFalse(chat_last_speaker_is_self(PARTNER_LAST))

    def test_no_speaker_lines(self) -> None:
        self.assertFalse(chat_last_speaker_is_self(PLAIN))

    def test_self_message_not_candidate(self) -> None:
        cands = find_unreplied_chat([_entry(SELF_BODY, "2026/10/28 20:12")], 0)
        self.assertEqual(cands, [])

    def test_partner_message_candidate(self) -> None:
        cands = find_unreplied_chat([_entry(PLAIN, "2026/10/28 21:00")], 0)
        self.assertEqual(len(cands), 1)

    # ---- 見出しが日付だけの LINE（ファイルは新しい順）----

    def _day(self, *lines: str) -> list[dict]:
        return [{**_entry(f"2026/10/28 {x}", "2026/10/28"), "channel": "LINE（公式エクスポート）"} for x in lines]

    def test_same_day_reply_not_candidate(self) -> None:
        es = self._day("23:55  山田太郎  対応ありがとうございます", "16:44  鈴木一郎  こちらお願いします")
        self.assertEqual(find_unreplied_chat(es, 0), [])

    def test_same_day_partner_last_is_candidate(self) -> None:
        es = self._day("11:11  鈴木一郎  日程はいつにしますか", "10:48  山田太郎  了解しました")
        self.assertIn("11:11", find_unreplied_chat(es, 0)[0]["body"])

    def _rows(self, es: list[dict], **o) -> list[dict]:
        return [{"id": str(i), "folder": e["folder"], "received_at": e["received_at"], "original_body": e["body"],
                 "payload": {}, **o} for i, e in enumerate(es)]

    def test_replied_pending_closed(self) -> None:
        es = self._day("23:55  山田太郎  対応ありがとうございます", "16:44  鈴木一郎  こちらお願いします")
        got = nt.find_replied_chat_pending(self._rows(es), es)
        self.assertEqual([(r["id"], t.strftime("%H:%M")) for r, t in got], [("0", "23:55"), ("1", "23:55")])

    def test_unreplied_unknown_or_hesitated_kept(self) -> None:
        es = self._day("23:55  鈴木一郎  追加です", "16:44  鈴木一郎  こちらお願いします")
        self.assertEqual(nt.find_replied_chat_pending(self._rows(es), es), [])
        es = self._day("23:55  山田太郎  対応します", "16:44  鈴木一郎  こちらお願いします")
        self.assertEqual(nt.find_replied_chat_pending(self._rows(es, original_body="記録に無い発言"), es), [])
        self.assertEqual(nt.find_replied_chat_pending(self._rows(es, payload={"loopware_hesitated_at": "x"}), es), [])

    def test_ai_navi_done_notice_is_noise(self) -> None:
        self.assertTrue(nt.is_noise_mail("【神大家AIナビ】ご登録完了のお知らせ", "登録が完了しました"))
        # 承認依頼も返信は要らない。承認の見張りは 002 が持つ（2026-12-31。test_chat_ack_20261231・runner のテスト）
        self.assertTrue(nt.is_noise_mail("【神大家AIナビ】新規登録の承認をお願いします", "承認してください"))


if __name__ == "__main__":
    unittest.main()
