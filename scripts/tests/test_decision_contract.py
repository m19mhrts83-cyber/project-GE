#!/usr/bin/env python3
"""判断ログ契約 v1 のテスト（ネットワーク不要）。

- TS の正本（apps/loopware）と Jarvis ダッシュボードの写しが一致しているか
- Python 経路（jarvis_owner_decision_log.contract_row）が同じ形を作るか
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_owner_decision_log as odl  # noqa: E402

CANON = REPO / "apps/loopware/lib/decisionContract.ts"
COPIES = [
    REPO / "apps/jarvis-dashboard/lib/decisionContract.ts",
    REPO / "apps/trade-desk/lib/decisionContract.ts",
]


class ContractSyncTests(unittest.TestCase):
    def test_copies_match_canon(self):
        canon = CANON.read_text(encoding="utf-8")
        for p in COPIES:
            self.assertEqual(
                p.read_text(encoding="utf-8"), canon,
                f"{p.relative_to(REPO)} が正本と違います。cp {CANON.relative_to(REPO)} {p.relative_to(REPO)}",
            )

    def test_python_outcomes_match_ts(self):
        ts = CANON.read_text(encoding="utf-8")
        start = ts.index("const OUTCOME_OF")
        block = ts[start: ts.index("};", start)]
        pairs = {}
        for line in block.splitlines():
            line = line.strip().rstrip(",")
            if ":" in line and line.endswith('"') and not line.startswith("const"):
                k, v = line.split(":", 1)
                pairs[k.strip()] = v.strip().strip('"')
        self.assertTrue(pairs)
        for action, outcome in pairs.items():
            self.assertEqual(odl.outcome_of(action), outcome, action)


class ContractRowTests(unittest.TestCase):
    def test_row_shape(self):
        row = odl.contract_row(
            surface="todoist_313", action="close", source="digest_apply",
            target_type="todoist_task", target_id="123", employee="313", now=60 * 1000,
        )
        self.assertEqual(row["source"], "script")
        pl = row["payload"]
        self.assertEqual(pl["v"], 1)
        self.assertEqual(pl["outcome"], "take")
        self.assertEqual(pl["source_detail"], "digest_apply")
        self.assertEqual(pl["idem_key"], "script:todoist_313:123:close:1000")

    def test_given_key_and_slack(self):
        row = odl.contract_row(
            surface="todoist_313", action="hesitated", source="slack_text_reply",
            target_type="todoist_task", target_id="9", idem_key="k-1",
        )
        self.assertEqual(row["source"], "slack")
        self.assertEqual(row["payload"]["idem_key"], "k-1")
        self.assertEqual(row["payload"]["outcome"], "hesitate")



class UndoneTests(unittest.TestCase):
    """取り消し（KPI ボード・アイテム592）: TS の withoutUndone と同じ決まり。"""

    OP = "11111111-1111-4111-8111-111111111111"
    OP2 = "22222222-2222-4222-8222-222222222222"

    def test_undone_action_is_in_contract_and_python(self):
        ts = CANON.read_text(encoding="utf-8")
        self.assertIn('"undone",', ts)
        self.assertIn("export function withoutUndone", ts)
        self.assertEqual(odl.outcome_of("undone"), "note")

    def test_pressed_then_undone_counts_zero(self):
        rows = [
            {"surface": "kpi_board", "action": "done", "payload": {"op_id": self.OP}},
            {"surface": "kpi_board", "action": "undone", "payload": {"undo_of": self.OP}},
        ]
        self.assertEqual(odl.without_undone(rows), [])

    def test_other_rows_stay(self):
        rows = [
            {"surface": "kpi_board", "action": "done", "payload": {"op_id": self.OP}},
            {"surface": "kpi_board", "action": "undone", "payload": {"undo_of": self.OP}},
            {"surface": "kpi_board", "action": "snoozed", "payload": {"op_id": self.OP2}},
            {"surface": "orca_item", "action": "adopt", "payload": {}},
            {"surface": "slack", "action": "done", "payload": None},
            {"surface": "kpi_board", "action": "undone", "payload": {"undo_of": "x"}},  # 元の行が窓の外でも数えない
        ]
        self.assertEqual([r["action"] for r in odl.without_undone(rows)], ["snoozed", "adopt", "done"])

    def test_columns_form(self):
        rows = [{"action": "done", "op": self.OP}, {"action": "undone", "undo_of": self.OP}]
        self.assertEqual(odl.without_undone(rows), [])

    def test_counters_use_it(self):
        for name in ("jarvis_loopware_status.py", "jarvis_owner_decisions_weekly.py", "jarvis_decision_hints.py"):
            self.assertIn("without_undone(", (REPO / "scripts" / name).read_text(encoding="utf-8"), name)

if __name__ == "__main__":
    unittest.main()
