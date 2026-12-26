#!/usr/bin/env python3
"""GHA と Mac の取込で同じメールが2行になっても、116 のカードは1枚だけ（ネットワーク不要・アイテム660）。

12/27 朝: GHA の行（gmail_message_id あり・差出人はアドレス）を 05:05 に出した後、
Mac の行（5.やり取り.md 取込・Gmail の id なし・差出人はパートナー名）が 05:07 に入り、
05:10 にもう1枚出た。名前・アドレスはすべて架空。
"""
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

import jarvis_mail_action_slack_post as ma  # noqa: E402
from jarvis_mail_full_text import body_metadata  # noqa: E402

SUBJECT = "【ご相談】サンプル物件の修繕見積もりについて"
BODY = (
    "いつもお世話になっております。\n"
    "サンプル管理の見本です。\n\n"
    "先日ご相談いただいた修繕の件、見積もりがそろいましたのでお送りします。\n"
    "金額と工期をご確認のうえ、進めてよいかご返信をお願いします。\n"
)
SIGNATURE = "\n--\nサンプル管理 担当 見本\n"


def _row(tid: str, **kw) -> dict:
    body = kw.pop("original_body", BODY)
    payload = {**body_metadata(body), **kw.pop("payload", {})}
    base = {
        "id": tid,
        "status": "pending",
        "kind": "mail",
        "subject": SUBJECT,
        "received_at": "2026/12/26 10:17",
        "original_body": body,
        "draft_text": "",
        "priority": "high",
        "payload": payload,
    }
    base.update(kw)
    return base


def gha_row(**kw) -> dict:
    kw.setdefault("lane", "general")
    kw.setdefault("account", "admin")
    kw.setdefault("partner", "見本 太郎")
    kw.setdefault("from_email", "sample@example.com")
    kw.setdefault("gmail_message_id", "19b0000000000001")
    kw.setdefault("gmail_thread_id", "19b0000000000001")
    return _row(kw.pop("id", "gha-aaaa00000001"), **kw)


def mac_row(**kw) -> dict:
    # Mac の md 取込: Gmail の id・アカウント・差出人が空、本文は md 由来で署名が欠けることがある
    kw.setdefault("lane", "partner")
    kw.setdefault("account", None)
    kw.setdefault("partner", "サンプル管理")
    kw.setdefault("from_email", "")
    kw.setdefault("gmail_message_id", "")
    kw.setdefault("gmail_thread_id", "")
    kw.setdefault("original_body", BODY + SIGNATURE)
    return _row(kw.pop("id", "bbbb00000002"), **kw)


