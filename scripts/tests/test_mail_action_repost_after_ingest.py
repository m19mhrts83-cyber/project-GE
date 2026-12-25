#!/usr/bin/env python3
"""取り込み直しのあと、出し済みの同じ候補が 116 の2回目の回に出ないこと（ネットワーク不要）。"""
from __future__ import annotations

import copy
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_gha_gmail_triage as gmail_triage  # noqa: E402
import jarvis_gha_partner_triage as partner_triage  # noqa: E402
import jarvis_mail_action_slack_post as ma  # noqa: E402


class _Query:
    def __init__(self, table: dict, fail_payload: bool) -> None:
        self.table, self.filters, self.op, self.arg = table, [], "select", None
        self.cols, self.fail_payload = "*", fail_payload

    def select(self, cols="*", **_):
        self.cols = cols
        return self

    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v)
        return self

    def in_(self, k, vs):
        self.filters.append(lambda r: r.get(k) in vs)
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *_):
        return self

    def filter(self, *a, **k):
        return self

    @property
    def not_(self):
        return self

    def is_(self, *a):
        return self

    def upsert(self, rows, **_):
        self.op, self.arg = "upsert", rows if isinstance(rows, list) else [rows]
        return self

    def update(self, patch):
        self.op, self.arg = "update", patch
        return self

    def execute(self):
        if self.fail_payload and self.cols == "id,payload":
            raise RuntimeError("lookup failed")
        if self.op == "upsert":
            for row in self.arg:  # 列ごと差し替え（payload はマージされない）
                key = row.get("id") or row.get("key")
                self.table[key] = {**self.table.get(key, {}), **copy.deepcopy(row)}
            return types.SimpleNamespace(data=self.arg)
        hit = [r for r in self.table.values() if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(copy.deepcopy(self.arg))
        return types.SimpleNamespace(data=copy.deepcopy(hit))


class _Sb:
    def __init__(self, *, fail_payload: bool = False) -> None:
        self.tables: dict[str, dict] = {}
        self.fail_payload = fail_payload

    def table(self, name):
        return _Query(self.tables.setdefault(name, {}), self.fail_payload)


def _ingested(tid: str) -> dict:
    return {
        "id": tid,
        "status": "pending",
        "lane": "partner",
        "kind": "chat",
        "partner": "テスト先",
        "subject": "ご確認のお願い",
        "original_body": "至急ご確認ください。ご返信をお願いします。",
        "received_at": "2026-12-16 16:31",
        "payload": {"source": "gha", "reason": "new"},
    }


class RepostAfterIngestTest(unittest.TestCase):
    ENV = {"JARVIS_SUPABASE_URL": "http://x", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "x"}

    def _push(self, module, sb, rows):
        fake = types.ModuleType("supabase")
        fake.create_client = lambda *_: sb
        with mock.patch.dict(sys.modules, {"supabase": fake}), mock.patch.dict(os.environ, self.ENV):
            return module.push_rows(rows)

    def _pool(self, sb):
        with mock.patch.object(ma, "_sb", return_value=sb), \
             mock.patch.dict(os.environ, {"JARVIS_MAIL_ACTION_STAR_CHECK": "0"}):
            rows, _ = ma.load_pending_from_supabase(limit=5, dry_run=True)
        return [r["id"] for r in rows]

    def test_posted_candidate_stays_posted_after_reingest(self):
        for module in (partner_triage, gmail_triage):
            with self.subTest(module=module.__name__):
                sb = _Sb()
                self._push(module, sb, [_ingested("gha-cw-t1")])
                self.assertEqual(self._pool(sb), ["gha-cw-t1"])  # 1回目は出る
                ma.mark_posted(sb, "gha-cw-t1", slack_channel="C1", slack_ts="1.0")

                self._push(module, sb, [_ingested("gha-cw-t1")])  # 取り込み直し

                payload = sb.tables["triage_items"]["gha-cw-t1"]["payload"]
                self.assertEqual(payload["slack_ma_ts"], "1.0")
                self.assertEqual(payload["reason"], "new")
                self.assertEqual(self._pool(sb), [])  # 2回目は出ない

    def test_no_write_when_remote_payload_unreadable(self):
        for module in (partner_triage, gmail_triage):
            with self.subTest(module=module.__name__):
                sb = _Sb(fail_payload=True)
                with self.assertRaises(RuntimeError):
                    self._push(module, sb, [_ingested("gha-cw-t1")])
                self.assertEqual(sb.tables.get("triage_items", {}), {})


if __name__ == "__main__":
    unittest.main()
