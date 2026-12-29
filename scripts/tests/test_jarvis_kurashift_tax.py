"""KURASHIFT の申告: 設定・置き場・弥生 CSV・証憑・KPI（ネット・本物の設定・DB なし）。値はすべて架空。

設定の読み先は架空の辞書、DB は記憶するだけの偽物、Gmail も偽物に差し替える。
"""
from __future__ import annotations

import base64
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_tax as tax  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SECRET = "example-service-role"
SENDER = "tax@example.com"


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.row = db, table, {}, "select", None

    def select(self, *_a):
        return self

    def limit(self, _n):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def insert(self, row):
        self.op, self.row = "insert", dict(row)
        return self

    def update(self, row):
        self.op, self.row = "update", dict(row)
        return self

    def upsert(self, row, on_conflict=None):
        self.op, self.row = "upsert", dict(row)
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        hit = [r for r in rows if all(r.get(k) == v for k, v in self.filters.items())]
        if self.op == "insert":
            if self.db.fail_insert:
                raise RuntimeError("boom")
            hit = [{"id": f"id-{len(rows) + 1:08d}", **self.row}]
            rows.extend(hit)
        elif self.op == "update":
            for r in hit:
                r.update(self.row)
        elif self.op == "upsert":
            self.db.upserts.append(self.row)
        return types.SimpleNamespace(data=[dict(r) for r in hit])


class FakeDb:
    def __init__(self, **tables):
        self.tables, self.upserts, self.uploads = tables, [], {}
        self.fail_insert = self.fail_upload = False
        self.storage = types.SimpleNamespace(from_=lambda _bucket: self)

    def table(self, name):
        return FakeQuery(self, name)

    def upload(self, key, data, file_options=None):
        if self.fail_upload:
            raise RuntimeError("boom")
        self.uploads[key] = data


