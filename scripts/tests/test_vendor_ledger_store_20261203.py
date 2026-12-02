#!/usr/bin/env python3
"""段階2: 台帳の Supabase 正本（load_list / save_list / --mark / --apply-marks）の単体テスト。

本物の Supabase は使わない（メモリ上の偽クライアント。id・社名は架空）。
"""
from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_mgmt_vendor_list as mgmt  # noqa: E402
import jarvis_kurashift_vendor_list as relist  # noqa: E402
import jarvis_kurashift_vendor_marks_apply as ma  # noqa: E402
import jarvis_vendor_ledger_store as store  # noqa: E402


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None
        self._range = None
        self._limit = None

    # builder
    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, a, b):
        self._range = (a, b)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def eq(self, k, v):
        self.filters.append(("eq", k, v))
        return self

    def is_(self, k, v):
        self.filters.append(("is", k, v))
        return self

    def upsert(self, rows, on_conflict="id"):
        self.op, self.payload, self.key = "upsert", rows, on_conflict
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows
        return self

    def update(self, body):
        self.op, self.payload = "update", body
        return self

    def _match(self, r):
        for kind, k, v in self.filters:
            if kind == "eq" and r.get(k) != v:
                return False
            if kind == "is" and v == "null" and r.get(k) is not None:
                return False
        return True

    def execute(self):
        rows = self.db.setdefault(self.table, [])
        self.db.setdefault("_calls", []).append((self.op, self.table))
        if self.op == "select":
            out = [copy.deepcopy(r) for r in rows if self._match(r)]
            if self._range:
                out = out[self._range[0] : self._range[1] + 1]
            if self._limit:
                out = out[: self._limit]
            return _Res(out)
        if self.op == "upsert":
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            for it in items:
                key = it[self.key]
                cur = next((r for r in rows if r.get(self.key) == key), None)
                if cur:
                    cur.update(copy.deepcopy(it))
                else:
                    rows.append(copy.deepcopy(it))
            return _Res(items)
        if self.op == "insert":
            out = []
            for i, it in enumerate(self.payload):
                r = {**copy.deepcopy(it), "id": f"mk{len(rows) + 1}", "marked_at": "2026-12-03T01:00:00+00:00",
                     "applied_at": None, "apply_error": None}
                rows.append(r)
                out.append(copy.deepcopy(r))
            return _Res(out)
        if self.op == "update":
            n = 0
            for r in rows:
                if self._match(r):
                    r.update(copy.deepcopy(self.payload))
                    n += 1
            return _Res([{}] * n)
        raise AssertionError(self.op)


class FakeClient:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        return _Query(self.db, name)


def _re_row(i, **kw):
    r = {"id": f"chubu-9{i:02d}", "name": f"架空不動産{i}", "status": "pending", "channel": "web_form",
         "notes": None, "contacted_at": None, "replied_at": None, "url": None, "contact_url": None,
         "alive_status": "unknown", "alive_due_days": 180, "ledger_extra": {}, "synced_at": "x",
         "updated_at": "x"}
    r.update(kw)
    return r


class DbBase(unittest.TestCase):
    def setUp(self):
        self.db = {
            "kurashift_re_vendors": [
                _re_row(1),
                _re_row(2, status="contacted", contacted_at="2026-11-20", notes="初回送信"),
            ],
            "kurashift_re_mgmt_vendors": [
                {"id": "mgmt-sample-x", "name": "架空管理X", "status": "pending", "channel": "email",
                 "services": {}, "vacancy_listing_ok": None, "precheck_sent_at": None,
                 "property_lane": mgmt.infer_property_lane(property_area="", city="", notes=""),
                 "alive_status": "unknown", "alive_due_days": 180, "ledger_extra": {}},
            ],
            "kurashift_vendor_list_settings": [{"list": "re", "settings": {"daily_outreach_limit": 3}}],
            "kurashift_vendor_marks": [],
        }
        store.set_client(FakeClient(self.db))
        self.addCleanup(store.set_client, None)
        p = mock.patch.dict(os.environ, {store.BACKEND_ENV: "supabase"})
        p.start()
        self.addCleanup(p.stop)
        store_patch = mock.patch.object(ma, "SupabaseStore", lambda: _FakeMarkStore(self.db))
        store_patch.start()
        self.addCleanup(store_patch.stop)

    def row(self, table, vid):
        return next(r for r in self.db[table] if r["id"] == vid)


