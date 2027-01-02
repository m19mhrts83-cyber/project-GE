"""618: 手入力の値の基準日・種類、証券の内訳の分け方（ネット・DB・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import ast
import contextlib
import io
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_asset_618_values as v  # noqa: E402
import jarvis_portfolio_weekly as pw  # noqa: E402

TODAY = date(2027, 1, 4)
ENV = {
    "PRUDENTIAL_VALUE_JPY": "1,234",
    "PRUDENTIAL_VALUE_AS_OF": "2026-04-21",
    "PRUDENTIAL_VALUE_KIND": "解約返戻金",
    "PRUDENTIAL_VALUE_LOAN_BASIS": "控除前",
}


class ManualValue(unittest.TestCase):
    def get(self, aid="prudential_life", **over):
        return v.manual_value(aid, {**ENV, **over}, TODAY)

    def test_dated_value_keeps_its_own_date_and_kind(self) -> None:
        rec = self.get()
        self.assertEqual((rec["status"], rec["value_jpy"], rec["value_as_of"]), ("ok", 1234, "2026-04-21"))
        self.assertTrue(rec["stale"])
        self.assertEqual(v.parse_note(rec["note"]), {"kind": "surrender", "loan": "before", "via": "manual"})

    def test_missing_basis_date_is_never_saved(self) -> None:
        rec = self.get(PRUDENTIAL_VALUE_AS_OF="")
        self.assertEqual(rec["status"], "skipped")
        self.assertTrue(rec["stale"])
        self.assertNotIn("value_jpy", rec)

    def test_bad_or_future_date_is_error(self) -> None:
        for day in ("2026/04/21", "2026-4-21", "2027-01-05", "きのう"):
            self.assertEqual(self.get(PRUDENTIAL_VALUE_AS_OF=day)["status"], "error", day)

    def test_recent_value_is_not_stale_and_boundary(self) -> None:
        self.assertFalse(self.get(PRUDENTIAL_VALUE_AS_OF="2026-12-20")["stale"])
        self.assertFalse(v.is_stale("2026-10-06", TODAY))  # ちょうど90日
        self.assertTrue(v.is_stale("2026-10-05", TODAY))
        self.assertTrue(v.is_stale(None, TODAY))

    def test_unregistered_kind_is_saved_as_unknown_and_typo_is_error(self) -> None:
        rec = self.get(PRUDENTIAL_VALUE_KIND="", PRUDENTIAL_VALUE_LOAN_BASIS="")
        self.assertEqual((rec["value_kind"], rec["loan_basis"]), ("unknown", "unknown"))
        self.assertEqual(self.get(PRUDENTIAL_VALUE_KIND="返戻")["status"], "error")
        self.assertEqual(self.get(PRUDENTIAL_VALUE_LOAN_BASIS="まえ")["status"], "error")

    def test_loan_account_needs_a_date_too(self) -> None:
        env = {"SONYLIFE_LOAN_JPY": "0"}
        self.assertEqual(v.manual_value("sony_life_policy_loan", env, TODAY)["status"], "skipped")
        env["SONYLIFE_LOAN_AS_OF"] = "2026-12-01"
        self.assertEqual(v.manual_value("sony_life_policy_loan", env, TODAY)["value_kind"], "loan_balance")

    def test_every_manual_key_is_accepted_by_the_settings_form(self) -> None:
        """設定画面から入れられる名前と、書き込む側の許可一覧がずれない。"""
        import jarvis_kurashift_secrets as secrets
        route = (Path(pw.REPO) / "apps/trade-desk/app/api/secrets/route.ts").read_text(encoding="utf-8")
        for aid, prefix in v.MANUAL_PREFIX.items():
            suffixes = ("JPY", "AS_OF") if aid.endswith("_policy_loan") else ("JPY", "AS_OF", "KIND", "LOAN_BASIS")
            for suffix in suffixes:
                self.assertIn(f"{prefix}_{suffix}", secrets.ALLOWED_KEYS)
                self.assertIn(f'"{prefix}_{suffix}"', route)


class AxaKind(unittest.TestCase):
    def test_label_decides_kind(self) -> None:
        self.assertEqual(v.axa_value_kind("label:積立金"), "account_value")
        self.assertEqual(v.axa_value_kind("label:払いもどし"), "surrender")
        self.assertEqual(v.axa_value_kind("max_yen"), "unknown")


class AssetClass(unittest.TestCase):
    def test_fund_stock_unknown(self) -> None:
        self.assertEqual(v.zaim_asset_class(100, 500, 50_000), "stock")
        self.assertEqual(v.zaim_asset_class(20_000, 12_345, 24_690), "fund")
        self.assertEqual(v.zaim_asset_class(7, 10_000, 7), "fund")
        self.assertEqual(v.zaim_asset_class(100, 500, 1_000), "unknown")
        self.assertEqual(v.zaim_asset_class(0, 0, 10), "unknown")

    def test_totals(self) -> None:
        rows = [{"asset_class": "fund", "value_jpy": 3}, {"asset_class": "stock", "value_jpy": 5}, {"value_jpy": 7}]
        self.assertEqual(v.class_totals(rows), {"fund_jpy": 3, "stock_jpy": 5, "unknown_jpy": 7})


class Table:
    """portfolio_snapshots の最小の代わり。"""

    def __init__(self, db, name):
        self.db, self.name, self.filters, self.row = db, name, [], None

    def select(self, *_a):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, *_a):
        return self

    def upsert(self, row, **_k):
        if self.db.fail_for and row.get("account_id") in self.db.fail_for:
            raise RuntimeError("db down secret")
        self.row = row
        return self

    def execute(self):
        rows = self.db.rows.setdefault(self.name, [])
        if self.row is not None:
            key = (self.row["account_id"], self.row["as_of"])
            rows[:] = [r for r in rows if (r["account_id"], r["as_of"]) != key] + [dict(self.row)]
            return SimpleNamespace(data=[self.row])
        return SimpleNamespace(data=[r for r in rows if all(r.get(k) == x for k, x in self.filters)])


class Db:
    def __init__(self, rows=None, fail_for=()):
        self.rows, self.fail_for = {"portfolio_snapshots": list(rows or [])}, set(fail_for)

    def table(self, name):
        return Table(self, name)


class SaveManual(unittest.TestCase):
    def setUp(self) -> None:
        clean = {k: x for k, x in os.environ.items() if not k.startswith(("PRUDENTIAL_", "SONYLIFE_"))}
        for p in (mock.patch.dict(os.environ, {**clean, **ENV}, clear=True),
                  mock.patch.object(pw, "today_jst", lambda: TODAY)):
            p.start()
            self.addCleanup(p.stop)

    def test_weekly_run_does_not_create_a_row_dated_today(self) -> None:
        db = Db()
        for _ in range(2):  # 毎週動いても同じ1行
            self.assertEqual(pw.collect_manual(db, "prudential_life")["status"], "ok")
        rows = db.rows["portfolio_snapshots"]
        self.assertEqual([(r["as_of"], r["source"]) for r in rows], [("2026-04-21", "manual_value")])

    def test_no_basis_date_writes_nothing(self) -> None:
        db = Db()
        with mock.patch.dict(os.environ, {"PRUDENTIAL_VALUE_AS_OF": ""}):
            self.assertEqual(pw.collect_manual(db, "prudential_life")["status"], "skipped")
        self.assertEqual(db.rows["portfolio_snapshots"], [])

    def test_never_overwrites_a_web_value_of_the_same_day(self) -> None:
        web = {"account_id": "prudential_life", "as_of": "2026-04-21", "value_jpy": 9, "source": "weekly_web"}
        db = Db([web])
        self.assertEqual(pw.collect_manual(db, "prudential_life")["status"], "skipped")
        self.assertEqual(db.rows["portfolio_snapshots"], [web])

    def test_sony_suspended_keeps_skip_and_saves_postcard_value(self) -> None:
        db, sources = Db(), {}
        env = {"SONYLIFE_VALUE_JPY": "5000", "SONYLIFE_VALUE_AS_OF": "2026-11-30"}
        halted = {"status": "skipped", "reason": "サービス停止中"}
        with mock.patch.dict(os.environ, env), mock.patch.object(pw, "fetch_sony_by_account", return_value=halted), \
                mock.patch.object(pw, "estimate_sony_costs_from_zaim", return_value={}), \
                contextlib.redirect_stdout(io.StringIO()):
            pw.ingest_sony(db, sources, dry_run=False)
        self.assertEqual(sources["sony_life"]["status"], "skipped")
        self.assertEqual(sources["sony_life"]["manual"], {"saved": True})
        self.assertNotIn("manual", sources["sony_life_chikage"])
        self.assertEqual([r["as_of"] for r in db.rows["portfolio_snapshots"]], ["2026-11-30"])

    def test_one_failed_save_does_not_stop_others(self) -> None:
        db = Db(fail_for=["sbi_index"])
        sources = {a: {"status": "ok", "value_jpy": 10} for a in ("sbi_index", "mhi_stock")}
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(pw.save_source(db, sources, "sbi_index", source="zaim"))
            self.assertTrue(pw.save_source(db, sources, "mhi_stock", source="zaim"))
        self.assertEqual(sources["sbi_index"], {"status": "error", "reason": "save_failed: RuntimeError"})
        self.assertNotIn("secret", err.getvalue())

    def test_akatsuki_deposit_is_kept_apart_from_bond(self) -> None:
        db = Db()
        rec = {"value_jpy": 800, "deposit_jpy": 30, "deposits": [{"currency": "USD", "amount": 0.2, "value_jpy": 30}]}
        pw.upsert_akatsuki_holding(db, rec, as_of="2027-01-04")
        pw.upsert_akatsuki_holding(db, {"value_jpy": 800}, as_of="2027-01-05")
        first, second = db.rows["securities_holdings"]
        self.assertEqual(first["value_jpy"], 800)
        self.assertEqual(first["payload"]["breakdown"], {"bond_jpy": 800, "deposit_jpy": 30})
        self.assertIsNone(second["payload"]["breakdown"]["deposit_jpy"])  # 取れない時は 0 にしない


def _akatsuki_parser():
    """Playwright 無しの CI でも動くよう、純粋関数だけ取り出す。"""
    path = Path(pw.FINANCE) / "akatsuki_bond_balance.py"
    wanted = ("_first_number", "parse_deposits")
    body = [n for n in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ns: dict = {"re": re, "Any": Any}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), ns)  # noqa: S102
    return ns["parse_deposits"]


class AkatsukiDeposits(unittest.TestCase):
    def test_dollar_deposit(self) -> None:
        rows = [["MRF（口）", "0口", "0円", "--"], ["お預り金", "0円", "0円", "--"],
                ["お預り金（米ドル）", "1,000.50米ドル", "150,075円", "150.00円/米ドル"]]
        total, items = _akatsuki_parser()([{"category": "MRF/お預り金等", "eval": "150,075円"}], rows)
        self.assertEqual(total, 150_075)
        self.assertEqual([(d["currency"], d["amount"], d["value_jpy"]) for d in items], [("USD", 1000.5, 150_075)])

    def test_zero_and_missing_are_different(self) -> None:
        parse = _akatsuki_parser()
        self.assertEqual(parse([{"category": "MRF/お預り金等", "eval": "0円"}], []), (0, []))
        self.assertEqual(parse([{"category": "外国債券", "eval": "10円"}], []), (None, []))


if __name__ == "__main__":
    unittest.main()
