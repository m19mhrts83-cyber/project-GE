#!/usr/bin/env python3
"""登録した明細を必ず『集計に含めない』にする流れ。架空の値だけ。ネットワーク・Playwright 不要。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SYNC = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(SYNC))

import jarvis_zaim_akatsuki_weekly as bond_weekly  # noqa: E402
import jarvis_zaim_bloomo_weekly as stock_weekly  # noqa: E402
import jarvis_zaim_quality_check as qc  # noqa: E402
import zaim_exclude_after_create as zex  # noqa: E402
import zaim_row_match as zm  # noqa: E402

ACCT = "テスト証券"
MEMO = "週次評価 1,000→2,234"
DAY = "2026-01-05"


def web_row(rid, price="¥1,234", *, calc=zm.CALC_INCLUDE, title="常に含める（標準）",
            acct="", to_acct=ACCT, comment=MEMO, place=""):
    return {"price": price, "calc": calc, "calc_title": title, "acct": acct, "to_acct": to_acct,
            "place": place, "name": "", "comment": comment, "edit_url": f"/money/{rid}/edit"}


def entry(**kw):
    base = {"date": DAY, "kind": "income", "amount": 1234, "account": ACCT,
            "category": "テスト増収", "genre": "", "comment": MEMO}
    return {**base, **kw}


class EditError(RuntimeError):
    pass


class FakeZedit:
    """zaim_money_edit の代わり。save: 'ok'=保存して反映 / 'nosave'=反映されない / 'raise'=例外。"""

    EditError = EditError

    def __init__(self, rows, *, save="ok", form=True, read_error=None):
        self.rows, self.save, self.form, self.read_error = rows, save, form, read_error
        self.changes = []

    def rows_for_day(self, page, day, amount):
        if self.read_error:
            raise EditError(self.read_error)
        if not self.rows:
            raise EditError(zm.R_NO_ROWS)
        return [dict(r) for r in self.rows]

    def search_form_present(self, page):
        return self.form

    def change_aggregate_by_id(self, page, *, day, amount, zaim_id, value, expect_prev_value, shot_prefix=""):
        self.changes.append((zaim_id, value, expect_prev_value))
        if self.save == "raise":
            raise TimeoutError("x")
        if self.save == "nosave":
            return {"ok": False, "verified": False, "prev_agg": expect_prev_value,
                    "message": "保存後の確認で反映を確認できない"}
        for r in self.rows:
            if zm.edit_id_from_url(r["edit_url"]) == zaim_id:
                r["calc"] = zm.CALC_EXCLUDE if value == "exclude" else zm.CALC_INCLUDE
        return {"ok": True, "verified": True, "prev_agg": expect_prev_value, "message": "ok"}


class PickNewRowTests(unittest.TestCase):
    def test_income_row_without_shop_is_found_by_new_id(self):
        rows = [web_row("1", comment="前の記録"), web_row("2")]
        row, why = zm.pick_new_row(rows, amount=1234, before_ids={"1"}, account=ACCT, memo=MEMO)
        self.assertEqual((why, zm.edit_id_from_url(row["edit_url"])), ("ok", "2"))

    def test_truncated_memo_matches(self):
        rows = [web_row("2", comment="週次評価 1,0…")]
        row, _ = zm.pick_new_row(rows, amount=1234, before_ids=set(), memo=MEMO)
        self.assertIsNotNone(row)

    def test_old_row_is_never_picked(self):
        row, why = zm.pick_new_row([web_row("1")], amount=1234, before_ids={"1"}, memo=MEMO)
        self.assertIsNone(row)
        self.assertEqual(why, zm.R_NO_NEW)

    def test_two_new_rows_narrow_by_account_else_stop(self):
        rows = [web_row("2", to_acct="別の口座"), web_row("3")]
        row, _ = zm.pick_new_row(rows, amount=1234, before_ids=set(), account=ACCT, memo=MEMO)
        self.assertEqual(zm.edit_id_from_url(row["edit_url"]), "3")
        row, why = zm.pick_new_row([web_row("2"), web_row("3")], amount=1234,
                                   before_ids=set(), account=ACCT, memo=MEMO)
        self.assertIsNone(row)
        self.assertIn(zm.R_MANY, why)

    def test_without_before_snapshot_memo_is_required(self):
        row, why = zm.pick_new_row([web_row("2")], amount=1234, before_ids=None)
        self.assertIsNone(row)
        self.assertEqual(why, zm.R_NO_BEFORE)

    def test_select_row_uses_to_account_for_income(self):
        row, why = zm.select_row([web_row("2")], amount=1234, pay=ACCT, expect_calc=zm.CALC_INCLUDE)
        self.assertEqual(why, "ok")

    def test_select_row_payment_still_uses_from_account(self):
        rows = [web_row("2", acct="別の口座", to_acct=ACCT)]
        row, why = zm.select_row(rows, amount=1234, pay=ACCT)
        self.assertIsNone(row)
        self.assertEqual(why, zm.R_NO_ACCOUNT)


class EnsureExcludedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "log.json"
        self.addCleanup(self.tmp.cleanup)

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8"))["entries"]

    def test_success_changes_verifies_and_records_how_to_revert(self):
        fz = FakeZedit([web_row("2")])
        res = zex.after_submit(fz, None, entry(), before_ids=set(), path=self.path)
        self.assertTrue(res["ok"])
        self.assertEqual(fz.changes, [("2", "exclude", "10")])
        e = self.saved()[0]
        self.assertEqual((e["status"], e["zaim_id"], e["prev_agg"]), ("excluded", "2", "10"))
        self.assertEqual(zex.pick_revert({"entries": self.saved()}, ["2"]), [e])

    def test_not_reflected_is_not_success(self):
        fz = FakeZedit([web_row("2")], save="nosave")
        res = zex.after_submit(fz, None, entry(), before_ids=set(), path=self.path)
        self.assertFalse(res["ok"])
        self.assertEqual(len(fz.changes), zex.DEFAULT_ATTEMPTS)
        self.assertEqual(self.saved()[0]["status"], "exclude_unconfirmed")
        self.assertEqual(len(zex.pick_retry({"entries": self.saved()})), 1)

    def test_exception_never_escapes_after_submit(self):
        fz = FakeZedit([web_row("2")], save="raise")
        res = zex.after_submit(fz, None, entry(), before_ids=set(), path=self.path)
        self.assertFalse(res["ok"])
        self.assertEqual(self.saved()[0]["status"], "exclude_unconfirmed")

    def test_row_not_found_changes_nothing(self):
        fz = FakeZedit([web_row("1")])
        res = zex.after_submit(fz, None, entry(), before_ids={"1"}, path=self.path)
        self.assertFalse(res["ok"])
        self.assertEqual(fz.changes, [])

    def test_already_excluded_row_is_only_confirmed(self):
        fz = FakeZedit([web_row("2", calc=zm.CALC_EXCLUDE, title="常に含めない")])
        res = zex.after_submit(fz, None, entry(), before_ids=set(), path=self.path)
        self.assertTrue(res["ok"])
        self.assertEqual(fz.changes, [])
        self.assertEqual(zex.pick_revert({"entries": self.saved()}, ["2"]), [])

    def test_empty_day_and_unreadable_day_differ(self):
        self.assertEqual(zex.snapshot_ids(FakeZedit([]), None, DAY, 1234), set())
        self.assertIsNone(zex.snapshot_ids(FakeZedit([], form=False), None, DAY, 1234))
        self.assertIsNone(zex.snapshot_ids(FakeZedit([], read_error="未ログイン"), None, DAY, 1234))

    def test_revert_restores_include_and_marks_record(self):
        fz = FakeZedit([web_row("2")])
        zex.after_submit(fz, None, entry(), before_ids=set(), path=self.path)
        ok, _ = zex.revert_one(fz, None, self.saved()[0], path=self.path)
        self.assertTrue(ok)
        self.assertEqual(fz.changes[-1], ("2", "include", "0"))
        self.assertEqual(self.saved()[0]["status"], "reverted")

    def test_broken_record_is_not_treated_as_empty(self):
        self.path.write_text("{", encoding="utf-8")
        with self.assertRaises(Exception):
            zex.load_record(self.path)


class RuleTests(unittest.TestCase):
    def test_valuation_words_force_exclude(self):
        self.assertTrue(zex.requires_exclude("テスト増収"))
        self.assertTrue(zex.requires_exclude("投資", "テスト減収"))
        self.assertFalse(zex.requires_exclude("食費", "食料品"))

    def test_slack_and_pending_line_say_do_not_register_again(self):
        self.assertIn("再登録しない", zex.slack_text(entry(), "理由", "2"))
        line = zex.pending_line(entry(), "理由")
        self.assertNotIn("\n", line)
        self.assertIn("再登録しない", line)

    def test_watch_catches_manual_entry_and_gives_matchable_action(self):
        cfg = {"must_exclude": [
            {"id": "a", "account_keywords": ["テスト証券"], "category_keywords": ["増収"]},
            {"id": "b", "category_keywords": ["増収", "減収"]},
        ]}
        rows = [{"日付": DAY, "方法": "income", "カテゴリ": "テスト増収", "カテゴリの内訳": "-",
                 "支払元": "-", "入金先": ACCT, "品目": "-", "メモ": "-", "お店": "-",
                 "収入": "1234", "支出": "0", "集計の設定": "常に集計に含める"}]
        found = qc.check_must_exclude(rows, cfg)
        self.assertEqual(len(found), 1)  # 2ルールに当たっても1件
        a = found[0]["action"]
        self.assertEqual((a["row_shop"], a["pay"]), ("", ACCT))
        row, why = zm.select_row([web_row("2", comment="")], amount=1234, pay=a["pay"],
                                 shop=a["row_shop"], expect_calc=zm.CALC_INCLUDE)
        self.assertEqual(why, "ok")


def quiet(fn):
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = fn()
    return rc, err.getvalue()


class WeeklyTests(unittest.TestCase):
    """除外が未確認のとき: 失敗を返す。state は進めて二重登録しない。"""

    def run_weekly(self, mod, state, post, argv, extra=()):
        saved = []
        with mock.patch.object(mod, "load_state", lambda: dict(state)), \
             mock.patch.object(mod, "save_state", saved.append), \
             mock.patch.object(mod, "post_zaim", post), \
             mock.patch.object(zex, "RECORD_PATH", Path(self.tmp.name) / "log.json"), \
             mock.patch.object(sys, "argv", ["x", *argv]):
            for p in extra:
                p.start()
                self.addCleanup(p.stop)
            rc, err = quiet(mod.main)
        return rc, err, saved

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    ARGS = ["--skip-fetch", "--value", "2234", "--apply", "--yes"]

    def test_bond_weekly_unconfirmed(self):
        rc, err, saved = self.run_weekly(bond_weekly, {"last_value_jpy": 1000}, lambda *a, **k: 4, self.ARGS)
        self.assertEqual(rc, 4)
        self.assertIs(saved[-1]["last_exclude_ok"], False)
        self.assertEqual(saved[-1]["last_value_jpy"], 2234)
        self.assertIn("再登録しない", err.strip().splitlines()[-1])

    def test_bond_weekly_same_day_rerun_stays_error_without_posting(self):
        st = {"last_value_jpy": 2234, "last_posted_date": bond_weekly.today_jst().isoformat(),
              "last_exclude_ok": False, "last_entry": entry()}
        post = mock.Mock()
        rc, _, saved = self.run_weekly(bond_weekly, st, post, self.ARGS)
        self.assertEqual(rc, 4)
        post.assert_not_called()
        self.assertEqual(saved, [])

    def test_resolved_record_clears_pending(self):
        path = Path(self.tmp.name) / "r.json"
        e = entry()
        zex.upsert_entry({**e, "key": zex.key_of(e), "status": "excluded"}, path)
        self.assertFalse(zex.exclude_pending({"last_exclude_ok": False, "last_entry": e}, path))
        self.assertFalse(zex.exclude_pending({"last_entry": e}, path))  # 旧 state

    def test_stock_weekly_unconfirmed_does_not_retry_or_report_ok(self):
        post = mock.Mock(return_value=(4, "口座が見つかりません"))
        meta = mock.Mock()
        rc, err, saved = self.run_weekly(
            stock_weekly, {"last_value_jpy": 1000}, post, self.ARGS,
            extra=[mock.patch.object(stock_weekly, "mark_sync_meta_bloomo_zaim_ok", meta)],
        )
        self.assertEqual(rc, 4)
        self.assertEqual(post.call_count, 1)
        meta.assert_not_called()
        self.assertIs(saved[-1]["last_exclude_ok"], False)


class CreateCliTests(unittest.TestCase):
    def test_dry_run_forces_exclude_for_valuation(self):
        fake_pw = types.ModuleType("playwright.sync_api")
        fake_pw.Page = object
        stubs = {"playwright.sync_api": fake_pw, "zaim_budget_apply": types.ModuleType("zaim_budget_apply")}
        if "playwright" not in sys.modules:
            stubs["playwright"] = types.ModuleType("playwright")
        with mock.patch.dict(sys.modules, stubs):
            sys.modules.pop("zaim_money_create", None)
            import zaim_money_create as create

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = create.main(["--dry-run", "--kind", "income", "--amount", "1", "--account", ACCT,
                                  "--category", "テスト増収"])
        self.assertEqual(rc, 0)
        self.assertIn("exclude=True", out.getvalue())


if __name__ == "__main__":
    unittest.main()