class FakeGmail:
    """users().messages().list/get と attachments().get だけ持つ。"""

    def __init__(self, messages):
        self.mails, self.queries, self.fetched = messages, [], []

    def users(self):
        return self

    messages = attachments = users

    def list(self, userId, q, maxResults):
        self.queries.append(q)
        return self._reply({"messages": [{"id": k} for k in self.mails]})

    def get(self, userId, id, format=None, messageId=None):
        if messageId:
            self.fetched.append(id)
            return self._reply({"data": base64.urlsafe_b64encode(id.encode()).decode()})
        parts = [{"filename": n, "body": {"attachmentId": f"att-{n}"}} for n in self.mails[id]]
        headers = [{"name": "Subject", "value": "決算"}, {"name": "Date", "value": "Wed, 01 Jul 2026 09:00:00 +0900"}]
        return self._reply({"payload": {"headers": headers, "parts": parts}})

    @staticmethod
    def _reply(data):
        return types.SimpleNamespace(execute=lambda: data)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tax, self.personal = self.root / "tax", self.root / "personal"
        self.corporate = self.tax / "架空税理士法人" / "kurashift"
        self.corporate.mkdir(parents=True)
        self.env = {
            "KURASHIFT_LIFEPLAN_TAX_DIR": str(self.tax),
            "KURASHIFT_TAX_PERSONAL_DIR": str(self.personal),
        }
        self.db = None
        for name, value in (
            ("personal_value", lambda k: self.env.get(k, "")),
            ("sb_client", lambda: self.db),
            ("gmail_service", mock.Mock(side_effect=AssertionError("Gmail に触った"))),
        ):
            p = mock.patch.object(tax, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out):
            self.assertEqual(tax.main(), 0)
        return out.getvalue()

    def result(self, *argv):
        lines = [x for x in self.run_main(*argv).splitlines() if x.startswith("KURASHIFT_RESULT:")]
        self.assertEqual(len(lines), 1)
        return json.loads(lines[0].split(":", 1)[1])

    def write(self, path, data=b"x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class SettingsTest(Base):
    def test_paths_default_to_home_onedrive(self):
        self.env.clear()
        with mock.patch.object(Path, "home", return_value=Path("/home/example")):
            root = Path("/home/example/Library/CloudStorage/OneDrive-個人用")
            self.assertEqual(tax.tax_dir(), root / tax.TAX_DIR_REL)
            self.assertEqual(tax.year_dir(2026), root / tax.PERSONAL_DIR_REL / "2026")
        self.env["JARVIS_ONEDRIVE_ROOT"] = "/data/od"
        self.assertEqual(tax.tax_dir(), Path("/data/od") / tax.TAX_DIR_REL)

    def test_corporate_dir(self):
        self.assertEqual(tax.year_dir(2026, "corporate"), self.corporate / "2026")
        (self.tax / "別の法人" / "kurashift").mkdir(parents=True)
        with self.assertRaisesRegex(SystemExit, "KURASHIFT_TAX_CORPORATE_DIR"):
            tax.corporate_dir()
        self.env["KURASHIFT_TAX_CORPORATE_DIR"] = "/data/corp"
        self.assertEqual(tax.corporate_dir(), Path("/data/corp"))

    def test_senders(self):
        self.env["KURASHIFT_TAX_ACCOUNTANT_FROM"] = f"{SENDER}, example.org"
        self.assertEqual(tax.accountant_senders(), [SENDER, "example.org"])
        for bad in ("", " , ", "a@example.com OR in:anywhere", "x)"):
            with self.subTest(bad=bad):
                self.env["KURASHIFT_TAX_ACCOUNTANT_FROM"] = bad
                with self.assertRaisesRegex(SystemExit, "KURASHIFT_TAX_ACCOUNTANT_FROM"):
                    tax.accountant_senders()

    def test_gmail_token_order(self):
        self.env["GMAIL_ADMIN_TOKEN_PATH"] = "/data/admin.json"
        self.assertEqual(tax.gmail_paths()[1], Path("/data/admin.json"))
        self.env["KURASHIFT_TAX_GMAIL_TOKEN"] = "/data/tax.json"
        self.assertEqual(tax.gmail_paths()[1], Path("/data/tax.json"))
        with self.assertRaises(SystemExit):
            tax.resolve_gmail_paths()

    def test_reads_env_file(self):
        import jarvis_personal_config as personal

        env_file = self.write(self.root / "env", b"export KURASHIFT_TAX_CATALOG='/data/c.yaml'\nBAD='x\n")
        with mock.patch.object(tax, "personal_value", personal.personal_value), \
                mock.patch.dict(os.environ, {"JARVIS_ENV_FILE": str(env_file)}, clear=True), \
                mock.patch.object(Path, "home", return_value=self.root):
            self.assertEqual(tax.catalog_path(""), Path("/data/c.yaml"))
            self.assertEqual(tax.catalog_path("/data/cli.yaml"), Path("/data/cli.yaml"))
            with self.assertRaisesRegex(SystemExit, "BAD"):
                tax.setting("BAD")

    def test_check_config_hides_values(self):
        self.env.update(JARVIS_SUPABASE_SERVICE_ROLE_KEY=SECRET, KURASHIFT_TAX_ACCOUNTANT_FROM=SENDER)
        out = self.run_main("--check-config")
        self.assertNotIn(SECRET, out)
        self.assertNotIn(SENDER, out)
        report = json.loads(out)
        self.assertEqual(report["KURASHIFT_TAX_ACCOUNTANT_FROM"], "設定あり")
        self.assertEqual(report["JARVIS_SUPABASE_URL"], "未設定")
        self.assertEqual(report["problems"], [])

    def test_example_lists_every_setting(self):
        used = set(tax.re.findall(r'"((?:KURASHIFT_TAX|KURASHIFT_LIFEPLAN|JARVIS_ONEDRIVE|JARVIS_SUPABASE)_[A-Z_]+)"',
                                  Path(tax.__file__).read_text(encoding="utf-8")))
        example = (REPO / "config" / "jarvis_kurashift_tax.example.env").read_text(encoding="utf-8")
        self.assertGreater(len(used), 8)
        self.assertEqual([k for k in sorted(used) if f"{k}=" not in example], [])

    def test_default_year(self):
        for today, personal, corporate in ((date(2026, 3, 31), 2025, 2026), (date(2026, 9, 1), 2026, 2027)):
            with mock.patch.object(tax, "date", mock.Mock(today=lambda t=today: t)):
                self.assertEqual((tax.default_year(), tax.default_year("corporate")), (personal, corporate))


class BuildCsvTest(Base):
    def summary(self, *rows):
        text = "カテゴリ,支出（円）\n" + "".join(f'{c},"{v}"\n' for c, v in rows)
        self.write(self.tax / "2026年度" / "Zaim_ライフプラン_サマリー_2026年度.csv", text.encode("utf-8-sig"))

    @property
    def csv_path(self):
        return self.personal / "2026" / "yayoi_personal_2026.csv"

    def build(self, *extra):
        return self.result("--build-csv", "--year", "2026", *extra)

    def test_account_map(self):
        amap = tax.load_account_map()
        for cat, want in (("2C.食費", "消耗品費"), ("8C.交通（電車）", "旅費交通費"), ("12C.食費", None),
                          ("19F.賃貸経営", None), ("A.C.会社費用", None), ("8C.交通_賃貸", None), ("2", None)):
            with self.subTest(cat=cat):
                self.assertEqual(tax.account_for(cat, amap), want)
        amap["accounts"]["8C.交通（電車"] = "長い方"
        self.assertEqual(tax.account_for("8C.交通（電車）", amap), "長い方")

    def test_writes_rows_and_case(self):
        self.summary(("2C.食費", "1,200円"), ("8C.交通", "0"), ("19F.賃貸経営", "500"), ("合計", "1,700"))
        self.db = FakeDb()
        out = self.build()
        self.assertEqual((out["mapped_rows"], out["skipped_categories"]), (1, ["19F.賃貸経営"]))
        with self.csv_path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1:], [["2026-12-31", "消耗品費", "1200", "事業主借", "1200", "Zaim年間 2C.食費", "personal"]])
        self.assertEqual(self.db.tables["kurashift_tax_cases"][0]["status"], "csv_ready")

    def test_dry_run_writes_nothing(self):
        self.summary(("2C.食費", "1200"))
        self.db = FakeDb()
        self.assertTrue(self.build("--dry-run")["dry_run"])
        self.assertFalse(self.personal.exists())
        self.assertEqual(self.db.tables, {})

    def test_no_summary_is_draft_and_keeps_existing(self):
        self.db = FakeDb()
        self.build()
        self.assertEqual(self.db.tables["kurashift_tax_cases"][0]["status"], "draft")
        self.csv_path.write_text("前に作った物", encoding="utf-8")
        self.db.tables["kurashift_tax_cases"][0]["status"] = "csv_ready"
        self.assertIn("そのまま残す", self.build()["note"])
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), "前に作った物")
        self.assertEqual(self.db.tables["kurashift_tax_cases"][0]["status"], "csv_ready")

    def test_registered_is_not_reverted(self):
        self.summary(("2C.食費", "1200"))
        self.db = FakeDb(kurashift_tax_cases=[
            {"id": "a", "fiscal_year": 2026, "title": "個人申告 2026", "status": "registered"}])
        self.build()
        row = self.db.tables["kurashift_tax_cases"][0]
        self.assertEqual(row["status"], "registered")
        self.assertIn("mapped=1", row["notes"])


