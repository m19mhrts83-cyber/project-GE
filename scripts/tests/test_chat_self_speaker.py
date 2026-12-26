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


if __name__ == "__main__":
    unittest.main()
