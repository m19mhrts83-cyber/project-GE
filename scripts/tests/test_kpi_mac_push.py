#!/usr/bin/env python3
"""KPI タブの Mac 写し（アイテム366）: プロジェクト進捗の数え方。架空のアイテムだけ。Orca 不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_mac_push as m  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=m.JST)
MS = int(NOW.timestamp() * 1000)
DAY = 86_400_000


def it(no, status, title, closed=None, act=None):
    return {"uid": str(no), "number": no, "status": status, "title": title, "description": "",
            "closedAt": closed, "lastActivityAt": act or MS - 5 * DAY}


class LineHealthTest(unittest.TestCase):
    def test_rate_uses_same_base_as_counts(self):
        import json, tempfile
        d = {"textual_rate_pct": 0.0, "decode_seen": 30, "decode_textual": 8, "decode_rate_base": 3}
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "h.json"
            f.write_text(json.dumps(d))
            self.assertEqual(m.line_health(f)["textual_rate_pct"], 26.7)


class ProjectProgressTest(unittest.TestCase):
    def test_counts(self):
        items = [
            it(900, "in_progress", "入口：架空の台帳"),
            it(901, "done", "アイテム900 の下準備", closed=MS - 3 * DAY),
            it(902, "done", "アイテム900 の古い作業", closed=MS - 30 * DAY),
            it(903, "waiting", "アイテム900 の残り", act=MS - DAY),
            it(904, "canceled", "アイテム900 の取りやめ"),
            it(905, "planned", "関係ない"),
        ]
        p = m.project_progress({"id": "x", "name": "架空", "anchor_item": 900, "match": ["アイテム900"]}, items, NOW)
        self.assertTrue(p["anchor_found"])
        self.assertEqual((p["remaining"], p["done"], p["done_14d"]), (1, 2, 1))
        self.assertEqual(p["item_numbers"], [900, 901, 902, 903])
        self.assertTrue(p["last_moved_at"].startswith("2026-12-07"))

    def test_missing_anchor(self):
        p = m.project_progress({"id": "x", "anchor_item": 1, "match": ["無い言葉"]}, [], NOW)
        self.assertFalse(p["anchor_found"])
        self.assertIsNone(p["last_moved_at"])

    def test_line_health_missing_file(self):
        self.assertIn("error", m.line_health(Path("/nonexistent/x.json")))


if __name__ == "__main__":
    unittest.main()
