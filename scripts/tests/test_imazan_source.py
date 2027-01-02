"""jarvis_imazan_source のテスト（架空のデータだけ・通信なし）。

正常・形を変えた写し（止まる・知らせ・古い印）・値を変えた写し（違いの印）を見る。
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_imazan_source as im  # noqa: E402


def fake_payload() -> dict:
    return {
        "version": 1,
        "updatedAt": "2030-01-05T00:00:00Z",
        "loans": [
            {
                "id": "aaaa-1111",
                "name": "架空ローンA",
                "bankName": "架空銀行",
                "categories": ["架空"],
                "principal": 1_000_000,
                "startDate": "2030-01-10",
                "firstPaymentDate": "2030-02-10",
                "paymentDay": 10,
                "totalPayments": 24,
                "repaymentType": "equal_payment",
                "rateType": "fixed",
                "ratePeriods": [{"effectiveFrom": "2030-01-10", "annualRatePercent": 1.5}],
                "standardMonthlyPayment": 42_320,
                "actualPayments": [],
            },
            {
                "id": "bbbb-2222",
                "name": "架空ローンB",
                "bankName": "架空信金",
                "principal": 500_000,
                "startDate": "2030-03-01",
                "firstPaymentDate": "2030-04-20",
                "paymentDay": 20,
                "totalPayments": 12,
                "repaymentType": "equal_principal",
                "rateType": "variable",
                "ratePeriods": [
                    {"effectiveFrom": "2030-03-01", "annualRatePercent": 2.0},
                    {"effectiveFrom": "2030-09-01", "annualRatePercent": 2.5},
                ],
                "actualPayments": [
                    {"paymentNumber": 1, "paymentDate": "2030-04-20", "balanceAfter": 460_000},
                    {"paymentNumber": 2, "paymentDate": "2030-05-20", "balanceAfter": 420_000},
                ],
            },
        ],
    }


def fake_table() -> list:
    return [
        {"id": "fixed-a", "name": "架空ローンA", "lender": "架空銀行", "principal_jpy": 1_000_000, "rate_pct": 1.5,
         "rate_type": "固定", "start_date": "2030-01-10", "payoff_date": "2032-01-10", "monthly_payment_jpy": 42_320,
         "balance_jpy": 669_996},
        {"id": "bbbb-2222", "name": "架空ローンB", "lender": "架空信金", "principal_jpy": 500_000, "rate_pct": 2.5,
         "rate_type": "変動（半年見直し）", "start_date": "2030-03-01", "payoff_date": "2031-03-20",
         "monthly_payment_jpy": None, "balance_jpy": 252_000},
        {"id": "policy-loan-x", "name": "架空の契約者貸付", "principal_jpy": 300_000, "balance_jpy": 300_000},
    ]


ID_MAP = [
    {"table_id": "fixed-a", "imazan_id": "aaaa-1111", "scope": "imazan"},
    {"table_id": "bbbb-2222", "imazan_id": "bbbb-2222", "scope": "imazan"},
    {"table_id": "policy-loan-x", "imazan_id": None, "scope": "asset_side"},
]

ON = date(2030, 10, 1)


def raw(p: dict) -> bytes:
    return json.dumps(p, ensure_ascii=False).encode("utf-8")


class ShapeTest(unittest.TestCase):
    def test_normal_shape_passes(self) -> None:
        self.assertEqual(im.validate_shape(fake_payload()), [])

    def test_extra_keys_are_allowed(self) -> None:
        p = fake_payload()
        p["newTopKey"] = 1
        p["loans"][0]["newLoanKey"] = "x"
        self.assertEqual(im.validate_shape(p), [])

    def test_changed_shapes_are_caught(self) -> None:
        cases = {
            "loans を別名に": lambda p: p.__setitem__("items", p.pop("loans")),
            "principal を別名に": lambda p: p["loans"][0].__setitem__("amount", p["loans"][0].pop("principal")),
            "日付が壊れた": lambda p: p["loans"][1].__setitem__("startDate", "3/1/2030"),
            "返済方法が知らない値": lambda p: p["loans"][0].__setitem__("repaymentType", "bullet"),
            "金利が文字": lambda p: p["loans"][1]["ratePeriods"][0].__setitem__("annualRatePercent", "2.0"),
            "ID が重なる": lambda p: p["loans"][1].__setitem__("id", "aaaa-1111"),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                p = fake_payload()
                mutate(p)
                self.assertTrue(im.validate_shape(p), label)


class SnapshotTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.sdir = Path(self.td.name) / "snaps"

    def tearDown(self) -> None:
        self.td.cleanup()

    def manifest(self) -> list:
        return [json.loads(l) for l in (self.sdir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_normal_fetch_keeps_copy_hash_and_last_good(self) -> None:
        data = raw(fake_payload())
        rec = im.record_snapshot(data, self.sdir, meta={"modifiedTime": "2030-01-05T00:00:01Z"}, fetched_at="2030-01-06T00:00:00Z")
        entry = rec["entry"]
        self.assertTrue(entry["ok"])
        self.assertEqual(entry["sha256"], im.sha256_hex(data))
        self.assertEqual((self.sdir / entry["path"]).read_bytes(), data)
        self.assertEqual(rec["last_good"]["sha256"], entry["sha256"])
        self.assertTrue(entry["changed_since_last_good"])
        self.assertEqual(len(self.manifest()), 1)
        # 同じ中身をもう一度取ると「変わっていない」
        rec2 = im.record_snapshot(data, self.sdir, fetched_at="2030-01-07T00:00:00Z")
        self.assertFalse(rec2["entry"]["changed_since_last_good"])
        self.assertEqual(len(self.manifest()), 2)

    def test_changed_shape_stops_and_points_to_last_good(self) -> None:
        good = im.record_snapshot(raw(fake_payload()), self.sdir, fetched_at="2030-01-06T00:00:00Z")["entry"]
        broken = fake_payload()
        broken["loans"][0]["amount"] = broken["loans"][0].pop("principal")
        rec = im.record_snapshot(raw(broken), self.sdir, fetched_at="2030-01-08T00:00:00Z")
        self.assertFalse(rec["entry"]["ok"])
        self.assertIsNone(rec["payload"])
        # 壊れた写しも残る（後で見るため）が、良い写しの指し先は動かない
        self.assertTrue((self.sdir / rec["entry"]["path"]).is_file())
        self.assertEqual(rec["last_good"]["sha256"], good["sha256"])
        notice = im.stop_notice(rec["entry"]["errors"], rec["last_good"])
        self.assertFalse(notice["ok"])
        self.assertTrue(notice["stale"])
        self.assertEqual(notice["reason"], "shape_changed")
        self.assertEqual(notice["last_good"], good["path"])
        self.assertEqual(notice["last_synced_at"], "2030-01-06T00:00:00Z")
        self.assertIn("最終同期日: 2030-01-06T00:00:00Z", notice["message"])

    def test_not_json_is_a_shape_error(self) -> None:
        rec = im.record_snapshot(b"<html>login</html>", self.sdir, fetched_at="2030-01-06T00:00:00Z")
        self.assertFalse(rec["entry"]["ok"])
        self.assertIsNone(rec["last_good"])
        self.assertIn("良い写しはまだ無い", im.stop_notice(rec["entry"]["errors"], None)["message"])

    def test_load_payload_from_drive_stops_with_code_3(self) -> None:
        im.record_snapshot(raw(fake_payload()), self.sdir, fetched_at="2030-01-06T00:00:00Z")
        broken = fake_payload()
        del broken["loans"]
        token = Path(self.td.name) / "token.json"
        token.write_text("{}", encoding="utf-8")
        env = {im.FILE_ID_ENV: "fake-file-id", im.TOKEN_ENV: str(token), im.SNAPSHOT_DIR_ENV: str(self.sdir)}
        with mock.patch.object(im, "drive_service", return_value=object()), mock.patch.object(
            im, "fetch_by_id", return_value=(raw(broken), {"modifiedTime": "2030-01-08T00:00:00Z"})
        ) as fetch:
            result, payload, code = im.load_payload(argparse.Namespace(snapshot=None), env)
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args[0][1], "fake-file-id")  # ファイルIDで取る
        self.assertEqual(code, 3)
        self.assertIsNone(payload)
        self.assertTrue(result["stale"])
        self.assertEqual(result["last_synced_at"], "2030-01-06T00:00:00Z")

    def test_load_payload_from_drive_ok(self) -> None:
        token = Path(self.td.name) / "token.json"
        token.write_text("{}", encoding="utf-8")
        env = {im.FILE_ID_ENV: "fake-file-id", im.TOKEN_ENV: str(token), im.SNAPSHOT_DIR_ENV: str(self.sdir)}
        with mock.patch.object(im, "drive_service", return_value=object()), mock.patch.object(
            im, "fetch_by_id", return_value=(raw(fake_payload()), {"modifiedTime": "2030-01-05T00:00:01Z"})
        ):
            result, payload, code = im.load_payload(argparse.Namespace(snapshot=None), env)
        self.assertEqual(code, 0)
        self.assertFalse(result["stale"])
        self.assertEqual(len(payload["loans"]), 2)
        self.assertEqual(result["drive_modified_time"], "2030-01-05T00:00:01Z")

    def test_missing_settings(self) -> None:
        result, _, code = im.load_payload(argparse.Namespace(snapshot=None), {im.SNAPSHOT_DIR_ENV: str(self.sdir)})
        self.assertEqual(code, 2)
        self.assertIn(im.FILE_ID_ENV, result["reason"])

    def test_cli_snapshot_shape_changed_returns_3(self) -> None:
        broken = fake_payload()
        broken["version"] = "1"
        p = Path(self.td.name) / "broken.json"
        p.write_bytes(raw(broken))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict("os.environ", {im.SNAPSHOT_DIR_ENV: str(self.sdir)}), redirect_stdout(out), redirect_stderr(err):
            code = im.main(["--snapshot", str(p)])
        self.assertEqual(code, 3)
        self.assertIn('"stale": true', out.getvalue())
        self.assertIn("止めた", err.getvalue())


class DiffTest(unittest.TestCase):
    def test_same_values_no_diff_and_asset_side_is_quiet(self) -> None:
        d = im.diff_rows(fake_payload(), fake_table(), ID_MAP, on=ON)
        self.assertEqual(d["counts"]["matched"], 2)
        self.assertEqual(d["counts"]["with_diff"], 0, d["matched"])
        self.assertEqual(d["counts"]["warnings"], 0)
        self.assertEqual(d["counts"]["asset_side"], 1)
        self.assertEqual(d["asset_side"][0]["table_id"], "policy-loan-x")
        # 残高は画面と同じ計算の「比べる日までの残高」。実績の行があればそこから続ける
        a = next(m for m in d["matched"] if m["table_id"] == "fixed-a")
        self.assertEqual(a["imazan_info"]["balance_last_payment_date"], "2030-09-10")
        self.assertIsNone(a["imazan_info"]["balance_last_actual_date"])
        b = next(m for m in d["matched"] if m["table_id"] == "bbbb-2222")
        self.assertEqual(b["imazan_info"]["balance_last_actual_date"], "2030-05-20")

    def test_changed_value_gets_diff_mark(self) -> None:
        p = copy.deepcopy(fake_payload())
        p["loans"][0]["principal"] = 1_100_000
        p["loans"][1]["ratePeriods"][1]["annualRatePercent"] = 2.75
        p["loans"][1]["actualPayments"][-1]["balanceAfter"] = 419_000
        d = im.diff_rows(p, fake_table(), ID_MAP, on=ON)
        self.assertEqual(d["counts"]["with_diff"], 2)
        a = next(m for m in d["matched"] if m["table_id"] == "fixed-a")
        self.assertEqual(a["fields"]["principal_jpy"], {"imazan": 1_100_000.0, "table": 1_000_000.0})
        b = next(m for m in d["matched"] if m["table_id"] == "bbbb-2222")
        self.assertEqual(set(b["fields"]), {"rate_pct", "balance_jpy"})

    def test_rate_is_taken_on_the_compare_date(self) -> None:
        d = im.diff_rows(fake_payload(), fake_table(), ID_MAP, on=date(2030, 5, 1))
        b = next(m for m in d["matched"] if m["table_id"] == "bbbb-2222")
        self.assertEqual(b["fields"]["rate_pct"], {"imazan": 2.0, "table": 2.5})

    def test_unmapped_rows_warn_but_nothing_is_written(self) -> None:
        p = fake_payload()
        extra = copy.deepcopy(p["loans"][0])
        extra["id"] = "cccc-3333"
        p["loans"].append(extra)
        table = fake_table() + [{"id": "only-in-table", "name": "架空"}]
        before_p, before_t = copy.deepcopy(p), copy.deepcopy(table)
        d = im.diff_rows(p, table, ID_MAP, on=ON)
        kinds = sorted(w["kind"] for w in d["warnings"])
        self.assertEqual(kinds, ["imazan_only_unmapped", "table_only_unmapped"])
        self.assertEqual(p, before_p)
        self.assertEqual(table, before_t)

    def test_mapped_but_missing(self) -> None:
        p = fake_payload()
        p["loans"] = p["loans"][:1]
        d = im.diff_rows(p, fake_table(), ID_MAP, on=ON)
        self.assertEqual(d["warnings"], [{"kind": "mapped_but_missing", "table_id": "bbbb-2222", "imazan_id": "bbbb-2222", "missing": "イマザン"}])

    def test_id_map_file_and_bad_scope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ok = Path(td) / "map.json"
            ok.write_text(json.dumps({"version": 1, "entries": [{"table_id": "x", "imazan_id": "y"}]}), encoding="utf-8")
            self.assertEqual(im.load_id_map(ok)[0]["scope"], "imazan")
            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps({"entries": [{"table_id": "x", "scope": "other"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                im.load_id_map(bad)

    def test_example_id_map_in_repo_loads(self) -> None:
        example = Path(__file__).resolve().parents[2] / "config" / "imazan_id_map.example.json"
        entries = im.load_id_map(example)
        self.assertIn("asset_side", {e["scope"] for e in entries})

    def test_to_table_rows_uses_fixed_ids(self) -> None:
        rows = im.to_table_rows(fake_payload(), ID_MAP, on=ON)
        self.assertEqual([r["id"] for r in rows], ["fixed-a", "bbbb-2222"])
        self.assertEqual(rows[0]["payoff_date"], "2032-01-01")
        self.assertEqual(rows[1]["balance_jpy"], 252_000.0)
        self.assertEqual(rows[1]["rate_pct"], 2.5)
        unmapped = im.to_table_rows(fake_payload(), [], on=ON)
        self.assertTrue(all(r["payload"].get("_imazan_unmapped") for r in unmapped))


def rate_up_loan(**extra) -> dict:
    """架空: 60万円・24回・元利均等。年2.0% → 7回目（2030-07-15）から年3.0%。当初の額は 25,524。"""
    loan = {
        "id": "dddd-4444",
        "name": "架空ローンD",
        "bankName": "架空銀行",
        "principal": 600_000,
        "startDate": "2029-12-15",
        "firstPaymentDate": "2030-01-15",
        "paymentDay": 15,
        "totalPayments": 24,
        "repaymentType": "equal_payment",
        "rateType": "variable",
        "paymentRecalcRule": "none",
        "ratePeriods": [
            {"effectiveFrom": "2029-12-15", "annualRatePercent": 2.0},
            {"effectiveFrom": "2030-07-15", "annualRatePercent": 3.0},
        ],
        "standardMonthlyPayment": 25_524,
        "actualPayments": [],
    }
    loan.update(extra)
    return loan


def one_loan_diff(loan: dict, table_row: dict) -> dict:
    payload = {"version": 1, "loans": [loan]}
    row = {"id": "fixed-d", "name": loan["name"], "lender": loan["bankName"], "principal_jpy": loan["principal"],
           "rate_pct": 3.0, "rate_type": "変動", "start_date": loan["startDate"], "payoff_date": "2031-12-15",
           "balance_jpy": im.computed_balance(loan, ON)["balance"]}
    row.update(table_row)
    d = im.diff_rows(payload, [row], [{"table_id": "fixed-d", "imazan_id": loan["id"], "scope": "imazan"}], on=ON)
    return d["matched"][0]


class NextPaymentTest(unittest.TestCase):
    def test_initial_amount(self) -> None:
        self.assertEqual(im._annuity(600_000, 2.0, 24), 25_524)
        self.assertEqual(im._annuity(1_000_000, 1.5, 24), 42_320)

    def test_rate_rise_recalculates_next_amount(self) -> None:
        # 6回払った後の残高 452,240 を、年3.0%・残り18回で計算し直すと 25,725
        nxt = im.next_payment(rate_up_loan(), ON)
        self.assertEqual(nxt["amount"], 25_725)
        self.assertEqual(nxt["date"], "2030-10-15")
        # 上がる前の日なら当初の額のまま
        self.assertEqual(im.next_payment(rate_up_loan(), date(2030, 3, 1))["amount"], 25_524)

    def test_rate_rise_is_not_a_false_diff(self) -> None:
        m = one_loan_diff(rate_up_loan(), {"monthly_payment_jpy": 25_725})
        self.assertNotIn("monthly_payment_jpy", m["fields"])
        self.assertEqual(m["imazan_info"]["initial_monthly_payment_jpy"], 25_524.0)
        self.assertEqual(m["imazan_info"]["next_payment_date"], "2030-10-15")

    def test_table_still_on_initial_amount_is_a_diff(self) -> None:
        m = one_loan_diff(rate_up_loan(), {"monthly_payment_jpy": 25_524})
        self.assertEqual(m["fields"]["monthly_payment_jpy"], {"imazan": 25_725.0, "table": 25_524.0})

    def test_continues_from_last_actual_row(self) -> None:
        actual = [{"paymentNumber": 8, "paymentDate": "2030-08-15", "totalPayment": 25_800, "balanceAfter": 410_000}]
        # none で金利が当初と違う時は、実績の残高と残りの回数で計算し直す（画面と同じ）
        loan = rate_up_loan(actualPayments=actual)
        self.assertEqual(im.next_payment(loan, ON)["amount"], im._annuity(410_000, 3.0, 16))
        # ルールがある時（5年・125%）は、実績の次の回は当初の額に戻る（画面と同じ）
        both = rate_up_loan(actualPayments=actual, paymentRecalcRule="both")
        self.assertEqual(im.next_payment(both, ON)["amount"], 25_524)
        # 残高は実績の残高から続く
        bal = im.computed_balance(loan, ON)
        self.assertEqual(bal["last_actual_date"], "2030-08-15")
        self.assertEqual(bal["last_payment_number"], 9)
        self.assertLess(bal["balance"], 410_000)

    def test_amount_not_derivable_goes_to_not_compared(self) -> None:
        bonus = one_loan_diff(rate_up_loan(bonusEnabled=True), {"monthly_payment_jpy": 1})
        self.assertIn("monthly_payment_jpy", bonus["not_compared"])
        self.assertNotIn("monthly_payment_jpy", bonus["fields"])
        self.assertIn("ボーナス", bonus["imazan_info"]["monthly_not_compared_reason"])
        principal = one_loan_diff(rate_up_loan(repaymentType="equal_principal"), {"monthly_payment_jpy": 1})
        self.assertIn("monthly_payment_jpy", principal["not_compared"])
        done = im.next_payment(rate_up_loan(), date(2035, 1, 1))
        self.assertIsNone(done["amount"])

    def test_rate_type_written_as_sentence_is_not_compared(self) -> None:
        m = one_loan_diff(rate_up_loan(), {"monthly_payment_jpy": 25_725, "rate_type": "年3.0%（契約書の2ページ）"})
        self.assertIn("rate_type", m["not_compared"])
        self.assertFalse(m["diff"], m["fields"])
        # 読み替えられる書き方で違えば違いに出す
        m2 = one_loan_diff(rate_up_loan(), {"monthly_payment_jpy": 25_725, "rate_type": "固定（10年）"})
        self.assertEqual(m2["fields"]["rate_type"], {"imazan": "variable", "table": "固定（10年）"})


class SyncPlanTest(unittest.TestCase):
    def plan(self, loan: dict, row: dict) -> dict:
        base = {"id": "fixed-d", "name": "旧い架空の名前", "lender": "架空銀行", "principal_jpy": 600_000, "rate_pct": 2.0,
                "rate_type": "変動（半年見直し）", "start_date": "2029-12-15", "payoff_date": None,
                "monthly_payment_jpy": 25_524, "annual_payment_jpy": 25_524 * 12, "balance_jpy": 1,
                "category_major": "架空", "payload": {"note": "架空の根拠", "rateHistory": [{"from": "2029-12-15", "rate": 2.0, "memo": "m"}]}}
        base.update(row)
        p = im.build_sync_plan({"version": 1, "loans": [loan]}, [base],
                               [{"table_id": "fixed-d", "imazan_id": loan["id"], "scope": "imazan"}],
                               sha256="f" * 64, fetched_at="2030-10-01T00:00:00Z", on=ON, synced_at="2030-10-01T01:00:00Z")
        return p["updates"][0]

    def test_columns_and_payload(self) -> None:
        u = self.plan(rate_up_loan(), {})
        v = u["values"]
        self.assertEqual(v["name"], "架空ローンD")
        self.assertEqual(v["rate_pct"], 3.0)
        self.assertEqual(v["monthly_payment_jpy"], 25_725)  # 次に来る回の額
        self.assertEqual(v["annual_payment_jpy"], 25_725 * 12)  # 年額は月額×12 で作られていたので一緒に替える
        self.assertEqual(v["payoff_date"], "2031-12-15")
        self.assertEqual(v["rate_type"], "変動（半年見直し）")  # 同じ種類なら書き方を残す
        self.assertEqual(u["changes"]["monthly_payment_jpy"], {"before": 25_524, "after": 25_725})
        self.assertNotIn("rate_type", u["changes"])
        pl = v["payload"]
        self.assertEqual(pl["note"], "架空の根拠")
        self.assertEqual(pl["rateHistory"], [{"from": "2029-12-15", "rate": 2.0, "memo": "m"}, {"from": "2030-07-15", "rate": 3.0}])
        self.assertEqual(pl["termMonths"], 24)
        bal = im.computed_balance(rate_up_loan(), ON)
        self.assertEqual(pl["sync"], {
            "source": "imazan", "sha256": "f" * 64, "fetched_at": "2030-10-01T00:00:00Z", "imazan_id": "dddd-4444",
            "balance": {"source": "imazan_calc", "as_of": "2030-10-01", "last_payment_number": 9,
                        "last_payment_date": "2030-09-15", "last_actual_date": None},
        })
        self.assertEqual(v["synced_at"], "2030-10-01T01:00:00Z")
        self.assertEqual(v["balance_jpy"], bal["balance"])  # 画面と同じ「比べる日までの残高」
        self.assertEqual((pl["balance"], pl["asOf"]), (bal["balance"], "2030-10-01"))
        self.assertEqual(u["changes"]["balance_jpy"], {"before": 1, "after": bal["balance"]})
        self.assertNotIn("category_major", v)

    def test_rate_type_rewritten_when_type_differs_or_unreadable(self) -> None:
        self.assertEqual(self.plan(rate_up_loan(), {"rate_type": "固定（10年）"})["values"]["rate_type"], "変動")
        self.assertEqual(self.plan(rate_up_loan(), {"rate_type": "年2.0%（契約書）"})["values"]["rate_type"], "変動")

    def test_amount_not_derivable_keeps_current(self) -> None:
        u = self.plan(rate_up_loan(bonusEnabled=True), {"annual_payment_jpy": 400_000})
        self.assertEqual(u["values"]["monthly_payment_jpy"], 25_524)
        self.assertEqual(u["values"]["annual_payment_jpy"], 400_000)
        self.assertNotIn("monthly_payment_jpy", u["changes"])

    def test_bonus_style_annual_is_kept(self) -> None:
        # 年額が月額×12 でない（ボーナス込みなど）時は年額を残す
        u = self.plan(rate_up_loan(), {"annual_payment_jpy": 400_000})
        self.assertEqual(u["values"]["annual_payment_jpy"], 400_000)

    def test_whole_float_and_int_are_the_same(self) -> None:
        u = self.plan(rate_up_loan(), {"principal_jpy": 600_000.0, "payload": {"principal": 600_000.0}})
        self.assertNotIn("principal_jpy", u["changes"])
        self.assertNotIn("principal", u["payload_changes"])
        self.assertIsInstance(u["values"]["payload"]["principal"], int)

    def test_balance_written_for_every_computable_loan(self) -> None:
        p = im.build_sync_plan(fake_payload(), fake_table(), ID_MAP, sha256="0" * 64, fetched_at=None, on=ON)
        self.assertEqual([b["table_id"] for b in p["balance_checks"]], ["fixed-a", "bbbb-2222"])
        self.assertTrue(all(b["same"] for b in p["balance_checks"]))
        self.assertEqual(p["not_computed"], [])
        self.assertEqual(p["balance_as_of"], "2030-10-01")
        self.assertEqual(p["untouched"], [{"table_id": "policy-loan-x", "reason": "asset_side（イマザンの外・資産の側）"}])

    def test_hold_list_keeps_balance(self) -> None:
        held_map = [dict(e) for e in ID_MAP]
        held_map[0]["balance_hold"] = "架空: 金利の扱いを確認中"
        table = fake_table()
        table[0]["balance_jpy"] = 123
        p = im.build_sync_plan(fake_payload(), table, held_map, sha256="0" * 64, fetched_at=None, on=ON,
                               hold_balance={"bbbb-2222"})
        self.assertEqual([n["table_id"] for n in p["not_computed"]], ["fixed-a", "bbbb-2222"])
        self.assertTrue(all(n["hold"] for n in p["not_computed"]))
        self.assertEqual(p["not_computed"][0]["reason"], "架空: 金利の扱いを確認中")
        self.assertEqual(p["balance_checks"], [])
        for u in p["updates"]:
            self.assertNotIn("balance_jpy", u["values"])
            self.assertNotIn("balance_jpy", u["changes"])
            self.assertEqual(u["values"]["payload"]["sync"]["balance"]["source"], "kurashift_kept")
        # 対応表の印は load_id_map を通しても残る
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "map.json"
            f.write_text(json.dumps({"entries": [{"table_id": "x", "imazan_id": "y", "balance_hold": True}]}), encoding="utf-8")
            self.assertEqual(im.load_id_map(f)[0]["balance_hold"], "止める一覧にある")

    def test_not_computable_goes_to_list(self) -> None:
        loan = rate_up_loan(rounding={"monthlyRate": "floor", "interest": "banker", "principal": "floor", "payment": "floor"})
        p = im.build_sync_plan({"version": 1, "loans": [loan]}, [{"id": "fixed-d", "balance_jpy": 5}],
                               [{"table_id": "fixed-d", "imazan_id": loan["id"], "scope": "imazan"}],
                               sha256="0" * 64, fetched_at=None, on=ON)
        self.assertEqual(p["not_computed"][0]["reason"], "丸め方が知らない値")
        self.assertFalse(p["not_computed"][0]["hold"])
        self.assertNotIn("balance_jpy", p["updates"][0]["values"])

    def test_snapshot_fetched_at_from_name(self) -> None:
        self.assertEqual(im.snapshot_fetched_at(Path("20300105T010203Z_abc.json")), "2030-01-05T01:02:03Z")
        self.assertIsNone(im.snapshot_fetched_at(Path("copy.json")))


def base_loan(**extra) -> dict:
    """架空: 120万円・120回・元利均等・年2.4%・毎月10日。全部の欄を画面の形で持つ。"""
    loan = {
        "id": "eeee-5555", "name": "架空ローンE", "principal": 1_200_000, "startDate": "2030-01-10",
        "firstPaymentDate": "2030-02-10", "paymentDay": 10, "totalPayments": 120, "repaymentType": "equal_payment",
        "rateType": "variable", "ratePeriods": [{"effectiveFrom": "2030-02-10", "annualRatePercent": 2.4}],
        "rounding": {"monthlyRate": "floor", "interest": "floor", "principal": "floor", "payment": "floor"},
        "dayCountBasis": 365, "holidayShift": "none", "paymentRecalcRule": "none",
        "accrueInterestToFirstPayment": False, "roundPrincipalSeparately": False, "standardMonthlyPayment": 0,
        "bonusEnabled": False, "bonusMonths": [6, 12], "bonusPeriods": [{"effectiveFrom": "", "amount": 0}],
        "bonusPaymentAmount": 0, "actualPayments": [],
    }
    loan.update(extra)
    return loan


class ScheduleTest(unittest.TestCase):
    """画面と同じ返済予定表の決まり（架空の数字で、決まりの形だけを見る）。"""

    def test_plain_annuity_and_balance_on_date(self) -> None:
        rows = im.imazan_schedule(base_loan())
        self.assertEqual(rows[0]["payment"], im._annuity(1_200_000, 2.4, 120))
        self.assertEqual(rows[-1]["balance"], 0)
        self.assertEqual(len(rows), 120)
        bal = im.computed_balance(base_loan(), date(2030, 4, 9))
        self.assertEqual((bal["last_payment_number"], bal["balance"]), (2, rows[1]["balance"]))
        # 最初の回より前は元金のまま
        self.assertEqual(im.computed_balance(base_loan(), date(2030, 2, 9))["balance"], 1_200_000)

    def rate_up(self, rule: str) -> list:
        return im.imazan_schedule(base_loan(paymentRecalcRule=rule, ratePeriods=[
            {"effectiveFrom": "2030-02-10", "annualRatePercent": 2.4},
            {"effectiveFrom": "2031-02-10", "annualRatePercent": 12.0},
        ]))

    def test_none_recalculates_at_every_rate_change(self) -> None:
        rows = self.rate_up("none")
        self.assertEqual(rows[11]["payment"], rows[0]["payment"])
        self.assertEqual(rows[12]["payment"], im._annuity(rows[11]["balance"], 12.0, 108))

    def test_five_year_keeps_amount_until_61st(self) -> None:
        rows = self.rate_up("five_year")
        first = rows[0]["payment"]
        self.assertTrue(all(r["base_payment"] == first for r in rows[:60]))
        self.assertEqual(rows[12]["principal"], first - rows[12]["interest"])  # 額は同じ・元金が減る
        self.assertNotEqual(rows[60]["payment"], first)  # 61回目で計算し直す

    def test_125_percent_cap(self) -> None:
        cap = self.rate_up("one_twenty_five")
        self.assertEqual(cap[12]["payment"], round(cap[11]["payment"] * 1.25))
        both = self.rate_up("both")
        self.assertEqual(both[12]["payment"], both[0]["payment"])
        self.assertLessEqual(both[60]["payment"], int(both[59]["payment"] * 1.25 + 0.5))

    def test_bonus_adds_principal_in_bonus_months(self) -> None:
        rows = im.imazan_schedule(base_loan(bonusEnabled=True, bonusMonths=[6, 12],
                                            bonusPeriods=[{"effectiveFrom": "2030-02-10", "amount": 50_000}]))
        june = next(r for r in rows if r["date"] == "2030-06-10")
        may = next(r for r in rows if r["date"] == "2030-05-10")
        self.assertTrue(june["includes_bonus"])
        self.assertEqual(june["payment"] - june["base_payment"], 50_000)
        self.assertEqual(june["principal"], june["base_payment"] - june["interest"] + 50_000)
        self.assertFalse(may["includes_bonus"])

    def test_holiday_shift_moves_payment_date(self) -> None:
        # 2030-03-10 は日曜。next_business なら 11日（月）
        rows = im.imazan_schedule(base_loan(holidayShift="next_business"))
        self.assertEqual(rows[1]["date"], "2030-03-11")
        self.assertEqual(rows[1]["nominal_date"], "2030-03-10")
        self.assertEqual(im.imazan_schedule(base_loan())[1]["date"], "2030-03-10")

    def test_first_interest_by_days_raises_payment_not_principal(self) -> None:
        plain = im.imazan_schedule(base_loan(standardMonthlyPayment=11_000))
        accr = im.imazan_schedule(base_loan(standardMonthlyPayment=11_000, startDate="2029-12-01",
                                            accrueInterestToFirstPayment=True))
        self.assertGreater(accr[0]["interest"], plain[0]["interest"])
        self.assertEqual(accr[0]["principal"], plain[0]["principal"])
        self.assertEqual(accr[0]["payment"] - plain[0]["payment"], accr[0]["interest"] - plain[0]["interest"])

    def test_equal_principal(self) -> None:
        rows = im.imazan_schedule(base_loan(repaymentType="equal_principal"))
        self.assertEqual(rows[0]["principal"], 10_000)
        self.assertEqual(rows[-1]["balance"], 0)

    def test_missing_fields_use_screen_defaults(self) -> None:
        loan = {k: v for k, v in base_loan().items() if k not in ("rounding", "dayCountBasis", "holidayShift", "bonusPeriods")}
        self.assertEqual(im.imazan_schedule(loan)[0]["payment"], im.imazan_schedule(base_loan())[0]["payment"])


if __name__ == "__main__":
    unittest.main()
