"""仮の売買の資金 10万円→100万円 と見送り理由ログの単体テスト（本番 DB に触れない）。"""
from __future__ import annotations

import copy
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import jarvis_trade_signal as sig
from jarvis_trade_strategy import DEFAULT_PARAMS


class _Res:
    def __init__(self, data):
        self.data = data


class _FakeQuery:
    def __init__(self, store: dict[str, list[dict]], table: str):
        self.store = store
        self.table = table
        self._op = "select"
        self._filters: list[tuple[str, str, object]] = []
        self._payload = None
        self._limit: int | None = None

    def select(self, _cols: str):
        self._op = "select"
        return self

    def insert(self, row: dict):
        self._op = "insert"
        self._payload = copy.deepcopy(row)
        return self

    def update(self, patch: dict):
        self._op = "update"
        self._payload = copy.deepcopy(patch)
        return self

    def upsert(self, row: dict, on_conflict: str | None = None):
        self._op = "upsert"
        self._payload = copy.deepcopy(row)
        self._on_conflict = on_conflict
        return self

    def eq(self, col: str, val: object):
        self._filters.append(("eq", col, val))
        return self

    def gte(self, col: str, val: object):
        self._filters.append(("gte", col, val))
        return self

    def lte(self, col: str, val: object):
        self._filters.append(("lte", col, val))
        return self

    def order(self, _col: str, desc: bool = False):
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def _match(self, row: dict) -> bool:
        for op, col, val in self._filters:
            rv = row.get(col)
            if op == "eq" and rv != val:
                return False
            if op == "gte" and (rv is None or str(rv) < str(val)):
                return False
            if op == "lte" and (rv is None or str(rv) > str(val)):
                return False
        return True

    def execute(self):
        rows = self.store.setdefault(self.table, [])
        if self._op == "select":
            out = [copy.deepcopy(r) for r in rows if self._match(r)]
            if self._limit is not None:
                out = out[: self._limit]
            return _Res(out)
        if self._op == "insert":
            row = copy.deepcopy(self._payload)
            row.setdefault("id", f"{self.table}-{len(rows) + 1}")
            rows.append(row)
            return _Res([copy.deepcopy(row)])
        if self._op == "update":
            updated = []
            for r in rows:
                if self._match(r):
                    r.update(copy.deepcopy(self._payload))
                    updated.append(copy.deepcopy(r))
            return _Res(updated)
        if self._op == "upsert":
            row = copy.deepcopy(self._payload)
            rows.append(row)
            return _Res([copy.deepcopy(row)])
        raise AssertionError(self._op)


class _FakeSB:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables

    def table(self, name: str):
        return _FakeQuery(self.tables, name)


def _bars(close: float) -> list[dict]:
    return [
        {"trade_date": "2026-12-28", "open": close, "high": close, "low": close, "close": close},
        {"trade_date": "2026-12-29", "open": close, "high": close, "low": close, "close": close},
    ]


