#!/usr/bin/env python3
"""自分発信メール（やり取りmdで「相手から返信」誤ラベル）の本文判定テスト（ネットワーク不要）。

名前・会社・物件は架空。言い回しの決まりは見本の設定（config/re_inquiry_channel.example.yaml）を使う。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_re_inquiry_channel as channel  # noqa: E402

_CONFIG = mock.patch.object(channel, "_config_cache", channel.load_config(REPO / channel.CONFIG_EXAMPLE))
setUpModule = _CONFIG.start
tearDownModule = _CONFIG.stop

SELF_BODIES = [
    # GHA パートナー行（from_email 無し）で pending に残っていた型
    "例示設備\n担当 様\n\nお世話になっております。見本です。\n\n共用部の立ち会い完了のご連絡と…",
    "例示設備みほん支店\n担当 様\n\nお世話になっております。見本です。\n\n101号室のゴミ出し…",
    "担当さま\n\nお世話になっております。\n株式会社見本商事の見本です。\n\n先日LINEにて…",
    # 既存パターン
    "株式会社例示管理 管理部\n担当様\n\nお世話になっております。\n例示荘 オーナーの見本です。\n\n訂正のご連絡です。",
]

PARTNER_BODIES = [
    "株式会社見本商事\n見本 太郎　様\n\n\nいつも大変お世話になっております。\n例示保険 担当です。\n\n"
    "> お世話になっております。\n> 株式会社見本商事の見本です。",
    "株式会社見本商事 見本 太郎 様 お世話になっております。先方より連絡があり…",
    "見本　様\n\nお世話になります。\n架空管理の担当です。",
    "見本様\n\n大変お世話になっております。担当です。\n\n> お世話になっております。\n> 株式会社見本商事の見本です。",
    "株式会社見本商事\n代表取締役　見本 太郎 様\n\nお世話になります。\nご連絡ありがとうございます。",
    "振込受付のお知らせ 見本 太郎 さま サービスの登録内容にもとづき…",
]


class SelfOutboundBodyTests(unittest.TestCase):
    def test_self_bodies_detected(self):
        for b in SELF_BODIES:
            with self.subTest(b=b[:30]):
                self.assertTrue(channel.looks_like_self_outbound_body(b))

    def test_partner_bodies_not_detected(self):
        for b in PARTNER_BODIES:
            with self.subTest(b=b[:30]):
                self.assertFalse(channel.looks_like_self_outbound_body(b))


if __name__ == "__main__":
    unittest.main()