class MailTest(Base):
    def ingest(self, mails, *extra):
        self.env["KURASHIFT_TAX_ACCOUNTANT_FROM"] = f"{SENDER},example.org"
        self.gmail = FakeGmail(mails)
        with mock.patch.object(tax, "gmail_service", lambda: (self.gmail, Path("token.json"))):
            return self.result("--ingest-mail", "--scope", "corporate", "--year", "2026", *extra)

    def test_personal_is_refused(self):
        self.assertFalse(self.result("--ingest-mail", "--year", "2026")["ok"])

    def test_dry_run_needs_sender_and_hides_it(self):
        with self.assertRaises(SystemExit):
            self.run_main("--ingest-mail", "--scope", "corporate", "--year", "2026", "--dry-run")
        out = self.ingest({}, "--dry-run")
        self.assertNotIn(SENDER, json.dumps(out))
        self.assertEqual(self.gmail.queries, [])

    def test_saves_and_registers(self):
        self.db = FakeDb()
        out = self.ingest({"m1": ["a/b.pdf"], "m2": []})
        self.assertEqual((out["messages_scanned"], out["saved"]), (2, 1))
        self.assertIn(f"(from:{SENDER} OR from:example.org) ", self.gmail.queries[0])
        self.assertIn("after:2026/5/1 before:2027/1/1", self.gmail.queries[0])
        saved = self.corporate / "2026" / "evidence" / "m1_a_b.pdf"
        self.assertEqual(saved.read_bytes(), b"att-a/b.pdf")
        row = self.db.tables["kurashift_tax_evidence"][0]
        self.assertEqual((row["scope"], row["stored_path"]), ("corporate", str(saved)))
        self.assertEqual(self.db.uploads, {row["storage_path"]: b"att-a/b.pdf"})

    def test_resumes_partial_mail(self):
        self.db = FakeDb(kurashift_tax_evidence=[{"id": "a", "gmail_message_id": "m1", "original_filename": "1.pdf"}])
        self.ingest({"m1": ["1.pdf", "2.pdf"]})
        self.assertEqual(self.gmail.fetched, ["att-2.pdf"])
        self.assertEqual(self.ingest({"m1": ["1.pdf", "2.pdf"]})["saved"], 0)
        self.assertEqual(self.gmail.fetched, [])