class TradeSignalCapitalTest(unittest.TestCase):
    def _base_sb(self, paper_capital: float, *, live_capital: float = 100_000) -> _FakeSB:
        return _FakeSB(
            {
                "trade_risk_state": [
                    {
                        "id": "paper",
                        "tranche": 1,
                        "capital_jpy": paper_capital,
                        "peak_equity": paper_capital,
                        "current_equity": paper_capital,
                        "drawdown_pct": 0.0,
                        "kill_switch": False,
                    },
                    {
                        "id": "live",
                        "tranche": 1,
                        "capital_jpy": live_capital,
                        "peak_equity": live_capital,
                        "current_equity": live_capital,
                        "drawdown_pct": 0.0,
                        "kill_switch": False,
                    },
                ],
                "trade_instruments": [
                    {"symbol": "4063.T", "name": "信越化学工業", "theme": "ai", "asset_class": "equity", "enabled": True},
                ],
                "trade_signals": [],
                "trade_orders": [],
                "trade_positions": [],
                "trade_daily_pnl": [],
            }
        )

    def test_shin_etsu_skipped_at_100k_with_reason(self):
        sb = self._base_sb(100_000)
        skipped: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", return_value=_bars(5590.0)),
            mock.patch.object(sig, "score_probe", return_value=(60.0, "仮の買い条件")),
            mock.patch.object(sig, "research_bonus_for_symbol", return_value=(0.0, "")),
        ):
            spent, notes = sig.maybe_entries(
                sb, DEFAULT_PARAMS, "risk_on", "買い相場", 100_000, 0, set(), date(2027, 1, 4), False, skipped=skipped
            )
        self.assertEqual(spent, 0.0)
        self.assertEqual(notes, [])
        self.assertEqual(len(skipped), 1)
        self.assertIn("4063.T", skipped[0])
        self.assertIn("信越化学工業", skipped[0])
        self.assertIn("5,590.0円", skipped[0])
        self.assertIn("5,000円", skipped[0])
        self.assertIn("1株も買えない", skipped[0])
        self.assertEqual(sb.tables["trade_positions"], [])
        self.assertEqual(sb.tables["trade_risk_state"][1]["capital_jpy"], 100_000)

    def test_shin_etsu_bought_at_1m_and_live_unchanged(self):
        sb = self._base_sb(1_000_000)
        skipped: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", return_value=_bars(5590.0)),
            mock.patch.object(sig, "score_probe", return_value=(60.0, "仮の買い条件")),
            mock.patch.object(sig, "research_bonus_for_symbol", return_value=(0.0, "")),
        ):
            spent, notes = sig.maybe_entries(
                sb, DEFAULT_PARAMS, "risk_on", "買い相場", 1_000_000, 0, set(), date(2027, 1, 4), False, skipped=skipped
            )
        # 1,000,000 * 0.20 * 0.25 = 50,000円 -> floor(50,000 / 5,590) = 8株
        self.assertEqual(skipped, [])
        self.assertEqual(spent, 8 * 5590.0)
        self.assertEqual(len(notes), 1)
        self.assertIn("qty=8", notes[0])
        self.assertEqual(len(sb.tables["trade_positions"]), 1)
        self.assertEqual(sb.tables["trade_positions"][0]["mode"], "paper")
        self.assertEqual(sb.tables["trade_positions"][0]["qty"], 8)
        # live 行は一切変わらない
        self.assertEqual(sb.tables["trade_risk_state"][1]["id"], "live")
        self.assertEqual(sb.tables["trade_risk_state"][1]["capital_jpy"], 100_000)

    def test_entry_skip_reasons_cash_and_slots(self):
        sb = self._base_sb(1_000_000)
        sb.tables["trade_instruments"].append(
            {"symbol": "6098.T", "name": "リクルートHD", "theme": "japan_core", "asset_class": "equity", "enabled": True}
        )
        # 現金不足（枠50,000円の50%=25,000円未満）
        skipped_cash: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", side_effect=lambda _s, sym, limit=120: _bars(5590.0 if sym == "4063.T" else 16650.0)),
            mock.patch.object(sig, "score_probe", return_value=(60.0, "仮の買い条件")),
            mock.patch.object(sig, "research_bonus_for_symbol", return_value=(0.0, "")),
        ):
            sig.maybe_entries(
                sb, DEFAULT_PARAMS, "risk_on", "買い相場", 10_000, 0, set(), date(2027, 1, 4), True, skipped=skipped_cash
            )
        self.assertEqual(len(skipped_cash), 2)
        self.assertTrue(all("現金不足" in line and "枠=50,000円" in line for line in skipped_cash))

        # 枠が埋まっている（open_count == max_positions）
        skipped_slot: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", side_effect=lambda _s, sym, limit=120: _bars(5590.0 if sym == "4063.T" else 16650.0)),
            mock.patch.object(sig, "score_probe", return_value=(60.0, "仮の買い条件")),
            mock.patch.object(sig, "research_bonus_for_symbol", return_value=(0.0, "")),
        ):
            sig.maybe_entries(
                sb, DEFAULT_PARAMS, "risk_on", "買い相場", 1_000_000, DEFAULT_PARAMS["max_positions"], set(), date(2027, 1, 4), True, skipped=skipped_slot
            )
        self.assertEqual(len(skipped_slot), 2)
        self.assertTrue(all("枠が埋まっている" in line and "枠=50,000円" in line for line in skipped_slot))

    def test_scale_in_skip_reasons(self):
        sb = self._base_sb(100_000)
        pos = {
            "id": "p1",
            "symbol": "4063.T",
            "qty": 1,
            "avg_price": 5000.0,
            "opened_at": "2026-12-20",
            "payload": {"scale_level": 1, "name": "信越化学工業"},
        }
        # 10万円資本 -> confirm(Lv2)枠 = 100,000 * 0.20 * 0.35 = 7,000円 < 株価 10,000円
        skipped_lot: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", return_value=_bars(10_000.0)),
            mock.patch.object(sig, "decide_scale_in", return_value=(2, "確認買い増し", ["陽線", "RSI上向き"])),
        ):
            spent, notes = sig.maybe_scale_in(
                sb, DEFAULT_PARAMS, [pos], 100_000, 100_000, date(2027, 1, 4), "risk_on", True, skipped=skipped_lot
            )
        self.assertEqual((spent, notes), (0.0, []))
        self.assertEqual(len(skipped_lot), 1)
        self.assertIn("4063.T", skipped_lot[0])
        self.assertIn("7,000円", skipped_lot[0])
        self.assertIn("1株も買えない", skipped_lot[0])

        # 現金不足
        skipped_cash: list[str] = []
        with (
            mock.patch.object(sig, "load_closes", return_value=_bars(5_000.0)),
            mock.patch.object(sig, "decide_scale_in", return_value=(2, "確認買い増し", ["陽線", "RSI上向き"])),
        ):
            sig.maybe_scale_in(
                sb, DEFAULT_PARAMS, [pos], 1_000, 1_000_000, date(2027, 1, 4), "risk_on", True, skipped=skipped_cash
            )
        self.assertEqual(len(skipped_cash), 1)
        self.assertIn("70,000円", skipped_cash[0])
        self.assertIn("現金不足", skipped_cash[0])

    def test_update_risk_and_weekly_loss_threshold_use_1m_capital(self):
        sb = self._base_sb(1_000_000)
        # 週間損 -10,000円は 10万円の -5%(-5,000円)超だが、100万円の -5%(-50,000円)以内 -> 停止しない
        sb.tables["trade_positions"].append(
            {"mode": "paper", "status": "closed", "realized_pnl": -10_000.0, "closed_at": "2027-01-04"}
        )
        state = sig.update_risk(sb, DEFAULT_PARAMS, 990_000.0, date(2027, 1, 4), False)
        self.assertFalse(state["kill_switch"])
        self.assertAlmostEqual(state["drawdown_pct"], 0.01, places=6)
        self.assertEqual(sb.tables["trade_risk_state"][1]["capital_jpy"], 100_000)

        # capital_jpy 未設定時の既定は 100万円
        self.assertEqual(sig._capital_of({}), 1_000_000.0)
        self.assertEqual(sig._capital_of({"capital_jpy": 100_000}), 100_000.0)

    def test_main_records_capital_in_daily_pnl_and_skips_dry_write(self):
        sb = self._base_sb(1_000_000)
        sb.tables["trade_params"] = [{"id": "strategy_v1", "value": dict(DEFAULT_PARAMS)}]
        sb.tables["trade_positions"] = [
            {"mode": "paper", "status": "closed", "realized_pnl": -1228.6, "closed_at": "2026-11-23"}
        ]
        # dry-run は何も書かない
        with (
            mock.patch.object(sig, "sb_client", return_value=sb),
            mock.patch.object(sig, "regime_of", return_value=("risk_on", "買い相場")),
            mock.patch.object(sig, "load_closes", return_value=_bars(5590.0)),
            mock.patch.object(sig, "score_probe", return_value=None),
            mock.patch.object(sig, "today_jst", return_value=date(2027, 1, 4)),
            mock.patch.object(sys, "argv", ["jarvis_trade_signal.py", "--dry-run"]),
        ):
            self.assertEqual(sig.main(), 0)
        self.assertEqual(sb.tables["trade_daily_pnl"], [])

        # 本実行（FakeSB）は payload.capital_jpy=1000000 を記録し、live は変えない
        with (
            mock.patch.object(sig, "sb_client", return_value=sb),
            mock.patch.object(sig, "regime_of", return_value=("risk_on", "買い相場")),
            mock.patch.object(sig, "load_closes", return_value=_bars(5590.0)),
            mock.patch.object(sig, "score_probe", return_value=None),
            mock.patch.object(sig, "today_jst", return_value=date(2027, 1, 4)),
            mock.patch.object(sys, "argv", ["jarvis_trade_signal.py"]),
        ):
            self.assertEqual(sig.main(), 0)
        self.assertEqual(len(sb.tables["trade_daily_pnl"]), 1)
        row = sb.tables["trade_daily_pnl"][0]
        self.assertEqual(row["payload"]["capital_jpy"], 1_000_000.0)
        self.assertAlmostEqual(row["equity"], 998_771.4, places=2)
        self.assertAlmostEqual(row["drawdown_pct"], 1228.6 / 1_000_000.0, places=6)
        self.assertEqual(sb.tables["trade_risk_state"][1]["capital_jpy"], 100_000)


if __name__ == "__main__":
    unittest.main()
