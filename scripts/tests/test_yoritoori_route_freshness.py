"""やり取り4経路の週1点検（scripts/jarvis_yoritoori_route_freshness.py）の判定。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_yoritoori_route_freshness as m  # noqa: E402

NOW = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)  # 12/11(金) 12:00 JST
CFG = {
    "routes": [
        {"id": "gmail", "label": "Gmail", "sources": [
            {"id": "g1", "label": "G1", "table": "t", "column": "c", "max_age_days": 4, "action": "a1"},
            {"id": "g2", "label": "G2", "table": "t", "column": "c", "max_age_days": 4},
        ]},
        {"id": "line", "label": "LINE", "sources": [
            {"id": "l1", "label": "L1", "table": "t", "column": "c", "max_age_days": 14},
        ]},
    ]
}


def fetcher(results):
    def f(src):
        v = results[src["id"]]
        if isinstance(v, Exception):
            raise v
        return v
    return f


class Evaluate(unittest.TestCase):
    def test_all_ok_one_line(self):
        rows = m.evaluate(CFG, NOW, fetcher({
            "g1": (NOW - timedelta(days=1), ""), "g2": (NOW - timedelta(days=2), ""), "l1": (NOW - timedelta(days=5), ""),
        }))
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "ok"])
        msg = m.build_message(rows, NOW)
        self.assertEqual(len(msg.splitlines()), 1)
        self.assertIn("✅済 正常", msg)
        self.assertIn("Gmail 12/10", msg)  # 経路の最新は source の最大
        self.assertIn("12/14(月)9:00", msg)

    def test_stale_vs_unread_vs_empty_are_distinct(self):
        rows = m.evaluate(CFG, NOW, fetcher({
            "g1": (NOW - timedelta(days=30), ""),
            "g2": m.Unreadable("HTTP 400"),
            "l1": (None, "0件"),
        }))
        self.assertEqual([r["status"] for r in rows], ["stale", "unread", "empty"])
        msg = m.build_message(rows, NOW)
        self.assertIn("🔴止まった 3/3か所", msg)
        self.assertIn("🔴 G1: 最新 11/11（30日空き・上限4日）", msg)
        self.assertIn("　まず: a1", msg)
        self.assertIn("🟡 G2: 読めない（HTTP 400）", msg)
        self.assertIn("🔴 L1: 記録0件", msg)

    def test_unread_only_is_yellow(self):
        rows = m.evaluate(CFG, NOW, fetcher({
            "g1": (NOW, ""), "g2": RuntimeError("secret-in-message"), "l1": (NOW, ""),
        }))
        msg = m.build_message(rows, NOW)
        self.assertTrue(msg.startswith(m.TITLE + "🟡途中"))
        self.assertNotIn("secret-in-message", msg)  # 例外本文は出さない

    def test_missing_keys_is_unread_not_empty(self):
        f = m.make_supabase_fetcher({}, env={})
        rows = m.evaluate(CFG, NOW, f)
        self.assertTrue(all(r["status"] == "unread" for r in rows))

    def test_next_run_monday_0900(self):
        mon = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)  # 月 09:00 JST ちょうど → 次週
        self.assertEqual(m.next_run(mon).strftime("%m/%d %H:%M"), "12/21 09:00")
        self.assertEqual(m.next_run(NOW).strftime("%m/%d %H:%M"), "12/14 09:00")


class Config(unittest.TestCase):
    def test_repo_config_has_four_routes_and_quoted_in_filters(self):
        cfg = yaml.safe_load(m.CONFIG.read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in cfg["routes"]], ["gmail", "line", "chatwork", "imessage"])
        for r in cfg["routes"]:
            for s in r["sources"]:
                self.assertGreater(float(s["max_age_days"]), 0)
                for v in (s.get("filters") or {}).values():
                    self.assertIsInstance(v, str)  # in.(a,b) が YAML で割れていない
                    if v.startswith("in."):
                        self.assertTrue(v.endswith(")"), v)


if __name__ == "__main__":
    unittest.main()
