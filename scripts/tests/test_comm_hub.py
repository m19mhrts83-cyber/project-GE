#!/usr/bin/env python3
"""コミュニケーション台帳（comm hub）Phase 0/1 のテスト（ネットワーク不要）。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_comm_hub as hub  # noqa: E402
import jarvis_gha_partner_triage as pt  # noqa: E402
import jarvis_kurashift_re_inquiry_channel as channel  # noqa: E402
from jarvis_night_triage import find_unreplied, parse_yoritoori_text  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")

# 自分の見分けは見本の設定（架空の値）で動かす。本物の設定は読まない
_CHANNEL_CONFIG = mock.patch.object(channel, "_config_cache", channel.load_config(REPO / channel.CONFIG_EXAMPLE))
setUpModule = _CHANNEL_CONFIG.start
tearDownModule = _CHANNEL_CONFIG.stop


def _md(now: datetime) -> str:
    t1 = (now - timedelta(days=2)).strftime("%Y/%m/%d %H:%M")
    t2 = (now - timedelta(days=1)).strftime("%Y/%m/%d %H:%M")
    t3 = (now - timedelta(days=60)).strftime("%Y/%m/%d %H:%M")
    return f"""# ミニテック やり取りメモ

## やり取り（時系列）

### {t2}｜ミニテック｜相手から返信｜Re: 201号室 エアコン不具合

**件名**: Re: 201号室 エアコン不具合
松野様

お世話になっております。ミニテック林です。
エアコン交換の見積が届きました。ご確認ください。

---

### {t1}｜ミニテック｜自分から送信｜201号室 エアコン不具合

**件名**: 201号室 エアコン不具合
ミニテック
林 様

お世話になっております。松野です。
201号室のエアコンが故障しました。

---

### {t3}｜ミニテック｜相手から返信（Chatwork・管理G）｜定期清掃のご報告

