#!/usr/bin/env python3
"""大佐語録（jarvis_taisa_goroku.py）: もじり・格言の抜き出し、重ねない、場面の一言。架空の文だけ。ネットワーク不要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_taisa_goroku as tg  # noqa: E402


class ExtractTest(unittest.TestCase):
    def test_kakugen_last_line_forms(self):
        for text, body, src in [
            ("本文です。\n\n> 「簡潔は知恵の魂」（シェイクスピア『ハムレット』）", "簡潔は知恵の魂", "シェイクスピア『ハムレット』"),
            ("本文\n「急がば回れ」— 日本のことわざ", "急がば回れ", "日本のことわざ"),
            ("本文\n『彼を知り己を知れば百戦殆うからず』（孫子）", "彼を知り己を知れば百戦殆うからず", "孫子"),
            ("本文\n「継続は力なり」――ことわざ", "継続は力なり", "ことわざ"),
        ]:
            got = tg.extract(text)
            self.assertEqual(got, [{"kind": "kakugen", "body": body, "source": src}], text)

    def test_quoted_word_in_body_is_not_kakugen(self):
        text = "1. 「要約」の印を付けました（本人の言葉ではありません）\n2. 次へ進みます\n3. 終わり"
        self.assertEqual(tg.extract(text), [])
        # 出典の付いた「…」でも、最後の2行より前なら格言にしない
        self.assertEqual(tg.extract("「通話なし」（判定）\nあ\nい\nう"), [])

    def test_mojiri(self):
        got = tg.extract("直しました。\n認めたくないものだな、黙って止まる定時というものは ☄️")
        self.assertEqual(got[0]["kind"], "mojiri")
        self.assertEqual(got[0]["body"], "認めたくないものだな、黙って止まる定時というものは")
        self.assertIn("若さゆえ", got[0]["source"])

    def test_mojiri_drops_report_prefix_and_mentions(self):
        got = tg.extract("届きましたね、成功です 🛰️ 見せてもらったぞ、架空の時計の性能とやらを。")
        self.assertEqual(got[0]["body"], "見せてもらったぞ、架空の時計の性能とやらを。")
        got = tg.extract("認めたくないものだな、自分の遅れというものは <@U000|someone>")
        self.assertEqual(got[0]["body"], "認めたくないものだな、自分の遅れというものは")

    def test_quoted_mojiri_without_source(self):
        got = tg.extract("「見せてもらおうか、架空の台帳の性能とやらを」 ☄️")
        self.assertEqual(got, [{"kind": "mojiri", "body": "見せてもらおうか、架空の台帳の性能とやらを",
                                "source": tg.MOJIRI[0][1]}])

    def test_skip_memory_and_third_person(self):
        text = ("- 2026-11-26 名前の意味（松野さん）: シャア大佐＝「3倍速い」\n"
                "- マージはしない（シャア大佐が確かめてからマージする）。")
        self.assertEqual(tg.extract(text), [])

    def test_key_ignores_marks(self):
        self.assertEqual(tg.quote_key("3倍の速さで、次へ ☄️"), tg.quote_key("3倍の速さで次へ。"))

    def test_scene_is_fixed_vocab(self):
        self.assertEqual(tg.scene_of("PR を出しました。チェックが通ればマージ"), "PR とマージ")
        self.assertEqual(tg.scene_of("こんにちは"), tg.DEFAULT_SCENE)
        labels = {s for s, _ in tg.SCENES} | {tg.DEFAULT_SCENE}
        self.assertTrue(all(len(s) <= 20 for s in labels))


class CollectTest(unittest.TestCase):
    def test_collect_dedup_earliest_and_skip_sidechain(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "-Users-x--orca-bots-001"
            other = root / "-Users-x--orca-bots-001dx"
            d.mkdir()
            other.mkdir()

            def a(ts, text, side=False):
                return json.dumps({"type": "assistant", "timestamp": ts, "isSidechain": side, "uuid": ts,
                                   "message": {"content": [{"type": "text", "text": text}]}})

            u = json.dumps({"type": "user", "message": {"content": "ダッシュボードの画面を直して"}})
            (d / "s1.jsonl").write_text("\n".join([
                u,
                a("2026-12-02T01:00:00Z", "直した\n「急がば回れ」— ことわざ"),
                a("2026-12-01T01:00:00Z", "先に言った\n「急がば回れ」（ことわざ）"),
                a("2026-12-03T01:00:00Z", "3倍の速さで仕上げよう", side=True),
                a("2026-11-20T01:00:00Z", "範囲外\n「備えあれば憂いなし」— 書経"),
            ]), encoding="utf-8")
            (other / "s2.jsonl").write_text(a("2026-12-02T01:00:00Z", "3倍の速さで別ボット"), encoding="utf-8")
            dirs = tg.bot_dirs(root)
            self.assertEqual([p.name for p in dirs], ["-Users-x--orca-bots-001"])
            rows = tg.collect(date(2026, 12, 1), date(2026, 12, 9), dirs)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["said_on"], "2026-12-01")
            self.assertEqual(rows[0]["scene"], "ダッシュボードの画面")
            self.assertTrue(rows[0]["ref"].startswith("s1#"))


if __name__ == "__main__":
    unittest.main()