class _Query:
    def __init__(self, table: dict) -> None:
        self.table, self.filters, self.op, self.arg = table, [], "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        if "->>" not in k:
            self.filters.append(lambda r: r.get(k) == v)
        else:
            col, key = k.split("->>")
            self.filters.append(lambda r: str((r.get(col) or {}).get(key)) == str(v))
        return self

    def in_(self, k, vs):
        self.filters.append(lambda r: r.get(k) in vs)
        return self

    def is_(self, k, v):
        if "->>" in k and v == "null":
            col, key = k.split("->>")
            self.filters.append(lambda r: (r.get(col) or {}).get(key) is None)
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

    def update(self, patch):
        self.op, self.arg = "update", patch
        return self

    def upsert(self, rows, **_):
        self.op, self.arg = "upsert", rows if isinstance(rows, list) else [rows]
        return self

    def execute(self):
        if self.op == "upsert":
            for row in self.arg:
                key = row.get("id") or row.get("key")
                self.table[key] = {**self.table.get(key, {}), **copy.deepcopy(row)}
            return types.SimpleNamespace(data=self.arg)
        hit = [r for r in self.table.values() if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(copy.deepcopy(self.arg))
        return types.SimpleNamespace(data=copy.deepcopy(hit))


class _Sb:
    def __init__(self, *rows: dict) -> None:
        self.tables: dict[str, dict] = {"triage_items": {r["id"]: copy.deepcopy(r) for r in rows}}

    def table(self, name):
        return _Query(self.tables.setdefault(name, {}))

    def add(self, row: dict) -> None:
        self.tables["triage_items"][row["id"]] = copy.deepcopy(row)

    def payload(self, tid: str) -> dict:
        return self.tables["triage_items"][tid]["payload"]


def pool(sb: _Sb, *, dry_run: bool = True) -> list[str]:
    with mock.patch.object(ma, "_sb", return_value=sb), mock.patch.dict(
        os.environ, {"JARVIS_MAIL_ACTION_STAR_CHECK": "0"}
    ):
        rows, _stats = ma.load_pending_from_supabase(limit=5, dry_run=dry_run)
    return [r["id"] for r in rows]


class SameMailTwinTests(unittest.TestCase):
    def test_gha_and_mac_rows_of_same_mail_are_twins(self):
        self.assertTrue(ma.same_mail_twin(gha_row(), mac_row()))
        self.assertTrue(ma.same_mail_twin(mac_row(), gha_row()))

    def test_followup_reply_with_same_subject_is_not_twin(self):
        # 同じ件名の続きの返信（受信の分が違う・本文も違う）
        reply = mac_row(
            id="cccc00000003",
            subject="Re: " + SUBJECT,
            received_at="2026/12/27 09:02",
            original_body="ご返信ありがとうございます。では工期を一週間後ろにずらして進めます。よろしくお願いします。",
        )
        self.assertFalse(ma.same_mail_twin(gha_row(), reply))
        # 件名が完全に同じでも、分が違えば別のメール
        later = mac_row(id="cccc00000004", received_at="2026/12/26 15:40")
        self.assertFalse(ma.same_mail_twin(gha_row(), later))

    def test_same_subject_same_minute_but_other_body_is_not_twin(self):
        # 同じ分に同じ件名で届いた別の送信（冒頭は定型で同じ・中身が違う）
        other = mac_row(
            id="cccc00000005",
            original_body=(
                "いつもお世話になっております。\nサンプル管理の見本です。\n\n"
                "別棟の外壁の件で、現地確認の日程候補を三つお送りします。ご都合をお知らせください。\n"
            ),
        )
        self.assertFalse(ma.same_mail_twin(gha_row(), other))

    def test_two_different_gmail_ids_are_not_twins(self):
        other = gha_row(id="gha-aaaa00000009", gmail_message_id="19b0000000000009")
        self.assertFalse(ma.same_mail_twin(gha_row(), other))

    def test_empty_or_short_body_is_not_judged(self):
        self.assertFalse(ma.same_mail_twin(gha_row(), mac_row(original_body="")))
        self.assertFalse(ma.same_mail_twin(gha_row(original_body="短い"), mac_row(original_body="短い")))

    def test_chat_rows_are_out_of_scope(self):
        self.assertFalse(ma.same_mail_twin(gha_row(kind="chat"), mac_row(kind="chat")))


class DedupeInSameRunTests(unittest.TestCase):
    def test_same_run_keeps_one_card_with_gmail_id(self):
        rows = [dict(mac_row(), _score=60), dict(gha_row(), _score=40)]
        out, dropped = ma.dedupe_candidates(rows)
        self.assertEqual(dropped, 1)
        self.assertEqual([r["id"] for r in out], ["gha-aaaa00000001"])

    def test_same_run_keeps_followup_as_separate_card(self):
        reply = mac_row(
            id="cccc00000003",
            subject="Re: " + SUBJECT,
            received_at="2026/12/27 09:02",
            original_body="ご返信ありがとうございます。では工期を一週間後ろにずらして進めます。よろしくお願いします。",
        )
        out, dropped = ma.dedupe_candidates([gha_row(), mac_row(), reply])
        self.assertEqual(dropped, 1)
        self.assertEqual(sorted(r["id"] for r in out), ["cccc00000003", "gha-aaaa00000001"])


class PostedTwinAcrossRunsTests(unittest.TestCase):
    """12/27 朝の再現: 05:05 に GHA の行を出す → 05:07 に Mac の行が入る → 05:10 の回。"""

    def test_mac_row_after_gha_card_is_not_posted_again(self):
        sb = _Sb(gha_row())
        self.assertEqual(pool(sb), ["gha-aaaa00000001"])  # 05:05 の回
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0",
                       digest_channel="C1", digest_ts="0.9")

        sb.add(mac_row())  # 05:07 Mac の取込
        self.assertEqual(pool(sb), [])  # 05:10 の回: 出さない

    def test_mac_row_gets_sibling_mark_without_digest(self):
        sb = _Sb(gha_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0",
                       digest_channel="C1", digest_ts="0.9")
        sb.add(mac_row())
        self.assertEqual(pool(sb, dry_run=False), [])
        pl = sb.payload("bbbb00000002")
        self.assertEqual(pl["slack_ma_dedupe_sibling_of"], "gha-aaaa00000001")
        self.assertEqual(pl["slack_ma_ts"], "1.0")
        self.assertTrue(pl["slack_ma_posted_at"])
        # ダイジェストの鍵は写さない（見送り後のダイジェストに同じ件が残らない）
        self.assertNotIn("slack_ma_digest_ts", pl)
        self.assertEqual(sb.tables["triage_items"]["bbbb00000002"]["status"], "pending")

    def test_dry_run_does_not_write(self):
        sb = _Sb(gha_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0")
        sb.add(mac_row())
        before = copy.deepcopy(sb.payload("bbbb00000002"))
        self.assertEqual(pool(sb, dry_run=True), [])
        self.assertEqual(sb.payload("bbbb00000002"), before)

    def test_twin_handled_on_card_still_hides_mac_row(self):
        # 片方（GHA の行）を見送った後に Mac の行が入っても、もう1枚は出さない
        sb = _Sb(gha_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0")
        sb.tables["triage_items"]["gha-aaaa00000001"]["status"] = "skipped"
        sb.add(mac_row())
        self.assertEqual(pool(sb), [])

    def test_followup_reply_is_still_posted(self):
        sb = _Sb(gha_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0")
        reply = mac_row(
            id="cccc00000003",
            subject="Re: " + SUBJECT,
            received_at="2026/12/27 09:02",
            original_body="ご返信ありがとうございます。では工期を一週間後ろにずらして進めます。よろしくお願いします。",
        )
        same_subject_later = mac_row(id="cccc00000004", received_at="2026/12/26 15:40")
        sb.add(reply)
        sb.add(same_subject_later)
        self.assertEqual(sorted(pool(sb)), ["cccc00000003", "cccc00000004"])

    def test_unposted_twin_does_not_hide(self):
        # 双子の片方が出ていない（印なし）なら、同じ回の重複よけだけで1枚にする
        sb = _Sb(gha_row(), mac_row())
        self.assertEqual(pool(sb), ["gha-aaaa00000001"])

    def test_repost_env_skips_twin_check(self):
        sb = _Sb(gha_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0")
        sb.add(mac_row())
        with mock.patch.dict(os.environ, {"JARVIS_MAIL_ACTION_REPOST": "1"}):
            # 出し直しの指定では双子の照合をしない（同じ回の重複よけで1枚）
            self.assertEqual(pool(sb), ["gha-aaaa00000001"])


class MarkPostedStampsTwinTests(unittest.TestCase):
    def test_posting_gha_row_marks_pending_mac_twin(self):
        sb = _Sb(gha_row(), mac_row())
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0",
                       digest_channel="C1", digest_ts="0.9")
        pl = sb.payload("bbbb00000002")
        self.assertEqual(pl["slack_ma_dedupe_sibling_of"], "gha-aaaa00000001")
        self.assertNotIn("slack_ma_digest_ts", pl)

    def test_posting_does_not_mark_other_mail(self):
        other = mac_row(
            id="cccc00000005",
            original_body=(
                "いつもお世話になっております。\nサンプル管理の見本です。\n\n"
                "別棟の外壁の件で、現地確認の日程候補を三つお送りします。ご都合をお知らせください。\n"
            ),
        )
        sb = _Sb(gha_row(), other)
        ma.mark_posted(sb, "gha-aaaa00000001", slack_channel="C1", slack_ts="1.0")
        self.assertNotIn("slack_ma_posted_at", sb.payload("cccc00000005"))
        self.assertEqual(pool(sb), ["cccc00000005"])

    def test_posting_mac_row_marks_gha_twin(self):
        sb = _Sb(gha_row(), mac_row())
        ma.mark_posted(sb, "bbbb00000002", slack_channel="C1", slack_ts="2.0")
        self.assertEqual(sb.payload("gha-aaaa00000001")["slack_ma_dedupe_sibling_of"], "bbbb00000002")


if __name__ == "__main__":
    unittest.main()