class EvidenceTest(Base):
    def test_export_follows_the_row(self):
        src = self.write(self.root / "src.pdf", b"new")
        row = {"id": "abcdefgh-1", "fiscal_year": 2025, "scope": "corporate", "stored_path": str(src),
               "original_filename": "../申告.pdf"}
        self.db = FakeDb(kurashift_tax_evidence=[row])
        export = self.corporate / "2025" / "export"
        self.write(export / ".._申告.pdf", b"other")
        out = self.result("--export-evidence", "--year", "2026", "--evidence-id", row["id"])
        self.assertEqual(out["exported_to"], str(export / "abcdefgh_.._申告.pdf"))
        self.assertEqual((export / ".._申告.pdf").read_bytes(), b"other")
        self.assertFalse(self.personal.exists())

    def test_manual_inbox(self):
        args = ("--ingest-manual-dir", "--year", "2026")
        inbox = self.personal / "2026" / "evidence" / "inbox"
        self.result(*args, "--dry-run")
        self.assertFalse(inbox.exists())
        self.result(*args)
        self.assertTrue(inbox.is_dir())
        today = date.today().isoformat()
        for name in ("a.pdf", f"{today}_a.pdf"):
            self.write(inbox.parent / name, b"old")
        src = self.write(inbox / "a.pdf", b"new")
        with self.assertRaises(SystemExit):  # DB が無い時は移さない
            self.run_main(*args)
        self.db = FakeDb()
        self.db.fail_insert = True
        with self.assertRaises(RuntimeError):
            self.run_main(*args)
        self.assertEqual(src.read_bytes(), b"new")
        self.db.fail_insert = False
        self.assertEqual(self.result(*args)["saved"], 1)
        self.assertEqual((inbox.parent / f"{today}_a.pdf").read_bytes(), b"old")
        self.assertEqual((inbox.parent / f"{today}-2_a.pdf").read_bytes(), b"new")
        self.assertEqual(self.db.tables["kurashift_tax_evidence"][0]["source"], "upload")

    def test_sync_storage(self):
        src = self.write(self.root / "a.pdf")
        rows = [{"id": "1", "fiscal_year": 2026, "scope": "personal", "stored_path": str(src)},
                {"id": "2", "fiscal_year": 2026, "stored_path": ""},
                {"id": "3", "fiscal_year": 2026, "stored_path": str(src), "storage_path": "k"}]
        self.db = FakeDb(kurashift_tax_evidence=rows)
        self.db.fail_upload = True
        self.assertEqual(self.result("--sync-storage")["failed"], 1)
        self.db.fail_upload = False
        out = self.result("--sync-storage")
        self.assertEqual((out["uploaded"], out["skipped"], len(out["missing"])), (1, 1, 1))
        self.assertEqual(rows[0]["storage_path"], "personal/2026/1.pdf")

    def test_filed_returns(self):
        catalog = self.root / "c.yaml"
        catalog.write_text((REPO / "config" / "kurashift_tax_year_metrics.example.yaml").read_text(encoding="utf-8"),
                           encoding="utf-8")
        self.env["KURASHIFT_TAX_CATALOG"] = str(catalog)
        self.write(self.tax / "2025年度" / "確定申告書.pdf")
        self.write(self.tax / "2025年度" / "収支内訳書_不動産.pdf")
        self.db = FakeDb()
        out = self.result("--ingest-filed-returns")
        self.assertEqual((out["inserted"], len(out["missing"])), (2, 1))
        rels = [r["metadata"]["catalog_rel"] for r in self.db.tables["kurashift_tax_evidence"]]
        self.assertEqual(rels, ["2025年度/確定申告書.pdf", "2025年度/収支内訳書_不動産.pdf"])
        self.assertEqual(self.result("--ingest-filed-returns")["skipped"], 2)


