"""資産週次: 紙の売買は資産合計に入れない（2026-12-13）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_portfolio_weekly as pw  # noqa: E402


class FakeTable:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def select(self, *_a):
        return self

    def eq(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def upsert(self, row, **_k):
        self.db.upserts.append((self.name, row))
        return self

    def insert(self, row, **_k):
        self.db.inserts.append((self.name, row))
        return self

    def execute(self):
        data = [{"current_equity": 98000.0, "tranche": 1, "kill_switch": False}] if self.name == "trade_risk_state" else []
        return SimpleNamespace(data=data)


class FakeSb:
    def __init__(self):
        self.upserts, self.inserts = [], []

    def table(self, name):
        return FakeTable(self, name)


class PaperNotMoney(unittest.TestCase):
    def test_no_snapshot_row_without_real_balance(self) -> None:
        sb, sources = FakeSb(), {}
        pw.collect_tachibana_and_paper(sb, sources)
        self.assertEqual(sources["tachibana_trade"]["status"], "skipped")
        self.assertEqual(sources["paper_trade"]["status"], "reference")
        self.assertFalse([u for u in sb.upserts if u[0] == "portfolio_snapshots"])

    def test_paper_not_in_review_total(self) -> None:
        sb = FakeSb()
        sources = {"x": {"status": "ok", "value_jpy": 1000}}
        pw.collect_tachibana_and_paper(sb, sources)
        pw.write_review(sb, sources)
        payload = sb.inserts[-1][1]["payload"]
        self.assertEqual(payload["total_ok_jpy"], 1000)


if __name__ == "__main__":
    unittest.main()
