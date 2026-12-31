"""jarvis_kurashift_history_ingest の単体テスト。

架空の CSV / 空の .numbers 相当ファイルだけを使う。Supabase・Numbers.app・
ネットワークには触れない（sb_client と osascript は呼ばれたら失敗させる）。
"""
import csv
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kurashift_history_ingest as hi  # noqa: E402

SCRIPT = Path(hi.__file__)


def no_network(*_a, **_k):
    raise AssertionError("Supabase に接続しようとした")


def no_osascript(*_a, **_k):
    raise AssertionError("外部コマンドを呼ぼうとした")


ZAIM_HEADER = ["日付", "方法", "カテゴリ", "カテゴリの内訳", "支払元", "入金先", "品目", "メモ",
               "通貨", "収入", "支出", "残高", "集計の設定"]


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


class ConfigTest(unittest.TestCase):
    def test_env_path_uses_env_then_default(self):
        self.assertEqual(hi.env_path("X", "/tmp/a", {"X": "/tmp/b"}), Path("/tmp/b"))
        self.assertEqual(hi.env_path("X", "/tmp/a", {"X": "  "}), Path("/tmp/a"))
        self.assertEqual(hi.env_path("X", "/tmp/a", {}), Path("/tmp/a"))
        self.assertEqual(hi.env_path("X", "~/q", {}), Path.home() / "q")

    def test_defaults_are_home_relative(self):
        self.assertTrue(hi.DEFAULT_LIFEPLAN_DIR.startswith("~/"))
        self.assertTrue(hi.DEFAULT_TAX_DIR.startswith("~/"))
        self.assertTrue(hi.DEFAULT_PY.startswith("~/"))

    def test_tax_dir_default_matches_finance_metrics(self):
        text = (SCRIPT.parent / "jarvis_finance_metrics.py").read_text(encoding="utf-8")
        self.assertIn(hi.DEFAULT_TAX_DIR, text)

    def test_resolve_python_falls_back(self):
        self.assertEqual(hi.resolve_python({"KURASHIFT_PYTHON": "/nonexistent/py"}), Path(sys.executable))
        self.assertEqual(hi.resolve_python({"KURASHIFT_PYTHON": sys.executable}), Path(sys.executable))

    def test_script_has_no_home_absolute_path(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"/(?:Users|home)/[^/\s\"']+", text))


class ParseTest(unittest.TestCase):
    def test_parse_as_of(self):
        self.assertEqual(hi.parse_as_of_from_name("260621_plan.numbers"), date(2026, 6, 21))
        self.assertEqual(hi.parse_as_of_from_name("plan_20240105.numbers"), date(2024, 1, 5))
        self.assertEqual(hi.parse_as_of_from_name("990101.numbers"), date(1999, 1, 1))
        self.assertIsNone(hi.parse_as_of_from_name("plan_旧.numbers"))
        self.assertIsNone(hi.parse_as_of_from_name("261399.numbers"))

    def test_version_key(self):
        self.assertEqual(hi.version_key_from_path(Path("260621_plan.numbers")), "260621")
        self.assertEqual(hi.version_key_from_path(Path("a b/c.numbers")), "c")
        self.assertEqual(hi.version_key_from_path(Path("plan 旧版.numbers")), "plan_旧版")

    def test_yen_num(self):
        self.assertEqual(hi.yen_num("1,234円"), 1234.0)
        self.assertEqual(hi.yen_num(None), 0.0)
        self.assertEqual(hi.yen_num(""), 0.0)
        self.assertEqual(hi.yen_num("abc"), 0.0)

    def test_classify_abg(self):
        self.assertEqual(hi.classify_abg("α.食費"), "alpha")
        self.assertEqual(hi.classify_abg("β.住居"), "beta")
        self.assertEqual(hi.classify_abg("γ.投資"), "gamma")
        self.assertEqual(hi.classify_abg("δ.物件"), "delta_re")
        self.assertEqual(hi.classify_abg("不動産収入"), "delta_re")
        self.assertEqual(hi.classify_abg("0.給与"), "income")
        self.assertEqual(hi.classify_abg("雑費"), "other")


