#!/usr/bin/env python3
"""印の記録（kurashift_vendor_marks）→ 業者表・YAML 反映の単体テスト。

実台帳・Supabase は使わない（一時 YAML と偽の Store のみ。id・社名は架空）。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_mgmt_vendor_list as mgmt  # noqa: E402
import jarvis_kurashift_vendor_list as relist  # noqa: E402
import jarvis_kurashift_vendor_marks_apply as ma  # noqa: E402


class FakeStore:
    def __init__(self, marks, db_rows=None):
        self.marks = {m["id"]: dict(m) for m in marks}
        self.db = {k: {r["id"]: dict(r) for r in rows} for k, rows in (db_rows or {}).items()}
        self.updates: list[tuple[str, str, dict]] = []

    def fetch_pending(self, *, limit, retry_errors):
        out = [
            m for m in self.marks.values()
            if not m.get("applied_at") and (retry_errors or not m.get("apply_error"))
        ]
        return sorted(out, key=lambda m: m.get("marked_at") or "")[:limit]

    def get_vendor(self, lst, vid):
        return (self.db.get(lst) or {}).get(vid)

    def update_vendor(self, lst, vid, fields):
        self.updates.append((lst, vid, fields))
        self.db.setdefault(lst, {}).setdefault(vid, {"id": vid}).update(fields)

    def finish(self, mark_id, *, result, error):
        m = self.marks[mark_id]
        m["apply_error"] = error
        m["apply_result"] = None if error else result
        m["applied_at"] = None if error else "2026-12-02T00:00:00+00:00"


def _mark(i, lst, vid, status, note="", extra=None, marked_at="2026-12-01T03:00:00+00:00"):
    return {
        "id": f"m{i}", "list": lst, "vendor_id": vid, "status": status, "note": note,
        "extra": extra or {}, "marked_at": marked_at, "source": "banto",
        "applied_at": None, "apply_error": None,
    }


def _write(path: Path, vendors):
    path.write_text(yaml.safe_dump({"settings": {}, "vendors": vendors}, allow_unicode=True), encoding="utf-8")


def _read(path: Path):
    return {v["id"]: v for v in yaml.safe_load(path.read_text(encoding="utf-8"))["vendors"]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.re_p, self.mg_p = d / "re.yaml", d / "mgmt.yaml"
        _write(self.re_p, [
            {"id": "chubu-901", "name": "架空不動産A", "status": "pending", "notes": ""},
            {"id": "chubu-902", "name": "架空不動産B", "status": "contacted",
             "contacted_at": "2026-11-20", "notes": "初回送信"},
        ])
        _write(self.mg_p, [
            {"id": "mgmt-sample-x", "name": "架空管理X", "status": "pending"},
            {"id": "mgmt-sample-y", "name": "架空管理Y", "status": "contacted",
             "contacted_at": "2026-11-14", "precheck_sent_at": "2026-11-14"},
        ])
        for mod, p in ((relist, self.re_p), (mgmt, self.mg_p)):
            patcher = mock.patch.object(mod, "LIST_PATH", p)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)


class ApplyTests(Base):
    def test_contacted_updates_yaml_and_db_and_marks_applied(self):
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted", "Web送信 2026-11-30")])
        out = ma.apply_pending(store, dry_run=False)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["applied"], 1)
        y = _read(self.re_p)["chubu-901"]
        self.assertEqual(y["status"], "contacted")
        self.assertEqual(y["contacted_at"], "2026-11-30")
        self.assertIn("Web送信 2026-11-30", y["notes"])
        lst, vid, fields = store.updates[-1]
        self.assertEqual((lst, vid), ("re", "chubu-901"))
        self.assertEqual(fields["status"], "contacted")
        self.assertEqual(fields["contacted_at"], "2026-11-30")
        self.assertEqual(set(fields), set(ma.MARK_COLUMNS["re"]))
        self.assertEqual(store.marks["m1"]["apply_result"], "applied")
        self.assertTrue(store.marks["m1"]["applied_at"])

    def test_send_date_falls_back_to_marked_at_jst(self):
        # UTC 2026-12-01 16:00 = JST 2026-12-02
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted", "送信",
                                 marked_at="2026-12-01T16:00:00+00:00")])
        ma.apply_pending(store, dry_run=False)
        self.assertEqual(_read(self.re_p)["chubu-901"]["contacted_at"], "2026-12-02")

    def test_extra_at_wins(self):
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted", "送信 2026-11-01",
                                 extra={"at": "2026-11-28"})])
        ma.apply_pending(store, dry_run=False)
        self.assertEqual(_read(self.re_p)["chubu-901"]["contacted_at"], "2026-11-28")

    def test_repeat_contacted_is_unchanged_and_idempotent(self):
        store = FakeStore([
            _mark(1, "re", "chubu-902", "contacted", "初回送信"),
        ])
        out = ma.apply_pending(store, dry_run=False)
        self.assertEqual(out["unchanged"], 1)
        y = _read(self.re_p)["chubu-902"]
        self.assertEqual(y["contacted_at"], "2026-11-20")
        self.assertEqual(y["notes"], "初回送信")
        self.assertEqual(store.marks["m1"]["apply_result"], "unchanged")

    def test_unknown_vendor_and_bad_status_write_apply_error(self):
        store = FakeStore([
            _mark(1, "re", "chubu-999", "contacted"),
            _mark(2, "re", "chubu-901", "sent"),
            _mark(3, "mgmt", "chubu-901", "contacted"),
        ])
        out = ma.apply_pending(store, dry_run=False)
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed"], 3)
        self.assertIn("vendor not found", store.marks["m1"]["apply_error"])
        self.assertIn("invalid status", store.marks["m2"]["apply_error"])
        self.assertIn("prefix", store.marks["m3"]["apply_error"])
        self.assertIsNone(store.marks["m1"]["applied_at"])
        self.assertEqual(_read(self.re_p)["chubu-901"]["status"], "pending")
        # 失敗分は既定では再取得しない
        self.assertEqual(ma.apply_pending(store, dry_run=False)["fetched"], 0)
        self.assertEqual(ma.apply_pending(store, dry_run=True, retry_errors=True)["fetched"], 3)

    def test_mgmt_contacted_sets_precheck(self):
        store = FakeStore([_mark(1, "mgmt", "mgmt-sample-x", "contacted", "フォーム 2026-12-01")])
        ma.apply_pending(store, dry_run=False)
        y = _read(self.mg_p)["mgmt-sample-x"]
        self.assertEqual(y["contacted_at"], "2026-12-01")
        self.assertEqual(y["precheck_sent_at"], "2026-12-01")
        fields = store.updates[-1][2]
        self.assertEqual(fields["precheck_sent_at"], "2026-12-01")
        self.assertIn("vacancy_listing_ok", fields)

    def test_mgmt_replied_vacancy_ng_becomes_skip(self):
        store = FakeStore([_mark(1, "mgmt", "mgmt-sample-y", "replied", "返信: 空室掲載不可",
                                 extra={"vacancy_listing_ok": "不可"})])
        ma.apply_pending(store, dry_run=False)
        y = _read(self.mg_p)["mgmt-sample-y"]
        self.assertEqual(y["status"], "skip")
        self.assertIs(y["vacancy_listing_ok"], False)
        self.assertTrue(y["replied_at"])

    def test_mgmt_vacancy_ok_true(self):
        store = FakeStore([_mark(1, "mgmt", "mgmt-sample-y", "replied", "返信あり",
                                 extra={"vacancy_listing_ok": True})])
        ma.apply_pending(store, dry_run=False)
        y = _read(self.mg_p)["mgmt-sample-y"]
        self.assertEqual(y["status"], "replied")
        self.assertIs(y["vacancy_listing_ok"], True)

    def test_vacancy_on_re_is_error(self):
        store = FakeStore([_mark(1, "re", "chubu-901", "replied", extra={"vacancy_listing_ok": True})])
        out = ma.apply_pending(store, dry_run=False)
        self.assertEqual(out["failed"], 1)

    def test_discovered_url_fills_empty_only(self):
        store = FakeStore([_mark(1, "re", "chubu-901", "discovered", "探索",
                                 extra={"discovered_url": "https://example.invalid/contact"})])
        ma.apply_pending(store, dry_run=False)
        y = _read(self.re_p)["chubu-901"]
        self.assertEqual(y["contact_url"], "https://example.invalid/contact")
        self.assertEqual(y["url"], "https://example.invalid/contact")

    def test_dry_run_writes_nothing(self):
        before = self.re_p.read_text(encoding="utf-8")
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted", "送信")])
        out = ma.apply_pending(store, dry_run=True)
        self.assertEqual(out["applied"], 1)
        self.assertEqual(self.re_p.read_text(encoding="utf-8"), before)
        self.assertEqual(store.updates, [])
        self.assertIsNone(store.marks["m1"]["applied_at"])

    def test_missing_yaml_defers_without_touching_db(self):
        self.re_p.unlink()
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted")],
                          db_rows={"re": [{"id": "chubu-901", "status": "pending"}]})
        out = ma.apply_pending(store, dry_run=False)
        self.assertEqual(out["deferred"], 1)
        self.assertEqual(store.updates, [])
        self.assertIsNone(store.marks["m1"]["applied_at"])
        self.assertIsNone(store.marks["m1"]["apply_error"])

    def test_db_only_mode_updates_row(self):
        store = FakeStore([_mark(1, "re", "chubu-901", "contacted", "送信 2026-11-29")],
                          db_rows={"re": [{"id": "chubu-901", "status": "pending", "notes": None}]})
        out = ma.apply_pending(store, dry_run=False, db_only=True)
        self.assertEqual(out["applied"], 1)
        row = store.db["re"]["chubu-901"]
        self.assertEqual(row["status"], "contacted")
        self.assertEqual(row["contacted_at"], "2026-11-29")
        # YAML は触らない
        self.assertEqual(_read(self.re_p)["chubu-901"]["status"], "pending")

    def test_same_vendor_two_marks_in_order(self):
        store = FakeStore([
            _mark(1, "re", "chubu-901", "contacted", "送信 2026-11-25", marked_at="2026-11-25T01:00:00+00:00"),
            _mark(2, "re", "chubu-901", "replied", "返信 2026-11-27", marked_at="2026-11-27T01:00:00+00:00"),
        ])
        out = ma.apply_pending(store, dry_run=False)
        self.assertEqual(out["applied"], 2)
        y = _read(self.re_p)["chubu-901"]
        self.assertEqual(y["status"], "replied")
        self.assertEqual(y["contacted_at"], "2026-11-25")
        self.assertEqual(y["replied_at"], "2026-11-27")


class MigrationTests(unittest.TestCase):
    def test_anon_insert_only_with_token(self):
        sql = (REPO / "apps/jarvis-dashboard/supabase/migrations/20261202_kurashift_vendor_marks.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("enable row level security", sql)
        self.assertIn("grant insert (list, vendor_id, status, note, extra, marked_at, source)", sql)
        self.assertIn("vendor_marks_token_ok()", sql)
        self.assertNotRegex(sql, r"grant (select|update|delete)[^;]*kurashift_vendor_marks to anon")


if __name__ == "__main__":
    unittest.main()
