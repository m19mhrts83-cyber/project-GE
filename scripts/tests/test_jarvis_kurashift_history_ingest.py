"""jarvis_kurashift_history_ingest の単体テスト。

架空の CSV / 空の .numbers 相当ファイルだけを使う（numbers-parser がある Python なら、
作り物の .numbers を1つ書いて読む）。Supabase・Numbers.app・ネットワークには触れない（sb_client と osascript は呼ばれたら失敗させる）。
"""
import csv
import importlib.util
import io
import json
import re
import sys
import tempfile
import unicodedata
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kurashift_history_ingest as hi  # noqa: E402
import numbers_file_read as nf  # noqa: E402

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
        reader = SimpleNamespace(extract_plan=lambda *_a: plan, list_sheets=lambda _p: [])
        out = hi.extract_structured_budget(client, version, [2025, 2026, 2027], reader)
        self.assertEqual((out["monthly_year"], out["annual_only_years"], out["years_without_plan"], out["errors"]),
                         (2026, [2025], [2027], []))
        self.assertEqual(saved["kurashift_lifeplan_budget_rows"][0]["plan_year"], 2026)

    def test_structured_budget_keeps_expense_rows_when_income_is_rejected(self):
        """series の制約が古い DB では収入が入らない。支出の行は残し、理由を返す"""
        plan = hi.extract_plan.__globals__["PlanExtract"](
            monthly_year=2027,
            records=[{"year": 2027, "month": 1, "numbers_category": "x", "category_key": "y", "amount_yen": 3}])
        cash = [{"year": 2027, "month": 1, "numbers_category": n, "category_key": n, "amount_yen": 1, "series": s}
                for n, s in (("不動産", "plan"), ("収入", "plan_income"))]
        written = []

        class Table:
            def delete(self):
                return self

            def eq(self, *_a):
                return self

            def insert(self, rows):
                if any(r["series"] == "plan_income" for r in rows):
                    raise RuntimeError("series_check")
                written.extend(rows)
                return self

            def execute(self):
                return SimpleNamespace(data=[])

        client = SimpleNamespace(table=lambda _n: Table())
        reader = SimpleNamespace(extract_plan=lambda *_a: plan)
        with patch.object(hi, "extract_cashflow", return_value=cash):
            out = hi.extract_structured_budget(client, {"id": "v1", "source_path": "x.numbers"}, [2027], reader)
        self.assertEqual([r["numbers_category"] for r in written], ["x", "不動産"])
        self.assertEqual(out["budget_rows"], 2)
        self.assertIn("plan_income", out["errors"][0])

    def test_structured_budget_keeps_old_rows_when_unreadable(self):
        with patch.object(hi, "extract_plan", side_effect=ValueError("列が無い")), self.assertRaises(ValueError):
            hi.extract_structured_budget(
                no_network, {"id": "v1", "source_path": "x.numbers"}, [2026], hi.make_reader("app"))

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

    def finance_db(self):
        """年ごとの行を持つ架空の DB。消した source_id と書いた年を見る"""
        log = {"deleted": [], "years": set()}

        class Query:
            def __init__(self, table):
                self.table, self.op, self.data = table, None, []

            def upsert(self, row, **_kw):
                if "source_key" in row:
                    log["years"].add(row["fiscal_year"])
                    self.data = [{"id": row["source_key"]}]
                return self

            def insert(self, rows):
                log["years"].update(r["fiscal_year"] for r in rows)
                return self

            def delete(self):
                self.op = "delete"
                return self

            def eq(self, col, value):
                if self.op == "delete":
                    log["deleted"].append((self.table, col, value))
                return self

            def __getattr__(self, _name):
                return lambda *_a, **_kw: self

        return SimpleNamespace(table=Query), log

    def add_year(self, tax, year):
        write_csv(tax / f"{year}年度" / f"Zaim.{year}年度.csv", ZAIM_HEADER, [
            [f"{year}-02-01", "payment", "α.食費", "", "財布", "", "", "", "JPY", "0", "50", "", ""]])

    def run_finance_on(self, tax, **kw):
        db, log = self.finance_db()
        with patch.object(hi, "TAX_DIR", tax), patch.object(hi, "sb_client", return_value=db), \
                patch.object(hi, "load_entity_map", return_value={}), redirect_stdout(io.StringIO()):
            out = hi.run_finance(dry_run=False, push_metrics=False, **kw)
        return out, log

    def test_run_finance_year_touches_only_that_year(self):
        tax = self.make_tax_dir()
        self.add_year(tax, 2022)
        out, log = self.run_finance_on(tax, only_years=[2024])
        self.assertEqual((out["years"], log["years"]), ([2024], {2024}))
        self.assertEqual(log["deleted"], [
            ("kurashift_finance_transactions", "source_id", "zaim_raw_2024"),
            ("kurashift_finance_category_year", "source_id", "zaim_summary_2024")])

    def test_run_finance_default_is_all_years(self):
        tax = self.make_tax_dir()
        self.add_year(tax, 2022)
        out, log = self.run_finance_on(tax)
        self.assertEqual(out["years"], [2022, 2023, 2024])
        self.assertIn(("kurashift_finance_transactions", "source_id", "zaim_raw_2022"), log["deleted"])
        self.assertIn(("kurashift_finance_transactions", "source_id", "zaim_raw_2024"), log["deleted"])

    def test_run_finance_year_without_csv_stops_before_db(self):
        tax = self.make_tax_dir()
        # setUp の sb_client は、呼ばれたら失敗する
        for year in (2023, 2031):
            with patch.object(hi, "TAX_DIR", tax), self.assertRaises(SystemExit) as e:
                hi.run_finance(dry_run=False, push_metrics=False, only_years=[2024, year])
            self.assertIn(str(year), str(e.exception))

    def test_parse_years(self):
        self.assertEqual(hi.parse_years("2026"), [2026])
        self.assertEqual(hi.parse_years("2026, 2025,2026"), [2025, 2026])
        for bad in ("", "26", "2026年", "2025-2026"):
            with self.assertRaises(hi.argparse.ArgumentTypeError):
                hi.parse_years(bad)

    def test_main_year_goes_to_the_right_mode(self):
        with patch.object(hi, "STATE", self.root / "state"), redirect_stdout(io.StringIO()), \
                patch("sys.stderr", io.StringIO()), \
                patch.object(hi, "run_finance", return_value={}) as fin, \
                patch.object(hi, "run_category_from_txns", return_value={}) as cat:
            hi.main(["--finance", "--year", "2026", "--dry-run"])
            self.assertEqual(fin.call_args.kwargs["only_years"], [2026])
            hi.main(["--finance", "--dry-run"])
            self.assertIsNone(fin.call_args.kwargs["only_years"])
            # 前は --years の省略形として通っていた
            hi.main(["--category-from-txns", "--year", "2022,2023", "--dry-run"])
            self.assertEqual(cat.call_args.args[0], [2022, 2023])
            with self.assertRaises(SystemExit):
                hi.main(["--lifeplan", "--year", "2026"])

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

    def test_discover_skips_copies_but_keeps_canonical(self):
        lp = self.make_lifeplan_dir()
        names = ["270101_plan（写し）.numbers", "270102_plan Copy.numbers",
                 unicodedata.normalize("NFD", "260621_plan_入力前バックアップ.numbers"), "270103_plan_仮.numbers"]
        for n in names:
            (lp / n).write_bytes(b"x" * 2048)

        def found(*args, canonical=""):
            with patch.object(hi, "LIFEPLAN_DIR", lp), redirect_stdout(io.StringIO()), \
                    patch.object(hi, "playbook", return_value={"numbers": {"canonical_path": str(canonical)}}):
                return [p.name for p in hi.discover_numbers_files(*args)]

        base = ["240101_plan.numbers", "260621_plan.numbers"]
        self.assertEqual(found(), [*base, names[3]])
        self.assertEqual(found((*hi.COPY_MARKS, "仮")), base)
        self.assertEqual(len(found(())), 6)
        self.assertIn(names[0], found(canonical=lp / names[0]))

    def run_lifeplan_on(self, lp, load, db_versions):
        written = []

        class Query:
            def __init__(self, table):
                self.table, self.data = table, db_versions

            def upsert(self, rows, **_kw):
                written.extend(r["version_key"] for r in rows if "version_key" in r)
                return self

            def __getattr__(self, _name):
                return lambda *_a, **_kw: self

        with patch.object(hi, "LIFEPLAN_DIR", lp), patch.object(hi, "playbook", return_value={}), \
                patch.object(hi, "sb_client", return_value=SimpleNamespace(table=Query)), \
                patch.object(nf, "require_available"), patch.object(nf, "load", load), \
                patch.object(hi, "extract_one_version",
                             side_effect=lambda _sb, v, _r, **_kw: {"version_key": v["version_key"]}), \
                redirect_stdout(io.StringIO()):
            return hi.run_lifeplan(dry_run=False, extract=True, dump_sheet=False), written

    def test_run_lifeplan_leaves_unreadable_and_missing_versions(self):
        lp = self.make_lifeplan_dir()

        def load(path):
            if path.name.startswith("240101"):
                raise nf.UnreadableNumbers("古い形式")

        db = [{"version_key": k, "source_filename": k} for k in ("180101", "240101", "260621")]
        out, written = self.run_lifeplan_on(lp, load, db)
        self.assertEqual(written, ["260621"])
        self.assertEqual([e["version_key"] for e in out["extracts"]], ["260621"])
        self.assertEqual(out["unreadable"], {"240101_plan.numbers": "古い形式"})

    def test_run_lifeplan_stops_when_canonical_unreadable(self):
        lp = self.make_lifeplan_dir()
        canonical = lp / "260621_plan.numbers"
        with patch.object(hi, "LIFEPLAN_DIR", lp), redirect_stdout(io.StringIO()), \
                patch.object(hi, "playbook", return_value={"numbers": {"canonical_path": str(canonical)}}), \
                patch.object(nf, "require_available"), \
                patch.object(nf, "load", side_effect=nf.UnreadableNumbers("壊れている")), \
                self.assertRaises(SystemExit):
            hi.run_lifeplan(dry_run=False, extract=True, dump_sheet=False)

    def test_file_reader_without_parser_stops_before_db(self):
        lp = self.make_lifeplan_dir()
        with patch.object(hi, "LIFEPLAN_DIR", lp), patch.object(hi, "playbook", return_value={}), \
                patch.dict("os.environ", {"KURASHIFT_NUMBERS_PYTHON": str(self.root / "no-python")}), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as e:
            hi.run_lifeplan(dry_run=False, extract=True, dump_sheet=False)
        self.assertIn("numbers-parser", str(e.exception))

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


