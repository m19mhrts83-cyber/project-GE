#!/usr/bin/env python3
"""116 の流し読み（kind=skim）を見送り率から外す（IMP-008 前提違い・松野さん判断 A）。架空データのみ。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_owner_decisions_weekly as wk  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=JST)
SINCE = NOW - timedelta(days=7)


def _row(i: int, *, lane: str = "general", kind: str = "mail", action: str = "skipped") -> dict:
    return {
        "id": i,
        "lane": lane,
        "kind": kind,
        "action": action,
        "decided_at": (NOW - timedelta(days=1)).isoformat(),
        "surface": "triage",
        "source": "dashboard",
        "payload": {},
    }


def _line(md: str, head: str) -> str:
    return next(ln for ln in md.splitlines() if ln.startswith(f"| {head}"))


class SkimExcluded116(unittest.TestCase):
    def test_split_only_116_skim(self):
        rows = [
            _row(1, kind="skim"),
            _row(2, kind="mail"),
            _row(3, kind="skim", lane="partner"),  # 116 以外は外さない
            _row(4, kind=None),
        ]
        kept, skim = wk.split_skim(rows)
        self.assertEqual([r["id"] for r in skim], [1])
        self.assertEqual([r["id"] for r in kept], [2, 3, 4])

    def test_skip_rate_counts_mail_only(self):
        # 流し読み 9 件の期限切れ＋要対応 1 見送り・1 送信 → 見送り率は 1/2
        rows = [_row(i, kind="skim") for i in range(9)]
        rows += [_row(100, kind="mail"), _row(101, kind="mail", action="sent")]
        md = wk.summarize(rows, since=SINCE, until=NOW, prev_rows=[])
        label = wk.EMPLOYEE_LABEL.get("116", "116")
        line = _line(md, label)
        self.assertIn("| 2 |", line)
        self.assertIn("50%", line)
        self.assertNotIn("91%", md)
        self.assertIn("116 の流し読み 9 件（うち見送り・期限切れ 9 件。前週 0 件）", md)

    def test_prev_week_also_excluded(self):
        prev = [_row(i, kind="skim") for i in range(5)] + [_row(50, kind="mail", action="sent")]
        rows = [_row(100, kind="mail")]
        md = wk.summarize(rows, since=SINCE, until=NOW, prev_rows=prev)
        self.assertIn("前週 5 件", md)
        comp = [ln for ln in md.splitlines() if ln.startswith(f"| {wk.EMPLOYEE_LABEL.get('116', '116')}")][-1]
        self.assertIn("| 1 | 100%／0%／0% |", comp)  # 前週の母数は送信 1 件だけ
        self.assertTrue(comp.rstrip().endswith("100%／0%／0% |"))

    def test_no_skim_no_note(self):
        md = wk.summarize([_row(1)], since=SINCE, until=NOW, prev_rows=[])
        self.assertNotIn("流し読み", md)

    def test_ledger_uses_mail_only(self):
        ledger = [{"ID": "IMP-001", "状態": "効果測定中", "社員": "116", "指標": "見送り率", "改善前": "75%"}]
        rows = [_row(i, kind="skim") for i in range(8)] + [_row(9), _row(10, action="sent")]
        md = wk.summarize(rows, since=SINCE, until=NOW, prev_rows=[], ledger=ledger)
        imp = next(ln for ln in md.splitlines() if ln.startswith("| IMP-001"))
        self.assertTrue(imp.rstrip().endswith("| 50% | 2 |"), imp)


if __name__ == "__main__":
    unittest.main()
