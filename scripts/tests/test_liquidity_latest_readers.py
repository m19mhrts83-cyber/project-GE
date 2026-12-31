"""liquidity_latest（口座ごとの最新1行の view）を読む Python 側: 引落の見張りと不動産の資金表（ネット・DB なし）。架空の値のみ。"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_card_debit_watch as watch  # noqa: E402
import jarvis_kurashift_re_ops_form_draft as draft  # noqa: E402


class Db:
    """表ごとの行を返す。view 側を壊した（無い）時は例外にする。"""

    def __init__(self, view=None, tables=None, view_error=False):
        self.view, self.tables, self.view_error = view, tables or {}, view_error

    def table(self, name):
        return Query(self, name)


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.filters = db, name, {}

    def select(self, *_):
        return self

    def order(self, *_, **__):
        return self

    limit = select

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def execute(self):
        if self.name == "liquidity_latest":
            if self.db.view_error:
                raise RuntimeError("relation does not exist")
            rows = self.db.view or []
        else:
            rows = self.db.tables.get(self.name, [])
        return types.SimpleNamespace(data=[r for r in rows if all(r.get(k) == v for k, v in self.filters.items())])


class SmbcFreshnessTests(unittest.TestCase):
    def freshness(self, db):
        with mock.patch.object(watch, "_sb", lambda: db):
            return watch.fetch_smbc_freshness("acct")

    def test_stale_and_unknown_are_reported_fresh_is_not(self):
        row = lambda f: [{"account_id": "acct", "freshness": f}]
        self.assertEqual(self.freshness(Db(view=row("stale"))), "古い")
        self.assertEqual(self.freshness(Db(view=row("unknown"))), "取れた時刻不明")
        self.assertIsNone(self.freshness(Db(view=row("fresh"))))
        self.assertIsNone(self.freshness(Db(view=row("none"))))

    def test_no_view_or_no_account_keeps_the_old_behaviour(self):
        self.assertIsNone(self.freshness(Db(view_error=True)))  # view 未適用 → 何も足さない
        self.assertIsNone(self.freshness(Db(view=[])))
        with mock.patch.object(watch, "_sb", lambda: Db(view=[{"account_id": "acct", "freshness": "stale"}])):
            self.assertIsNone(watch.fetch_smbc_freshness(""))

    def test_print_block_says_the_balance_is_for_reference_only_when_old(self):
        import contextlib
        import io

        def block(note):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                watch.print_block({"cards": {}, "smbc_balance_old": note}, 12345)
            return out.getvalue()

        self.assertIn("残高が古いので参考", block("古い"))
        self.assertIn("取れた時刻不明", block("取れた時刻不明"))
        self.assertNotIn("参考", block(None))


class BankTotalTests(unittest.TestCase):
    VIEW = [
        {"account_id": "a", "kind": "bank", "balance_jpy": 100000, "as_of": "2030-01-10", "count_in_assets": True, "freshness": "fresh"},
        {"account_id": "b", "kind": "bank", "balance_jpy": 50000, "as_of": "2030-01-09", "count_in_assets": True, "freshness": "stale"},
        {"account_id": "c", "kind": "bank", "balance_jpy": 70000, "as_of": "2030-01-10", "count_in_assets": False, "freshness": "fresh"},
        {"account_id": "d", "kind": "bank", "balance_jpy": 30000, "as_of": "2030-01-10", "count_in_assets": None, "freshness": "unknown"},
    ]

    def test_total_counts_only_true_and_notes_old_and_undecided(self):
        total, note = draft._zaim_bank_total_yen(Db(view=self.VIEW))
        self.assertEqual(total, 150000)  # a と b だけ（false・未決は合計の外）
        self.assertIn("2口座", note)
        self.assertIn("古い・時刻不明 1口座", note)
        self.assertIn("未決 1口座は合計の外", note)

    def test_without_the_view_it_falls_back_to_the_old_total(self):
        db = Db(view_error=True, tables={
            "liquidity_accounts": [{"id": "a", "name": "A", "kind": "bank", "active": True}],
            "liquidity_snapshots": [{"account_id": "a", "as_of": "2030-01-10", "balance_jpy": 90000}],
        })
        total, note = draft._zaim_bank_total_yen(db)
        self.assertEqual(total, 90000)
        self.assertIn("1口座", note)


if __name__ == "__main__":
    unittest.main()