class _FakeMarkStore(ma.SupabaseStore):
    def __init__(self, db):
        self.sb = FakeClient(db)


class LoadSaveTests(DbBase):
    def test_db_mode_only_with_env_and_default_path(self):
        self.assertTrue(relist.ledger_db_mode())
        self.assertFalse(relist.ledger_db_mode(Path("/tmp/x.yaml")))
        with mock.patch.object(relist, "LIST_PATH", Path("/tmp/x.yaml")):
            self.assertFalse(relist.ledger_db_mode())
        with mock.patch.dict(os.environ, {store.BACKEND_ENV: ""}):
            self.assertFalse(relist.ledger_db_mode())

    def test_load_shapes_like_yaml(self):
        data = relist.load_list()
        self.assertEqual(data["settings"], {"daily_outreach_limit": 3})
        v = relist.vendor_index(data)["chubu-901"]
        self.assertEqual(v["notes"], "")  # None は "" で返す
        self.assertNotIn("synced_at", v)

    def test_save_writes_only_changed_rows_and_columns(self):
        data = relist.load_list()
        v = relist.vendor_index(data)["chubu-901"]
        v["status"] = "discovered"
        v["nurture_last_sent_at"] = "2026-12-01"  # 列に無いキー
        self.db["_calls"] = []
        relist.save_list(data)
        updates = [c for c in self.db["_calls"] if c[0] in ("update", "upsert")]
        self.assertEqual(updates, [("update", "kurashift_re_vendors")])
        r = self.row("kurashift_re_vendors", "chubu-901")
        self.assertEqual(r["status"], "discovered")
        self.assertEqual(r["ledger_extra"], {"nurture_last_sent_at": "2026-12-01"})
        # 読み直すと列に無いキーも戻る
        again = relist.vendor_index(relist.load_list())["chubu-901"]
        self.assertEqual(again["nurture_last_sent_at"], "2026-12-01")
        # 変えていない社は触らない
        self.assertEqual(self.row("kurashift_re_vendors", "chubu-902")["updated_at"], "x")

    def test_save_inserts_new_vendor_and_keeps_removed(self):
        data = relist.load_list()
        data["vendors"] = [v for v in data["vendors"] if v["id"] != "chubu-902"]
        data["vendors"].append({"id": "peer-20261203-sample", "name": "架空紹介", "status": "pending"})
        relist.save_list(data)
        ids = {r["id"] for r in self.db["kurashift_re_vendors"]}
        self.assertIn("peer-20261203-sample", ids)
        self.assertIn("chubu-902", ids)  # 消さない

    def test_long_notes_not_truncated(self):
        data = relist.load_list()
        relist.vendor_index(data)["chubu-901"]["notes"] = "あ" * 1500
        relist.save_list(data)
        self.assertEqual(len(self.row("kurashift_re_vendors", "chubu-901")["notes"]), 1500)

    def test_settings_saved_when_changed(self):
        data = mgmt.load_list()
        data["settings"]["daily_outreach_limit"] = 1
        mgmt.save_list(data)
        st = next(r for r in self.db["kurashift_vendor_list_settings"] if r["list"] == "mgmt")
        self.assertEqual(st["settings"], {"daily_outreach_limit": 1})

    def test_append_note_goes_to_db(self):
        out = relist.append_vendor_note("chubu-901", "架空メモ", dry_run=False)
        self.assertTrue(out["ok"])
        self.assertEqual(self.row("kurashift_re_vendors", "chubu-901")["notes"], "架空メモ")


