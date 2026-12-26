#!/usr/bin/env python3
"""双子（取込の経路が違う同じメール）の見分けと、片方を閉じた時の写し・戻し（ネットワーク不要・アイテム660）。

見分けの答えは apps/jarvis-dashboard/tests/fixtures/mailTwinCases.json を TypeScript 側のテストと共有する。
名前・アドレスはすべて架空。
"""
from __future__ import annotations

import copy
import json
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_mail_twin as mt  # noqa: E402
import jarvis_mail_twin_reopen as reopen_mod  # noqa: E402
import jarvis_triage_sent_match as sent_match  # noqa: E402

CASES = json.loads(
    (REPO / "apps" / "jarvis-dashboard" / "tests" / "fixtures" / "mailTwinCases.json").read_text(encoding="utf-8")
)
SUBJECT = CASES[0]["a"]["subject"]
BODY = CASES[0]["a"]["original_body"]


class _Query:
    def __init__(self, table: dict) -> None:
        self.table, self.filters, self.op, self.arg = table, [], "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        if "->" in k:
            parts = k.replace("->>", "->").split("->")

            def get(r, parts=parts):
                cur = r
                for p in parts:
                    cur = cur.get(p) if isinstance(cur, dict) else None
                return cur

            self.filters.append(lambda r: str(get(r)) == str(v))
        else:
            self.filters.append(lambda r: r.get(k) == v)
        return self

    def in_(self, k, vs):
        self.filters.append(lambda r: r.get(k) in vs)
        return self

    def limit(self, *_):
        return self

    def update(self, patch):
        self.op, self.arg = "update", patch
        return self

    def execute(self):
        hit = [r for r in self.table.values() if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(copy.deepcopy(self.arg))
        return types.SimpleNamespace(data=copy.deepcopy(hit))


class _Sb:
    def __init__(self, *rows: dict) -> None:
        self.rows = {r["id"]: copy.deepcopy(r) for r in rows}

    def table(self, _name):
        return _Query(self.rows)


def row(tid: str, **kw) -> dict:
    base = {
        "id": tid,
        "status": "pending",
        "kind": "mail",
        "subject": SUBJECT,
        "received_at": "2026/12/26 10:17",
        "original_body": BODY,
        "gmail_message_id": "",
        "payload": {},
    }
    base.update(kw)
    return base


def gha(**kw) -> dict:
    kw.setdefault("gmail_message_id", "19b0000000000001")
    kw.setdefault("gmail_thread_id", "19b0000000000001")
    kw.setdefault("from_email", "sample@example.com")
    kw.setdefault("account", "admin")
    return row(kw.pop("id", "gha-aaaa00000001"), **kw)


def mac(**kw) -> dict:
    kw.setdefault("original_body", BODY + "\n--\nサンプル管理 担当 見本\n")
    return row(kw.pop("id", "bbbb00000002"), **kw)


FOLLOWUP = dict(
    id="cccc00000003",
    subject="Re: " + SUBJECT,
    received_at="2026/12/26 10:17",  # 同じ分でも本文が違う
    original_body="ご返信ありがとうございます。では工期を一週間後ろにずらして進めます。よろしくお願いします。",
)


class SharedCasesTests(unittest.TestCase):
    def test_same_answers_as_typescript_fixture(self):
        self.assertGreaterEqual(len(CASES), 15)
        for c in CASES:
            with self.subTest(c["name"]):
                self.assertEqual(mt.same_mail_twin(c["a"], c["b"]), c["twin"])
                self.assertEqual(mt.same_mail_twin(c["b"], c["a"]), c["twin"])

    def test_slack_post_uses_the_same_rule(self):
        import jarvis_mail_action_slack_post as ma

        self.assertIs(ma.same_mail_twin, mt.same_mail_twin)


class ClosePendingTwinsTests(unittest.TestCase):
    def test_closes_pending_twin_with_mark(self):
        sb = _Sb(gha(status="skipped"), mac())
        closed = mt.close_pending_twins(sb, gha(), status="skipped", action="skip", source="slack_ma", now="T")
        self.assertEqual(closed, ["bbbb00000002"])
        r = sb.rows["bbbb00000002"]
        self.assertEqual(r["status"], "skipped")
        self.assertEqual(r["payload"]["twin_synced_from"], "gha-aaaa00000001")
        mark = r["payload"]["slack_ma_twin_closed"]
        self.assertEqual(
            (mark["by"], mark["action"], mark["status"], mark["prev_status"], mark["at"]),
            ("gha-aaaa00000001", "skip", "skipped", "pending", "T"),
        )

    def test_does_not_overwrite_changed_rows(self):
        for st in ("sent", "todoist", "snoozed", "skipped"):
            with self.subTest(st):
                sb = _Sb(gha(status="sent"), mac(status=st, payload={"k": 1}))
                self.assertEqual(mt.close_pending_twins(sb, gha(), status="sent", action="reply", source="x"), [])
                self.assertEqual(sb.rows["bbbb00000002"]["status"], st)
                self.assertEqual(sb.rows["bbbb00000002"]["payload"], {"k": 1})

    def test_other_mails_stay_pending(self):
        other = mac(
            id="dddd00000004",
            original_body="いつもお世話になっております。\nサンプル管理の見本です。\n\n別棟の外壁の件で、現地確認の日程候補を三つお送りします。\n",
        )
        later = mac(id="eeee00000005", received_at="2026/12/26 15:40")
        sb = _Sb(gha(status="sent"), mac(**FOLLOWUP), other, later)
        self.assertEqual(mt.close_pending_twins(sb, gha(), status="sent", action="reply", source="x"), [])
        for tid in ("cccc00000003", "dddd00000004", "eeee00000005"):
            self.assertEqual(sb.rows[tid]["status"], "pending")

    def test_sibling_mark_alone_is_not_enough(self):
        # payload の sibling の印だけでは閉じない（本文が違えば別のメール）
        stamped = mac(
            id="ffff00000006",
            original_body="全く別の内容のメールです。来月の点検日程についてのご案内をお送りします。",
            payload={"slack_ma_dedupe_sibling_of": "gha-aaaa00000001", "slack_ma_posted_at": "x"},
        )
        sb = _Sb(gha(status="sent"), stamped)
        self.assertEqual(mt.close_pending_twins(sb, gha(), status="sent", action="reply", source="x"), [])

    def test_read_failure_closes_nothing(self):
        class Broken:
            def table(self, _):
                raise RuntimeError("down")

        self.assertEqual(mt.close_pending_twins(Broken(), gha(), status="sent", action="reply", source="x"), [])


class SentMatchTwinTests(unittest.TestCase):
    SENT = [
        {
            "id": "s1",
            "thread_id": "19b0000000000001",
            "at": datetime(2026, 12, 26, 18, 0, tzinfo=sent_match.JST),
            "to": {"sample@example.com"},
            "subject": "Re: " + SUBJECT,
        }
    ]

    def test_gmail_reply_closes_mac_twin_too(self):
        sb = _Sb(gha(), mac(), mac(**FOLLOWUP))
        st = sent_match.run([gha()], self.SENT, sb=sb, push=True)
        self.assertEqual((st["closed"], st["twins_closed"]), (1, 1))
        self.assertEqual(sb.rows["gha-aaaa00000001"]["status"], "sent")
        self.assertEqual(sb.rows["bbbb00000002"]["status"], "sent")
        self.assertEqual(sb.rows["bbbb00000002"]["payload"]["slack_ma_twin_closed"]["action"], "sent_match")
        self.assertEqual(sb.rows["cccc00000003"]["status"], "pending")  # 続きの返信は残す

    def test_dry_run_closes_no_twin(self):
        sb = _Sb(gha(), mac())
        st = sent_match.run([gha()], self.SENT, sb=sb, push=False)
        self.assertEqual(st["twins_closed"], 0)
        self.assertEqual(sb.rows["bbbb00000002"]["status"], "pending")


class ReopenTests(unittest.TestCase):
    def test_reopen_restores_pending_and_keeps_record(self):
        sib = {
            "slack_ma_posted_at": "P",
            "slack_ma_dedupe_sibling_of": "gha-aaaa00000001",
            "slack_ma_dedupe_via": "same_mail_twin",
            "slack_ma_ts": "1.0",
        }
        sb = _Sb(gha(status="skipped"), mac(payload=dict(sib, keep="v")))
        mt.close_pending_twins(sb, gha(), status="skipped", action="skip", source="x", now="T")
        rows = [r for r in sb.rows.values() if (r["payload"].get("slack_ma_twin_closed") or {}).get("by") == "gha-aaaa00000001"]

        self.assertEqual(reopen_mod.reopen(sb, rows, push=False), [])  # 既定は読むだけ
        self.assertEqual(sb.rows["bbbb00000002"]["status"], "skipped")

        self.assertEqual(reopen_mod.reopen(sb, rows, push=True, at="R"), ["bbbb00000002"])
        r = sb.rows["bbbb00000002"]
        self.assertEqual(r["status"], "pending")
        self.assertNotIn("slack_ma_twin_closed", r["payload"])
        rec = r["payload"]["slack_ma_twin_reopened"]
        self.assertEqual((rec["by"], rec["reopened_at"]), ("gha-aaaa00000001", "R"))
        self.assertEqual(rec["sibling_mark"]["slack_ma_posted_at"], "P")
        self.assertNotIn("slack_ma_posted_at", r["payload"])  # 116 がもう一度出せる
        self.assertEqual(r["payload"]["keep"], "v")
        # 戻した行は、もう双子として閉じない・隠さない
        self.assertFalse(mt.same_mail_twin(gha(), r))
        self.assertEqual(mt.close_pending_twins(sb, gha(), status="sent", action="reply", source="x"), [])

    def test_reopen_skips_rows_changed_by_hand(self):
        sb = _Sb(gha(status="skipped"), mac())
        mt.close_pending_twins(sb, gha(), status="skipped", action="skip", source="x")
        sb.rows["bbbb00000002"]["status"] = "sent"  # 後で人が返信した
        rows = [copy.deepcopy(sb.rows["bbbb00000002"])]
        self.assertEqual(reopen_mod.reopen(sb, rows, push=True), [])
        self.assertEqual(sb.rows["bbbb00000002"]["status"], "sent")


if __name__ == "__main__":
    unittest.main()