class MetricsTest(Base):
    def test_upsert(self):
        args = ("--upsert-metrics", "--year", "2025", "--taxable-income", "100")
        row = json.loads(self.run_main(*args, "--dry-run"))["row"]  # 試しに DB の設定は要らない
        self.assertNotIn("note", row)
        self.assertNotIn("filed_on", row)
        self.db = FakeDb()
        self.run_main(*args, "--note", "見本", "--metrics-json", '{"taxable_income_jpy": 200, "scope": "corporate"}')
        row = self.db.upserts[0]
        self.assertEqual((row["taxable_income_jpy"], row["scope"], row["note"]), (200, "personal", "見本"))

    def test_import_example_catalog(self):
        self.db = FakeDb()
        catalog = self.root / "catalog.yaml"
        catalog.write_text((REPO / "config/kurashift_tax_year_metrics.example.yaml").read_text())
        self.run_main("--import-metrics-catalog", "--catalog", str(catalog))
        self.assertEqual([(r["scope"], r["fiscal_year"]) for r in self.db.upserts],
                         [("personal", 2025), ("corporate", 2026)])

    def test_private_catalog_and_fallback(self):
        with mock.patch.object(Path, "home", return_value=self.root), mock.patch.object(tax, "REPO", self.root):
            private = self.write(self.root / "git-repos-private/project-GE-private/config/kurashift_tax_year_metrics.yaml")
            self.assertEqual(tax.catalog_path(""), private)
            self.env["KURASHIFT_TAX_CATALOG"] = str(self.root / "configured.yaml")
            self.assertEqual(tax.catalog_path(""), self.root / "configured.yaml")
            self.assertEqual(tax.catalog_path("~/explicit.yaml"), Path("~/explicit.yaml").expanduser())
            self.env.pop("KURASHIFT_TAX_CATALOG")
            private.rename(private.with_suffix(".bak"))
            restored = self.write(self.root / "config/kurashift_tax_year_metrics.yaml")
            self.assertEqual(tax.catalog_path(""), restored)
            restored.rename(restored.with_suffix(".bak"))
            with contextlib.redirect_stderr(io.StringIO()) as warning:
                self.assertEqual(tax.catalog_path(""), self.root / "config/kurashift_tax_year_metrics.example.yaml")
            self.assertIn("架空の見本", warning.getvalue())

    def test_example_cannot_write(self):
        self.db = FakeDb()
        example = str(REPO / "config/kurashift_tax_year_metrics.example.yaml")
        for action in ("--import-metrics-catalog", "--ingest-filed-returns"):
            with self.assertRaisesRegex(SystemExit, "見本カタログは保存できません"):
                self.run_main(action, "--catalog", example)
        self.assertEqual(self.db.upserts, [])
        self.run_main("--import-metrics-catalog", "--catalog", example, "--dry-run")

    def test_bad_catalog(self):
        with self.assertRaisesRegex(SystemExit, "YAML を読めません"):
            self.run_main("--import-metrics-catalog", "--catalog", str(self.root / "none.yaml"))


if __name__ == "__main__":
    unittest.main()