class MarkViaRecordTests(DbBase):
    def test_mark_inserts_record_and_applies(self):
        out = relist.mark_vendor("chubu-901", status="contacted", note="Web送信 2026-12-02", dry_run=False)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"], "applied")
        mk = self.db["kurashift_vendor_marks"]
        self.assertEqual(len(mk), 1)
        self.assertEqual((mk[0]["source"], mk[0]["list"]), ("orca", "re"))
        self.assertEqual(mk[0]["apply_result"], "applied")
        r = self.row("kurashift_re_vendors", "chubu-901")
        self.assertEqual((r["status"], r["contacted_at"]), ("contacted", "2026-12-02"))

    def test_mark_dry_run_records_nothing(self):
        out = relist.mark_vendor("chubu-901", status="contacted", note="送信", dry_run=True)
        self.assertTrue(out["ok"])
        self.assertEqual(self.db["kurashift_vendor_marks"], [])
        self.assertEqual(self.row("kurashift_re_vendors", "chubu-901")["status"], "pending")

    def test_mark_unknown_vendor_error(self):
        out = relist.mark_vendor("chubu-999", status="contacted", dry_run=False)
        self.assertFalse(out["ok"])
        self.assertIn("vendor not found", out["error"])
        self.assertIn("vendor not found", self.db["kurashift_vendor_marks"][0]["apply_error"])

    def test_mgmt_mark_with_at_vacancy_and_result(self):
        out = mgmt.mark_vendor("mgmt-sample-x", status="replied", note="返信", vacancy_listing_ok="不可",
                               result="架空の結果", at="2026-12-01", kodate_mgmt_ok="ok", dry_run=False)
        self.assertTrue(out["ok"], out)
        r = self.row("kurashift_re_mgmt_vendors", "mgmt-sample-x")
        self.assertEqual(r["status"], "skip")
        self.assertIs(r["vacancy_listing_ok"], False)
        self.assertEqual(r["replied_at"], "2026-12-01")
        self.assertEqual(r["last_result"], "架空の結果")
        self.assertEqual(r["services"], {"kodate_mgmt_ok": True})

    def test_apply_marks_text_routes_and_sources(self):
        text = (
            '--mark chubu-901 --status contacted --note "送信"\n'
            '--mark mgmt-sample-x --status contacted --note "フォーム 2026-11-30"\n'
            '--mark chubu-999 --status contacted --note "送信"\n'
        )
        out = relist.apply_marks_from_text(text, dry_run=False, default_date="2026-11-29", source="hawk")
        self.assertEqual(out["parsed"], 3)
        self.assertEqual(out["applied"], 2)
        self.assertEqual(out["failed"], 1)
        self.assertEqual({m["source"] for m in self.db["kurashift_vendor_marks"]}, {"hawk"})
        self.assertEqual(self.row("kurashift_re_vendors", "chubu-901")["contacted_at"], "2026-11-29")
        r = self.row("kurashift_re_mgmt_vendors", "mgmt-sample-x")
        self.assertEqual((r["contacted_at"], r["precheck_sent_at"]), ("2026-11-30", "2026-11-30"))

    def test_pending_marks_applied_in_db_mode(self):
        self.db["kurashift_vendor_marks"].append(
            {"id": "b1", "list": "re", "vendor_id": "chubu-901", "status": "replied", "note": "返信 2026-12-01",
             "extra": {}, "marked_at": "2026-12-01T01:00:00+00:00", "source": "banto",
             "applied_at": None, "apply_error": None})
        out = ma.apply_pending(_FakeMarkStore(self.db), dry_run=False)
        self.assertEqual(out["applied"], 1, out)
        self.assertEqual(out["mode"], "ledger_db")
        self.assertEqual(self.row("kurashift_re_vendors", "chubu-901")["replied_at"], "2026-12-01")


class ExportYamlTests(DbBase):
    def test_export_then_compare_matches(self):
        import tempfile

        import jarvis_vendor_ledger_migrate as mig

        with tempfile.TemporaryDirectory() as d:
            rp, mp = Path(d) / "re.yaml", Path(d) / "mgmt.yaml"
            rp.write_text("settings: {}\nvendors: []\n", encoding="utf-8")
            with mock.patch.object(relist, "_DEFAULT_LIST_PATH", rp), \
                 mock.patch.object(mgmt, "_DEFAULT_LIST_PATH", mp):
                out = mig.export_yaml("re")
                self.assertEqual(out["vendors"], 2)
                self.assertTrue(out["previous_kept_as"].startswith("re.yaml.before-export-"))
                res = mig.compare("re")
                self.assertTrue(mig.ok(res), res)
                mig.export_yaml("mgmt")
                res = mig.compare("mgmt")
                self.assertTrue(mig.ok(res), res)


class SyncNoopTests(DbBase):
    def test_sync_skips_in_db_mode(self):
        import jarvis_kurashift_vendor_sync as vs

        out = vs.sync_vendors(apply=True)
        self.assertEqual(out.get("skipped"), "ledger_backend=supabase")


if __name__ == "__main__":
    unittest.main()