class ClassifyTxnTest(unittest.TestCase):
    CFG = {
        "exclude_methods": ["transfer"],
        "category_rules": [{"match": "家賃収入", "entity": "corp", "kind": "rent_income"}],
        "account_rules": [{"match": "法人口座", "entity": "corp"}],
        "defaults": {"income_kind": "other_income", "expense_kind": "other_expense"},
    }

    def test_rules(self):
        c = self.CFG
        self.assertEqual(hi.classify_txn({"方法": "transfer"}, c), ("skip", "transfer"))
        self.assertEqual(hi.classify_txn({"方法": "payment", "集計の設定": "集計に含めない"}, c),
                         ("skip", "aggregation_exclude"))
        self.assertEqual(hi.classify_txn({"方法": "income", "カテゴリ": "家賃収入"}, c), ("corp", "rent_income"))
        self.assertEqual(hi.classify_txn({"方法": "payment", "支払元": "法人口座"}, c), ("corp", "other_expense"))
        self.assertEqual(hi.classify_txn({"方法": "payment", "メモ": "修繕"}, c), ("personal", "repair"))
        self.assertEqual(hi.classify_txn({"方法": "income", "カテゴリ": "家賃"}, c), ("personal", "rent_income"))
        self.assertEqual(hi.classify_txn({"方法": "income"}, c), ("personal", "other_income"))


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for target, fake in (("sb_client", no_network),):
            p = patch.object(hi, target, fake)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(hi.subprocess, "run", no_osascript)
        p.start()
        self.addCleanup(p.stop)

    def make_tax_dir(self):
        tax = self.root / "tax"
        write_csv(tax / "2024年度" / "Zaim.2024年度.csv", ZAIM_HEADER, [
            ["2024-01-05", "payment", "α.食費", "", "財布", "", "", "", "JPY", "0", "1,000", "", ""],
            ["2024-01-06", "income", "0.給与", "", "", "口座", "", "", "JPY", "200000", "0", "", ""],
            ["bad", "transfer", "", "", "", "", "", "", "JPY", "0", "0", "", ""],
        ])
        write_csv(tax / "2024年度" / "Zaim_ライフプラン_サマリー_2024年度.csv",
                  ["カテゴリ", "収入（円）", "支出（円）", "収支（収入－支出）（円）"],
                  [["α.食費", "0", "1,000", ""], ["", "1", "1", "0"], ["0.給与", "200,000", "0", "200,000"]])
        (tax / "2023年度").mkdir()
        write_csv(tax / "2023年度" / "Zaim_その他サマリー.csv", ["カテゴリ"], [["x"]])
        (tax / "メモ").mkdir()
        return tax

    def test_ingest_raw_dry_run_counts_only(self):
        tax = self.make_tax_dir()
        with patch.object(hi, "load_entity_map", return_value={}):
            out = hi.ingest_zaim_raw(None, 2024, tax / "2024年度" / "Zaim.2024年度.csv",
                                     dry_run=True, push_metrics=True)
        self.assertEqual(out["rows"], 3)
        self.assertTrue(out["dry_run"])
        self.assertNotIn("inserted", out)

    def test_ingest_raw_keeps_transfer_and_adjustment(self):
        path = self.root / "z.csv"
        write_csv(path, ["日付", "方法", "支払元", "入金先", "収入", "支出", "振替", "残高調整"], [
            ["2024-01-05", "transfer", "見本銀行A", "見本銀行B", "0", "0", "12,000", "0"],
            ["2024-01-06", "balance", "-", "見本銀行B", "0", "0", "0", "-300"],
        ])
        calls = []

        class Query:
            data = [{"id": "s1"}]

            def __getattr__(self, name):
                def call(*args, **_kw):
                    calls.append((name, args))
                    return self
                return call

        class Client:
            def table(self, _name):
                return Query()

        with patch.object(hi, "load_entity_map", return_value={}):
            hi.ingest_zaim_raw(Client(), 2024, path, dry_run=False, push_metrics=False)
        rows = next(a[0] for n, a in calls if n == "insert")
        self.assertEqual([r["transfer_jpy"] for r in rows], [12000, None])
        self.assertEqual([r["adjustment_jpy"] for r in rows], [None, -300])
        names = [n for n, _ in calls]
        self.assertLess(names.index("select"), names.index("delete"))

    def test_ingest_raw_stops_before_delete_without_columns(self):
        tax = self.make_tax_dir()
        deleted = []

        class Query:
            def __getattr__(self, name):
                def call(*_a, **_kw):
                    if name == "delete":
                        deleted.append(1)
                    if name == "execute":
                        raise RuntimeError("no column")
                    return self
                return call

        class Client:
            def table(self, _name):
                return Query()

        with patch.object(hi, "load_entity_map", return_value={}), self.assertRaises(SystemExit):
            hi.ingest_zaim_raw(Client(), 2024, tax / "2024年度" / "Zaim.2024年度.csv",
                               dry_run=False, push_metrics=False)
        self.assertEqual(deleted, [])

    def meta_client(self, value):
        """sync_meta だけの架空の表。upsert された行を writes に残す"""
        writes = []

        class Query:
            data = [{"value": value}]

            def upsert(self, row, **_kw):
                writes.append(row)
                return self

            def __getattr__(self, name):
                if name == "execute" and isinstance(value, Exception):
                    raise value
                return lambda *_a, **_kw: self

        class Client:
            def table(self, _name):
                return Query()

        return Client(), writes

    def test_mark_finance_ingested_keeps_monthly_result(self):
        at = datetime(2030, 1, 27, 0, 30, tzinfo=timezone(timedelta(hours=9)))
        client, writes = self.meta_client('{"at": "2030-01-10", "ok": true, "cycle_month": "2030-01"}')
        hi.mark_finance_ingested(client, 2030, at)
        self.assertEqual(json.loads(writes[0]["value"]), {
            "at": "2030-01-10", "ok": True, "cycle_month": "2030-01", "finance_at": "2030-01-27T00:30:00+09:00"})

    def test_mark_finance_ingested_skips_past_year_and_unreadable(self):
        at = datetime(2030, 1, 27, tzinfo=timezone.utc)
        client, writes = self.meta_client("{}")
        hi.mark_finance_ingested(client, 2029, at)
        broken, broken_writes = self.meta_client("not json")
        hi.mark_finance_ingested(broken, 2030, at)
        self.assertEqual((writes, broken_writes), ([], []))

    def test_ingest_raw_marks_only_after_insert(self):
        tax = self.make_tax_dir()
        client, _ = self.meta_client("{}")
        path = tax / "2024年度" / "Zaim.2024年度.csv"
        with patch.object(hi, "load_entity_map", return_value={}), patch.object(hi, "mark_finance_ingested") as mark:
            hi.ingest_zaim_raw(None, 2024, path, dry_run=True, push_metrics=False)
            mark.assert_not_called()
            with patch.object(client.table("x").__class__, "data", [{"id": "s1"}]):
                hi.ingest_zaim_raw(client, 2024, path, dry_run=False, push_metrics=False)
            mark.assert_called_once()

    def test_monthly_refresh_carries_finance_at(self):
        import jarvis_mq_monthly_refresh as mr
        client, writes = self.meta_client('{"finance_at": "2030-01-27T00:30:00+09:00", "ok": false}')
        with patch.object(mr, "sb_client", return_value=client):
            mr.push_sync_meta({"ok": True})
        self.assertEqual(writes[0]["value"], {"ok": True, "finance_at": "2030-01-27T00:30:00+09:00"})

    def test_ingest_summary_dry_run(self):
        tax = self.make_tax_dir()
        out = hi.ingest_zaim_summary(None, 2024, tax / "2024年度" / "Zaim_ライフプラン_サマリー_2024年度.csv",
                                     dry_run=True)
        self.assertEqual(out["categories"], 2)

    def capture_client(self):
        """insert・upsert された行を表ごとに残す架空の DB"""
        saved = {}

        class Query:
            data = [{"id": "s1"}]

            def __init__(self, table):
                self.table = table

            def __getattr__(self, name):
                def call(*args, **_kw):
                    if name in ("insert", "upsert"):
                        saved.setdefault(self.table, []).extend(args[0] if isinstance(args[0], list) else [args[0]])
                    return self
                return call

        class Client:
            def table(self, name):
                return Query(name)

        return Client(), saved

    def test_ingest_summary_uses_marks_and_skips_total(self):
        d = self.root / "2024年度"
        write_csv(d / "Zaim.2024年度.csv", ZAIM_HEADER, [
            ["2024-01-05", "payment", "γ.6.2C 自己投資", "", "財布", "", "", "", "JPY", "0", "10", "", ""],
            ["2024-01-06", "payment", "α.13.1F.生命保険", "", "財布", "", "", "", "JPY", "0", "20", "", ""],
        ])
        path = d / "Zaim_ライフプラン_サマリー_2024年度.csv"
        write_csv(path, ["カテゴリ", "収入（円）", "支出（円）"],
                  [["6.2C 自己投資", "0", "10"], ["13.1F.生命保険", "0", "20"], [], ["合計", "0", "30"]])
        client, saved = self.capture_client()
        out = hi.ingest_zaim_summary(client, 2024, path, dry_run=False)
        self.assertEqual(out["marks_from"], "raw")
        self.assertEqual({r["category"]: r["abg"] for r in saved["kurashift_finance_category_year"]},
                         {"6.2C 自己投資": "gamma", "13.1F.生命保険": "alpha"})
        self.assertTrue(saved["kurashift_finance_sources"][0]["metadata"]["raw_file_mtime"])

    def test_structured_budget_records_years(self):
        plan = hi.extract_plan.__globals__["PlanExtract"](
            monthly_year=2026,
            records=[{"year": 2026, "month": 1, "numbers_category": "x", "category_key": "y", "amount_yen": 3}],
            annual_only_years=[2025], missing_years=[2027])
        client, saved = self.capture_client()
        version = {"id": "v1", "source_path": "x.numbers"}
        with patch.object(hi, "extract_plan", return_value=plan):
            out = hi.extract_structured_budget(client, version, [2025, 2026, 2027])
        self.assertEqual((out["monthly_year"], out["annual_only_years"], out["years_without_plan"], out["errors"]),
                         (2026, [2025], [2027], []))
        self.assertEqual(saved["kurashift_lifeplan_budget_rows"][0]["plan_year"], 2026)

    def test_structured_budget_keeps_old_rows_when_unreadable(self):
        with patch.object(hi, "extract_plan", side_effect=ValueError("列が無い")), self.assertRaises(ValueError):
            hi.extract_structured_budget(no_network, {"id": "v1", "source_path": "x.numbers"}, [2026])

    def test_find_summary_csv(self):
        tax = self.make_tax_dir()
        with patch.object(hi, "TAX_DIR", tax):
            self.assertEqual(hi.find_summary_csv(2024).name, "Zaim_ライフプラン_サマリー_2024年度.csv")
            self.assertEqual(hi.find_summary_csv(2023).name, "Zaim_その他サマリー.csv")
            self.assertIsNone(hi.find_summary_csv(2022))

    def test_run_finance_dry_run(self):
        tax = self.make_tax_dir()
        with patch.object(hi, "TAX_DIR", tax):
            out = hi.run_finance(dry_run=True, push_metrics=False)
        self.assertEqual(out["years"], [2023, 2024])
        self.assertIn({"year": 2024, "raw_rows": 3}, out["results"])

    def make_lifeplan_dir(self):
        lp = self.root / "lp"
        (lp / "old").mkdir(parents=True)
        (lp / "260621_plan.numbers").write_bytes(b"x" * 2048)
        (lp / "old" / "240101_plan.numbers").write_bytes(b"x" * 2048)
        (lp / "tiny.numbers").write_bytes(b"x")
        return lp

    def test_discover_numbers_files_sorted_and_skips_tiny(self):
        lp = self.make_lifeplan_dir()
        with patch.object(hi, "LIFEPLAN_DIR", lp), redirect_stdout(io.StringIO()):
            files = hi.discover_numbers_files()
        self.assertEqual([p.name for p in files], ["240101_plan.numbers", "260621_plan.numbers"])

    def test_register_versions_dry_run(self):
        lp = self.make_lifeplan_dir()
        canonical = lp / "260621_plan.numbers"
        with patch.object(hi, "LIFEPLAN_DIR", lp), redirect_stdout(io.StringIO()), \
                patch.object(hi, "playbook", return_value={"numbers": {"canonical_path": str(canonical)}}):
            rows = hi.register_versions(None, hi.discover_numbers_files(), dry_run=True)
        self.assertEqual([r["version_key"] for r in rows], ["240101", "260621"])
        self.assertEqual([r["is_canonical"] for r in rows], [False, True])

    def test_register_versions_without_canonical_uses_key(self):
        lp = self.make_lifeplan_dir()
        with patch.object(hi, "LIFEPLAN_DIR", lp), redirect_stdout(io.StringIO()), \
                patch.object(hi, "playbook", return_value={}):
            rows = hi.register_versions(None, hi.discover_numbers_files(), dry_run=True)
        self.assertEqual([r["is_canonical"] for r in rows], [False, True])

    def test_main_dry_run_writes_report_only(self):
        tax = self.make_tax_dir()
        lp = self.make_lifeplan_dir()
        state = self.root / "state"
        buf = io.StringIO()
        with patch.object(hi, "TAX_DIR", tax), patch.object(hi, "LIFEPLAN_DIR", lp), \
                patch.object(hi, "STATE", state), redirect_stdout(buf):
            rc = hi.main(["--all", "--extract", "--dry-run"])
        self.assertEqual(rc, 0)
        reports = list(state.glob("ingest_*.json"))
        self.assertEqual(len(reports), 1)
        data = json.loads(reports[0].read_text(encoding="utf-8"))
        self.assertTrue(data["lifeplan"]["dry_run"])
        self.assertEqual(len(data["lifeplan"]["files"]), 2)

    def test_main_requires_mode(self):
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), \
                patch("sys.stderr", io.StringIO()):
            hi.main([])


if __name__ == "__main__":
    unittest.main()