清掃完了しました。
"""


class PartyTests(unittest.TestCase):
    def test_party_row_kind_and_must_check(self):
        row = hub.party_row(
            {
                "folder": "102_ミニテック",
                "name": "ミニテック",
                "emails": ["Hayashi@Minitech.co.jp"],
                "email_domains": ["minitech.co.jp"],
                "contact": "林",
            },
            now="2026-11-04T00:00:00+09:00",
        )
        assert row is not None
        self.assertEqual(row["party_id"], "partner:102_ミニテック")
        self.assertEqual(row["kind"], "mgmt")
        self.assertTrue(row["must_check"])
        self.assertEqual(row["emails"], ["hayashi@minitech.co.jp"])

    def test_kind_by_folder_prefix(self):
        self.assertEqual(hub.kind_for_folder("P806_神大家AI推進"), "club")
        self.assertEqual(hub.kind_for_folder("519_Kneesbee税理士法人"), "finance")
        self.assertEqual(hub.kind_for_folder("618_入居者"), "tenant")
        self.assertEqual(hub.kind_for_folder("misc"), "other")

    def test_folder_required(self):
        self.assertIsNone(hub.party_row({"name": "x"}, now=""))

    def test_repo_contact_yaml_loads(self):
        # 連絡先は非公開リポ project-GE-private にある（2026-11-14）。Mac と写しを重ねた環境だけで確かめる
        path = hub.REPO_PARTNER_BASE / "000_共通" / "連絡先一覧.yaml"
        if not path.exists():
            self.skipTest("連絡先一覧.yaml は非公開リポ側（公開 checkout には無い）")
        partners = hub.load_contact_partners(path)
        self.assertGreater(len(partners), 10)
        self.assertTrue(all(hub.party_row(p, now="") for p in partners if p.get("folder")))


class ItemTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(JST)
        self.rows = hub.items_from_md_text(
            _md(self.now),
            "102_ミニテック",
            "ミニテック",
            recent_cutoff=self.now - timedelta(days=14),
        )
        self.by_subject = {r["subject"]: r for r in self.rows}

    def test_three_items(self):
        self.assertEqual(len(self.rows), 3)

    def test_inbound_recent_is_new(self):
        r = self.by_subject["Re: 201号室 エアコン不具合"]
        self.assertEqual(r["channel"], "gmail")
        self.assertEqual(r["direction"], "inbound")
        self.assertEqual(r["work_status"], "new")
        self.assertEqual(r["category"], "partner")
        self.assertEqual(r["ingest_status"], "ready")
        self.assertEqual(r["party_id"], "partner:102_ミニテック")
        self.assertIn("ミニテック｜102_ミニテック｜gmail｜相手→自分", r["context_header"])
        self.assertTrue(r["source_ref"]["path"].endswith("102_ミニテック/5.やり取り.md"))

    def test_outbound_is_done(self):
        r = self.by_subject["201号室 エアコン不具合"]
        self.assertEqual(r["direction"], "outbound")
        self.assertEqual(r["work_status"], "done")

    def test_old_chatwork_is_done(self):
        r = next(x for x in self.rows if x["channel"] == "chatwork")
        self.assertEqual(r["work_status"], "done")
        self.assertTrue(r["thread_key"].startswith("102_ミニテック|Chatwork|"))

    def test_self_reply_label_is_outbound(self):
        e = {
            "folder": "907_Raimo代理店",
            "partner_name": "Raimo",
            "received_at": "2026/10/01 10:00",
            "channel": "自分から返信",
            "summary": "s",
            "subject": "件名",
            "body": "本文",
        }
        self.assertEqual(hub.item_from_md_entry(e)["direction"], "outbound")

    def test_external_id_stable(self):
        again = hub.items_from_md_text(_md(self.now), "102_ミニテック", "ミニテック")
        self.assertEqual(
            sorted(r["external_id"] for r in self.rows),
            sorted(r["external_id"] for r in again),
        )

    def test_unparseable_date_skipped(self):
        self.assertIsNone(hub.item_from_md_entry({"received_at": "不明", "channel": ""}))

    def test_candidate_maps_to_same_dedupe_key(self):
        """111 の未返信候補から、同じ台帳行の dedupe_key が引けること。"""
        entries = parse_yoritoori_text(_md(self.now), "102_ミニテック", "ミニテック")
        cands = find_unreplied(entries, 14)
        self.assertEqual(len(cands), 1)
        c = cands[0]
        crow = hub.item_from_md_entry({**c, "channel": c.get("channel_raw") or c.get("channel")})
        target = self.by_subject["Re: 201号室 エアコン不具合"]
        self.assertEqual(hub.dedupe_key(crow), hub.dedupe_key(target))

    def test_double_entry_collapsed(self):
        """同日時・同本文で「自分から送信」と誤ラベルの「相手から返信」が並ぶ分は1行。"""
        body = "例示設備 担当 様\nお世話になっております。見本です。\n共用部アンペア変更の立ち会い完了のご連絡です。\n"
        md = (
            "### 2026/10/11 07:58｜ミニテック｜自分から送信｜アンペア変更\n\n**件名**: アンペア変更\n" + body + "\n---\n\n"
            "### 2026/10/11 07:58｜ミニテック｜相手から返信｜アンペア変更\n\n**件名**: アンペア変更\n" + body + "\n---\n"
        )
        rows = hub.items_from_md_text(md, "102_ミニテック", "ミニテック")
        self.assertEqual(len(rows), 1)

    def test_dedupe_key_ignores_timezone_format(self):
        a = {"party_id": "p", "channel": "gmail", "direction": "inbound",
             "occurred_at": "2026-10-11T07:58:00+09:00", "body_text": "本 文"}
        b = {**a, "occurred_at": "2026-10-10T22:58:00+00:00", "body_text": "本文"}
        self.assertEqual(hub.dedupe_key(a), hub.dedupe_key(b))

    def test_find_duplicate_ids_keeps_oldest(self):
        base = {"party_id": "p", "channel": "gmail", "direction": "outbound",
                "occurred_at": "2026-10-11T07:58:00+09:00", "body_text": "x"}
        rows = [
            {**base, "id": "b", "created_at": "2026-11-04T10:00:02+00:00"},
            {**base, "id": "a", "created_at": "2026-11-04T10:00:01+00:00"},
            {**base, "id": "c", "created_at": "2026-11-04T10:00:03+00:00", "body_text": "y"},
        ]
        self.assertEqual(hub.find_duplicate_ids(rows), ["b"])


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.op, self.payload, self.filters = db, table, None, None, []

    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def upsert(self, rows, **kw):
        self.op, self.payload, self.kw = "upsert", rows, kw
        return self

    def update(self, values):
        self.op, self.payload = "update", values
        return self

    def in_(self, col, vals):
        self.filters.append(("in", col, list(vals)))
        return self

    def gte(self, col, val):
        self.filters.append(("gte", col, val))
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, start, end):
        self.rng = (start, end)
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters.append(("eq", col, val))
        return self

    def is_(self, col, val):
        self.filters.append(("is", col, None if val == "null" else val))
        return self

    def _match(self, row):
        for kind, col, val in self.filters:
            if kind == "in" and row.get(col) not in val:
                return False
            if kind == "eq" and row.get(col) != val:
                return False
            if kind == "is" and row.get(col) is not val:
                return False
            if kind == "gte" and str(row.get(col)) < str(val):
                return False
        return True

    def execute(self):
        rows = self.db.setdefault(self.table, [])
        if self.op == "upsert":
            for r in self.payload:
                if self.table == "comm_items":
                    key = (r["channel"], r["account"], r["external_id"])
                    if any((x["channel"], x["account"], x["external_id"]) == key for x in rows):
                        continue
                    r = {**r, "id": f"uuid-{len(rows) + 1}"}
                rows.append(dict(r))
            return _Result(self.payload)
        if self.op == "update":
            hit = [r for r in rows if self._match(r)]
            for r in hit:
                r.update(self.payload)
            return _Result(hit)
        if self.op == "delete":
            hit = [r for r in rows if self._match(r)]
            rows[:] = [r for r in rows if r not in hit]
            return _Result(hit)
        out = [r for r in rows if self._match(r)]
        if getattr(self, "rng", None):
            out = out[self.rng[0] : self.rng[1] + 1]
        return _Result(out)


class _FakeSB:
    def __init__(self):
        self.db: dict[str, list] = {}

    def table(self, name):
        return _Query(self.db, name)


class Phase1SyncTests(unittest.TestCase):
    def test_sync_links_and_marks_needs_reply(self):
        now = datetime.now(JST)
        entries = parse_yoritoori_text(_md(now), "102_ミニテック", "ミニテック")
        cands = find_unreplied(entries, 14)
        row = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
        assert row is not None
        sb = _FakeSB()
        with mock.patch.object(hub, "client", return_value=sb):
            n = pt.comm_hub_sync(entries, [(cands[0], row)], lookback_days=14)
        # 60日前の Chatwork は30日窓の外
        self.assertEqual(len(sb.db["comm_items"]), 2)
        self.assertEqual(n, 2)
        self.assertTrue(row["comm_item_id"].startswith("uuid-"))
        target = next(r for r in sb.db["comm_items"] if r["id"] == row["comm_item_id"])
        self.assertEqual(target["work_status"], "needs_reply")
        self.assertEqual(sb.db["comm_links"][0]["target_id"], row["id"])
        # 名簿にない party は自動で足される（FK 落ち防止）
        self.assertEqual(sb.db["comm_parties"][0]["party_id"], "partner:102_ミニテック")

    def test_second_run_keeps_closed_status(self):
        now = datetime.now(JST)
        entries = parse_yoritoori_text(_md(now), "102_ミニテック", "ミニテック")
        cands = find_unreplied(entries, 14)
        sb = _FakeSB()
        with mock.patch.object(hub, "client", return_value=sb):
            row = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
            pt.comm_hub_sync(entries, [(cands[0], row)], lookback_days=14)
            for r in sb.db["comm_items"]:
                if r["id"] == row["comm_item_id"]:
                    r["work_status"] = "done"  # 人が閉じた
            row2 = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
            pt.comm_hub_sync(entries, [(cands[0], row2)], lookback_days=14)
        self.assertEqual(len(sb.db["comm_items"]), 2)  # 重複しない
        target = next(r for r in sb.db["comm_items"] if r["id"] == row2["comm_item_id"])
        self.assertEqual(target["work_status"], "done")


class CloseResolvedTests(unittest.TestCase):
    def _sb(self):
        sb = _FakeSB()
        sb.db["comm_items"] = [
            {"id": "i1", "work_status": "needs_reply", "party_id": "p", "subject": "送った"},
            {"id": "i2", "work_status": "needs_reply", "party_id": "p", "subject": "見送り"},
            {"id": "i3", "work_status": "needs_reply", "party_id": "p", "subject": "まだ"},
            {"id": "i4", "work_status": "needs_reply", "party_id": "p", "subject": "つながり無し"},
            {"id": "i5", "work_status": "needs_reply", "party_id": "p", "subject": "triage 行が無い"},
            {"id": "i6", "work_status": "needs_reply", "party_id": "p", "subject": "混在"},
            {"id": "i7", "work_status": "done", "party_id": "p", "subject": "逆向き"},
        ]
        sb.db["triage_items"] = [
            {"id": "t1", "status": "sent", "lane": "partner", "comm_item_id": "i1"},
            {"id": "t2", "status": "skipped", "lane": "partner", "comm_item_id": None},
            {"id": "t3", "status": "pending", "lane": "general", "comm_item_id": None},
            {"id": "t6a", "status": "skipped", "lane": "partner", "comm_item_id": None},
            {"id": "t6b", "status": "todoist", "lane": "partner", "comm_item_id": None},
            {"id": "t7", "status": "pending", "lane": "partner", "comm_item_id": "i7"},
        ]
        sb.db["comm_links"] = [
            {"item_id": "i2", "target_type": "triage_item", "target_id": "t2"},
            {"item_id": "i3", "target_type": "triage_item", "target_id": "t3"},
            {"item_id": "i5", "target_type": "triage_item", "target_id": "gone"},
            {"item_id": "i6", "target_type": "triage_item", "target_id": "t6a"},
            {"item_id": "i6", "target_type": "triage_item", "target_id": "t6b"},
        ]
        return sb

    def _ws(self, sb):
        return {r["id"]: r["work_status"] for r in sb.db["comm_items"]}

    def test_resolved_work_status(self):
        self.assertEqual(hub.resolved_work_status(["sent"]), "done")
        self.assertEqual(hub.resolved_work_status(["skipped", "todoist"]), "done")
        self.assertEqual(hub.resolved_work_status(["skipped", "info"]), "no_action")
        self.assertIsNone(hub.resolved_work_status(["skipped", "pending"]))
        self.assertIsNone(hub.resolved_work_status(["missing"]))
        self.assertIsNone(hub.resolved_work_status([]))

    def test_dry_run_does_not_write(self):
        sb = self._sb()
        st = hub.close_resolved(sb, apply=False)
        self.assertEqual((st["to_done"], st["to_no_action"]), (2, 1))
        self.assertEqual(set(self._ws(sb).values()), {"needs_reply", "done"})
        self.assertEqual(self._ws(sb)["i1"], "needs_reply")

    def test_apply_closes_only_fully_closed(self):
        sb = self._sb()
        hub.close_resolved(sb, apply=True)
        ws = self._ws(sb)
        self.assertEqual(ws["i1"], "done")  # sent（comm_item_id 経由）
        self.assertEqual(ws["i2"], "no_action")  # skipped（comm_links 経由）
        self.assertEqual(ws["i6"], "done")  # skipped + todoist
        self.assertEqual(ws["i3"], "needs_reply")  # general の pending は残す
        self.assertEqual(ws["i4"], "needs_reply")  # つながり無しは触らない
        self.assertEqual(ws["i5"], "needs_reply")  # triage 行が見つからないものは触らない
        self.assertEqual(ws["i7"], "done")  # close_resolved 単体では逆向きは直さない

    def test_link_pending_runs_close(self):
        sb = self._sb()
        st = hub.link_pending(sb, apply=True)
        self.assertEqual((st["closed_done"], st["closed_no_action"]), (2, 1))
        self.assertEqual(self._ws(sb)["i2"], "no_action")
        # 逆向き（t7 が pending・i7 が done）は台帳を needs_reply に戻して揃える
        self.assertEqual((st["reverse"], st["reopened"]), (1, 1))
        self.assertEqual(self._ws(sb)["i7"], "needs_reply")

    def test_reopen_reverse_dry_run_and_protected_states(self):
        sb = self._sb()
        sb.db["comm_items"].append({"id": "i8", "work_status": "waiting", "party_id": "p", "subject": "待ち"})
        sb.db["triage_items"].append({"id": "t8", "status": "pending", "lane": "partner", "comm_item_id": "i8"})
        st = hub.reopen_reverse(sb, apply=False)
        self.assertEqual((st["reverse"], st["would_reopen"], st["reopened"]), (2, 1, 0))
        self.assertEqual(self._ws(sb)["i7"], "done")
        hub.reopen_reverse(sb, apply=True)
        self.assertEqual(self._ws(sb)["i7"], "needs_reply")
        self.assertEqual(self._ws(sb)["i8"], "waiting")  # 人の途中判断は触らない

    def test_reconcile_details_lists_ids(self):
        c, d = hub.reconcile_details(self._sb())
        self.assertEqual(d["reverse"], ["t7↔i7"])
        self.assertEqual(d["stale"], ["i1", "i2", "i6"])
        lines = hub.format_mismatch_ids(d)
        self.assertTrue(lines[0].startswith("逆向き(triage↔台帳): t7↔i7"))
        text = hub.reconcile_slack_text(c, source="gha", last_write=None, detail=d)
        self.assertIn("4 逆向き(triage↔台帳): t7↔i7", text)
        ok_c = {"a": 1, "b": 1, "b_general": 0, "a_unlinked": 0, "stale": 0, "reverse": 0}
        self.assertEqual(len(hub.reconcile_slack_text(ok_c, source="gha", last_write=None, detail=d).splitlines()), 3)

    def test_dangling_links(self):
        sb = self._sb()
        self.assertEqual(hub.dangling_links(sb), [{"item_id": "i5", "target_id": "gone"}])

    def test_link_items_skips_dangling(self):
        sb = self._sb()
        n = hub.link_items(sb, [
            {"item_id": "i1", "target_type": "triage_item", "target_id": "t1"},
            {"item_id": "i1", "target_type": "triage_item", "target_id": "nothing"},
            {"item_id": "i1", "target_type": "todoist_task", "target_id": "x"},
        ])
        self.assertEqual(n, 2)
        targets = {l["target_id"] for l in sb.db["comm_links"] if l["item_id"] == "i1"}
        self.assertEqual(targets, {"t1", "x"})

    def test_close_pair_closes_both_sides(self):
        sb = self._sb()
        r = hub.close_pair(sb, "t7", "skipped", apply=False)
        self.assertEqual(r["item_ids"], ["i7"])
        self.assertEqual(next(t for t in sb.db["triage_items"] if t["id"] == "t7")["status"], "pending")
        hub.close_pair(sb, "t7", "skipped", apply=True)
        self.assertEqual(next(t for t in sb.db["triage_items"] if t["id"] == "t7")["status"], "skipped")
        self.assertEqual(self._ws(sb)["i7"], "no_action")
        self.assertFalse(hub.close_pair(sb, "nope", "sent", apply=True)["ok"])

    def test_reconcile_counts(self):
        c = hub.reconcile_counts(self._sb())
        self.assertEqual(c["a"], 1)  # t7（partner の pending）
        self.assertEqual(c["b"], 0)  # partner の pending につながる needs_reply は無い
        self.assertEqual(c["b_general"], 1)  # i3（general の pending）
        self.assertEqual(c["stale"], 3)
        self.assertEqual(c["unlinked"], 1)
        self.assertEqual(c["reverse"], 1)  # t7 → i7 は done
        self.assertFalse(hub.reconcile_ok(c))
        self.assertTrue(hub.reconcile_ok({"a": 2, "b": 2, "a_unlinked": 0, "stale": 0, "reverse": 0}))


class DeferredLinkTests(unittest.TestCase):
    def test_comm_hub_sync_defers_links_until_after_push(self):
        now = datetime.now(JST)
        entries = parse_yoritoori_text(_md(now), "102_ミニテック", "ミニテック")
        cands = find_unreplied(entries, 14)
        row = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
        sb = _FakeSB()
        out: list = []
        with mock.patch.object(hub, "client", return_value=sb):
            pt.comm_hub_sync(entries, [(cands[0], row)], lookback_days=14, links_out=out)
        self.assertEqual(sb.db.get("comm_links", []), [])  # push 前は書かない
        self.assertEqual(out[0]["target_id"], row["id"])
        # push されなかった（双子トリガーで弾かれた）行へのリンクは書かれない
        self.assertEqual(hub.link_items(sb, out), 0)
        sb.db["triage_items"] = [{"id": row["id"], "status": "pending"}]
        self.assertEqual(hub.link_items(sb, out), 1)


class TwinLinkTests(unittest.TestCase):
    """GHA の id（gha-p-…）を指すリンクを、同じメールの Mac 行（ハッシュだけの id）に読み替える。"""

    def _sb(self):
        sb = _FakeSB()
        sb.db["comm_items"] = [
            {"id": "i1", "work_status": "needs_reply", "party_id": "p", "subject": "送信済み"},
            {"id": "i2", "work_status": "needs_reply", "party_id": "p", "subject": "Todoist 起票済み"},
            {"id": "i3", "work_status": "needs_reply", "party_id": "p", "subject": "まだ"},
            {"id": "i4", "work_status": "needs_reply", "party_id": "p", "subject": "双子も無い"},
        ]
        sb.db["triage_items"] = [
            {"id": "aaa111", "status": "sent", "lane": "partner", "comm_item_id": None},
            {"id": "bbb222", "status": "todoist", "lane": "partner", "comm_item_id": None},
            {"id": "ccc333", "status": "pending", "lane": "partner", "comm_item_id": None},
        ]
        sb.db["comm_links"] = [
            {"item_id": "i1", "target_type": "triage_item", "target_id": "gha-p-aaa111"},
            {"item_id": "i2", "target_type": "triage_item", "target_id": "gha-p-bbb222"},
            {"item_id": "i3", "target_type": "triage_item", "target_id": "gha-cw-ccc333"},
            {"item_id": "i4", "target_type": "triage_item", "target_id": "gha-p-zzz999"},
        ]
        return sb

    def test_twin_ids(self):
        self.assertEqual(hub.triage_twin_ids("gha-p-abc"), ["abc", "gha-abc", "gha-cw-abc"])
        self.assertEqual(hub.triage_twin_ids("abc"), ["gha-abc", "gha-p-abc", "gha-cw-abc"])

    def test_close_resolved_follows_twin(self):
        sb = self._sb()
        hub.close_resolved(sb, apply=True)
        ws = {r["id"]: r["work_status"] for r in sb.db["comm_items"]}
        self.assertEqual(ws["i1"], "done")
        self.assertEqual(ws["i2"], "done")
        self.assertEqual(ws["i3"], "needs_reply")  # 双子が pending なら残す
        self.assertEqual(ws["i4"], "needs_reply")  # 双子も無ければ触らない

    def test_reconcile_counts_twin_pending_as_b(self):
        c = hub.reconcile_counts(self._sb())
        self.assertEqual(c["b"], 1)  # i3 → ccc333（partner の pending）
        self.assertEqual(c["stale"], 2)  # i1・i2 は閉じ残しとして見える


class DedupeSyncTests(unittest.TestCase):
    def test_existing_variant_with_other_external_id_not_reinserted(self):
        now = datetime.now(JST)
        entries = parse_yoritoori_text(_md(now), "102_ミニテック", "ミニテック")
        cands = find_unreplied(entries, 14)
        row = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
        sb = _FakeSB()
        with mock.patch.object(hub, "client", return_value=sb):
            pt.comm_hub_sync(entries, [(cands[0], row)], lookback_days=14)
            before = len(sb.db["comm_items"])
            # DB 側の外部IDだけ別表記（二重記載の別見出し）にしても、新しい行は増えない
            for r in sb.db["comm_items"]:
                r["external_id"] = "md:other-" + r["external_id"]
                r["source_ref"] = {"source": "yoritoori_md"}
            row2 = pt.row_from_candidate(cands[0], pt.heuristic_judge(cands[0]))
            pt.comm_hub_sync(entries, [(cands[0], row2)], lookback_days=14)
        self.assertEqual(len(sb.db["comm_items"]), before)
        self.assertTrue(row2["comm_item_id"].startswith("uuid-"))


class MainSoftFailTests(unittest.TestCase):
    def test_comm_failure_does_not_block_push(self):
        now = datetime.now(JST)
        entries = parse_yoritoori_text(_md(now), "102_ミニテック", "ミニテック")

        def fake_cands(*, lookback_days, max_partners, collect=None):
            if collect is not None:
                collect.extend(entries)
            return find_unreplied(entries, lookback_days)

        pushed = {}

        def fake_push(rows):
            pushed["rows"] = rows
            return len(rows)

        with mock.patch.object(pt, "candidates_from_partners", fake_cands), mock.patch.object(
            pt, "push_rows", fake_push
        ), mock.patch.object(hub, "client", side_effect=RuntimeError("no tables")):
            rc = pt.main(["--push"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(pushed["rows"]), 1)
        self.assertNotIn("comm_item_id", pushed["rows"][0])

    def test_disabled_by_flag(self):
        with mock.patch.object(pt, "candidates_from_partners", return_value=[]), mock.patch.object(
            pt, "push_rows", return_value=0
        ), mock.patch.object(pt, "comm_hub_sync") as sync:
            pt.main(["--push", "--no-comm-hub"])
        sync.assert_not_called()


class _FakeRpc:
    def __init__(self, calls, data):
        self.calls, self.data = calls, data

    def execute(self):
        class R:
            pass

        r = R()
        r.data = self.data
        return r


class _FakeCtxSB:
    def __init__(self):
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        if params.get("p_query"):
            return _FakeRpc(self.calls, [
                {"id": "a", "occurred_at": "2026-10-20T01:00:00+00:00",
                 "direction": "outbound", "subject": "ゴミ出しの件"},
            ])
        return _FakeRpc(self.calls, [
            {"id": "a", "occurred_at": "2026-10-20T01:00:00+00:00",
             "direction": "outbound", "subject": "ゴミ出しの件"},
            {"id": "b", "occurred_at": "2026-10-10T01:00:00+00:00",
             "direction": "inbound", "subject": "アンペア変更"},
        ])


class RecentContextTest(unittest.TestCase):
  def test_keyword_then_recent(self):
    sb = _FakeCtxSB()
    out = hub.recent_context("P102_ミニテック", "Re: ゴミ出し", limit=2, sb=sb)
    self.assertEqual(out, ["2026-10-20 自分 ゴミ出しの件", "2026-10-10 相手 アンペア変更"])
    self.assertEqual(sb.calls[0][1]["p_party_ids"], ["partner:P102_ミニテック"])


  def test_soft_fail(self):
    class Boom:
        def rpc(self, *a, **k):
            raise RuntimeError("402")

    self.assertEqual(hub.recent_context("P102_ミニテック", "x", sb=Boom()), [])


if __name__ == "__main__":
    unittest.main()