MONTHLY = [10 * m for m in range(1, 13)]  # 合計 780


class NumbersFileReadTest(unittest.TestCase):
    """作り物の表。見出しは 費目・年計2列・月別12列"""

    HEAD = [None, "費目", "年計画金額B’25\n見本", "年計画金額B’26"] + [datetime(2019, m, 1) for m in range(1, 13)]
    ROWS = [[None, "見本A", 120, 780, *MONTHLY], [None, "見本B", 13, None, *[None] * 12]]

    def doc(self):
        cells = [[nf._plain(v) for v in row] for row in (self.HEAD, *self.ROWS)]
        return {"sheets": [{"name": "S", "tables": [{"name": "T", "cells": cells}]}]}

    def check_plan(self, plan):
        self.assertEqual((plan.monthly_year, plan.annual_only_years, plan.missing_years, plan.mismatched),
                         (2026, [2025], [2027], []))
        got = {}
        for r in plan.records:
            got.setdefault((r["year"], r["category_key"]), []).append(r["amount_yen"])
        self.assertEqual(got, {(2025, "a"): [10] * 12, (2025, "b"): [2] + [1] * 11, (2026, "a"): MONTHLY})

    def test_extract_plan(self):
        with patch.object(nf, "load", return_value=self.doc()):
            self.check_plan(nf.extract_plan(Path("x"), "S", "T", [2025, 2026, 2027], {"見本A": "a", "見本B": "b"}, []))
            with self.assertRaises(RuntimeError):
                nf.list_tables(Path("x"), "無い")
            dump = nf.dump_table(Path("x"), "S", "T", max_cols=5, max_rows=2)
        self.assertEqual((dump["row_count"], dump["col_count"]), (2, 5))
        self.assertEqual(dump["grid"][0]["cells"],
                         ["", "費目", "年計画金額B’25 見本", "年計画金額B’26", "2019年1月1日 火曜日 0:00:00"])
        self.assertEqual(dump["grid"][1], {"r": 2, "cells": ["", "見本A", "120.0", "780.0", "10.0"]})

    def test_merged_cells_take_top_left(self):
        class Table:
            name, num_rows, num_cols, merge_ranges = "T", 2, 3, ["A1:B2"]

            def cell(self, r, c):
                return SimpleNamespace(value={(0, 0): "見本", (1, 2): 5.0}.get((r, c)))

        self.assertEqual(nf.table_to_plain(Table())["cells"], [["見本", "見本", None], ["見本", "見本", 5.0]])
        self.assertEqual(nf._range_bounds("AA10:AB12"), (9, 26, 11, 27))

    def test_cell_text(self):
        self.assertEqual([nf.cell_text(v) for v in (None, True, 1234567, 0.5, "a\u2028b\nc")],
                         ["", "true", "1234567.0", "0.5", "a b c"])

    def test_old_parser_is_refused(self):
        self.assertEqual([nf.version_ok(v) for v in ("4.16.3\n", "4.23.2\n", "5.0", "", "x.y")],
                         [False, True, True, False, False])

    def test_load_reports_reason(self):
        with tempfile.NamedTemporaryFile(suffix=".numbers") as f:
            bad = SimpleNamespace(returncode=4, stdout="", stderr="warn\nUnsupportedError: 古い形式")
            with patch.object(nf.subprocess, "run", return_value=bad), \
                    self.assertRaisesRegex(nf.UnreadableNumbers, "古い形式"):
                nf.load(Path(f.name))

    @unittest.skipUnless(importlib.util.find_spec("numbers_parser"), "numbers-parser が無い")
    def test_real_file_round_trip(self):
        from numbers_parser import Document
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "260101_見本.numbers"
            doc = Document(sheet_name="S", table_name="T", num_rows=3, num_cols=16)
            for r, row in enumerate((self.HEAD, *self.ROWS)):
                for c, v in enumerate(row):
                    if v is not None:
                        doc.sheets[0].tables[0].write(r, c, v)
            other = doc.sheets[0].add_table("結合", num_rows=3, num_cols=3)
            other.write(0, 0, "見本")
            other.merge_cells("A1:B2")
            doc.save(path)
            before = path.read_bytes()
            with patch.dict("os.environ", {"KURASHIFT_NUMBERS_PYTHON": sys.executable}):
                nf.require_available()
                self.assertEqual((nf.list_sheets(path), nf.list_tables(path, "S")), (["S"], ["T", "結合"]))
                merged = [g["cells"][:2] for g in nf.dump_table(path, "S", "結合")["grid"]]
                self.assertEqual(merged, [["見本", "見本"], ["見本", "見本"], ["", ""]])
                self.check_plan(nf.extract_plan(path, "S", "T", [2025, 2026, 2027], {"見本A": "a", "見本B": "b"}, []))
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
