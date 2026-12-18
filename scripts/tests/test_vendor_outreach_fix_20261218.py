#!/usr/bin/env python3
"""業者開拓フォローの直し（2026-12-18 4者協議の決まり1〜5）の単体テスト。

ネットワーク・Mac・Slack・Supabase 不要。社名と URL は架空。

1. 束に補欠: 上限は「送れた数」。候補は上限の2倍渡し、送れた数が上限に届いたら止める。
   売買の指示の「スキップ分を別店で埋めない」をやめ、同じキューの次の社で埋める
2. 保留の出口: 「送って」と答えた社は --release-hold で翌日の束の先頭へ戻す（14日待ちに頼らない）
3. 保留の宛先: 理由を書く人は台帳の「最後に送った人」（Grok の決め打ちをやめる）
4. 上限: Phase 2 の上限 6（12/16 松野さん決定「全担当合計6」）が Phase の上限で削られない
5. フォームの止まり: 営業お断り＝skip、ロボット確認・Googleサインイン＝メール・電話へ回す印
"""
from __future__ import annotations

import argparse
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_kurashift_vendor_list as s2list  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402
from test_vendor_stall_hold_grace_20261130 import (  # noqa: E402
    LaneHarness,
    offered,
    texts,
    vendor,
)

BANTO = "<@U0CM0MLFBGT>"
HAWK = "<@U0CMQMUALDP>"


def batch_ids(body: str) -> list[str]:
    payload = json.loads(body[body.find("{") : body.rfind("}") + 1])
    return [v["id"] for v in payload.get("vendors") or []]


def batch_payload(body: str) -> dict:
    return json.loads(body[body.find("{") : body.rfind("}") + 1])


# ---------------------------------------------------------------------------
# 1. 束に補欠
# ---------------------------------------------------------------------------


class ReserveTests(unittest.TestCase):
    def _ledger(self, n: int) -> list[dict]:
        return [vendor(f"chubu-{i:03d}") for i in range(n)]

    def _payload(self, ledger, settings, **kw):
        with mock.patch.object(s2list, "load_list", return_value={"settings": settings, "vendors": ledger}), \
             mock.patch.object(s2list, "next_pending", side_effect=lambda limit: list(ledger)[:limit]), \
             mock.patch.object(s2list, "enrich_vendor", side_effect=lambda v: dict(v)), \
             mock.patch.object(s2list, "contacted_snapshot", return_value=([], [], [])), \
             mock.patch.object(s2list, "load_form_contact", return_value={"name": "x"}):
            return s2list.build_batch_week_payload(batch_days=1, **kw)

    def test_phase2_limit_6_is_not_cut_to_5(self):
        self.assertEqual(
            s2list.outreach_phase_settings({"outreach_phase": 2, "daily_outreach_limit": 6}),
            (2, 6),
        )

    def test_candidates_are_twice_the_sent_limit(self):
        self.assertEqual(s2list.daily_candidate_limit(6), 12)
        self.assertTrue(9 <= s2list.daily_candidate_limit(6) <= 12)
        self.assertEqual(s2list.daily_candidate_limit(1), 2)

    def test_batch_has_reserves_for_one_day(self):
        p = self._payload(self._ledger(30), {"outreach_phase": 2, "daily_outreach_limit": 6})
        self.assertEqual(p["daily_limit"], 6)
        self.assertEqual(p["daily_candidates"], 12)
        self.assertEqual(p["daily_limit_counts"], "sent")
        self.assertEqual(len(p["vendors"]), 12, "1日分で上限6＋補欠6")

    def test_kickoff_counts_sent_and_fills_skips_from_queue(self):
        p = self._payload(self._ledger(30), {"outreach_phase": 2, "daily_outreach_limit": 6})
        text = s2list.grok_weekly_kickoff(p)
        self.assertNotIn("スキップ分を別店で埋めない", text)
        self.assertIn("送れた数が 6 社になったら止め", text)
        self.assertIn("同じキューの次の社（補欠）で埋める", text)
        self.assertIn("最大 12 社", text)
        self.assertIn("キューに無い店は足さない", text)
        self.assertIn("営業お断り", text)
        self.assertIn("迂回しない", text)

    def test_hawk_paste_no_longer_forbids_filling_skips(self):
        for rel in (
            "config/grok_vendor_outreach_bot_grok_paste.md",
            "config/grok_realestate_bucho_grok_paste.md",
        ):
            body = (REPO / rel).read_text(encoding="utf-8")
            self.assertFalse("スキップ分を別店で埋めない" in body, rel)
            self.assertFalse("skip 分を別店で埋める" in body, rel)


class SendResumeReserveTests(unittest.TestCase):
    def test_s9_send_resume_gives_reserve_and_says_sent_count(self):
        rows = [
            {"id": f"mgmt-{i}", "name": f"架空管理{i}", "channel": "email", "status": "pending"}
            for i in range(5)
        ]
        out_body: dict = {}

        def outbox(*, action, title, body, dry_run, priority="high"):
            out_body["b"] = body
            return {"ok": True}

        with mock.patch.object(runner, "load_s9", return_value={"settings": {"daily_outreach_limit": 1}, "vendors": rows}), \
             mock.patch.object(runner, "s9_next_pending", return_value=rows), \
             mock.patch.object(runner, "write_outbox_md", side_effect=outbox):
            r = runner.write_send_resume("s9", dry_run=False)
        self.assertEqual(r["vendor_ids"], ["mgmt-0", "mgmt-1"], "上限1＋補欠1")
        self.assertIn("送れた数で **1社** まで", out_body["b"])
        self.assertIn("残りは補欠", out_body["b"])
        self.assertIn('"daily_limit_counts": "sent"', out_body["b"])


# ---------------------------------------------------------------------------
# 2. 保留の出口
# ---------------------------------------------------------------------------


class ReleaseHoldTests(LaneHarness):
    def test_release_clears_hold_and_puts_vendor_first_next_batch(self):
        ledger = [vendor("chubu-a"), vendor("chubu-b"), vendor("chubu-held")]
        state: dict = {"lanes": {"s2": {"last_batch_id": "2020-W01"}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-held", 24 * 3, 24 * 2)
        lst["held_consulted"] = {"chubu-held": "2026-12-13T00:00:00+00:00"}
        self.assertIn("chubu-held", runner.held_ids(lst))

        runner.release_holds(lst, ["chubu-held"], by="番頭さん")
        self.assertNotIn("chubu-held", runner.held_ids(lst), "14日を待たず保留から外れる")
        self.assertNotIn("chubu-held", lst["held_consulted"])
        self.assertEqual(lst["released"]["chubu-held"]["by"], "番頭さん")

        # 停滞していなくても、答えた社があれば次の実行で束を出す（先頭）
        r, ev = self.run_lane("s2", ledger, state, stale=False)
        body = texts(ev, "outbox")
        self.assertEqual(batch_ids(body)[0], "chubu-held")
        self.assertIn("【保留の出口】", body)
        self.assertNotIn("chubu-held", lst.get("released") or {}, "束に入れたら戻す印は消す")
        self.assertEqual(lst["offers"]["chubu-held"]["count"], 1, "渡した回数は数え直し")
        self.assertEqual(texts(ev, "consult"), "", "答えた社を保留の相談に再掲しない")

    def test_released_vendor_already_sent_is_dropped(self):
        ledger = [vendor("chubu-a"), vendor("chubu-done", "contacted")]
        state: dict = {"lanes": {"s2": {}}}
        lst = state["lanes"]["s2"]
        runner.release_holds(lst, ["chubu-done"], by="松野さん")
        with mock.patch.object(runner, "load_s2", return_value={"vendors": ledger}):
            self.assertEqual(runner.released_pending_ids("s2", lst), [])
        self.assertEqual(lst["released"], {})

    def test_s9_release_triggers_send_resume_with_vendor_first(self):
        ledger = [
            vendor("mgmt-a", channel="email"),
            vendor("mgmt-held", channel="email"),
        ]
        state: dict = {"lanes": {"s9": {}}}
        lst = state["lanes"]["s9"]
        offered(lst, "mgmt-held", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["mgmt-held"], by="番頭さん")
        r, ev = self.run_lane("s9", ledger, state, stale=False)
        ids = batch_ids(texts(ev, "outbox"))
        self.assertEqual(ids[0], "mgmt-held")
        self.assertEqual(r["refill"]["mode"], "send_resume")

    def test_lane_for_vendor_id(self):
        self.assertEqual(runner.lane_for_vendor_id("mgmt-x"), "s9")
        self.assertEqual(runner.lane_for_vendor_id("repair-x"), "s4")
        self.assertEqual(runner.lane_for_vendor_id("chubu-001"), "s2")


class ReleaseCliTests(unittest.TestCase):
    def _args(self, **kw):
        base = dict(release_hold="", release_by="", lane="all", apply=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_requires_by(self):
        self.assertEqual(runner.run_release(args=self._args(release_hold="chubu-a")), 2)

    def test_apply_saves_state_by_lane(self):
        saved: dict = {}
        with mock.patch.object(runner, "load_state", return_value={"lanes": {}}), \
             mock.patch.object(runner, "save_state", side_effect=lambda s: saved.update(s)):
            rc = runner.run_release(
                args=self._args(release_hold="chubu-a,mgmt-b", release_by="番頭さん", apply=True)
            )
        self.assertEqual(rc, 0)
        self.assertIn("chubu-a", saved["lanes"]["s2"]["released"])
        self.assertIn("mgmt-b", saved["lanes"]["s9"]["released"])

    def test_dry_run_does_not_save(self):
        with mock.patch.object(runner, "load_state", return_value={"lanes": {}}), \
             mock.patch.object(runner, "save_state") as sv:
            runner.run_release(args=self._args(release_hold="chubu-a", release_by="松野さん"))
        sv.assert_not_called()


# ---------------------------------------------------------------------------
# 3. 保留の宛先
# ---------------------------------------------------------------------------


class LastSenderTests(LaneHarness):
    def test_reads_latest_contacted_note(self):
        vendors = [
            {"id": "a", "contacted_at": "2026-12-13", "notes": "precheck メール 2026-12-13"},
            {"id": "b", "contacted_at": "2026-12-16", "notes": "precheck 2026-12-16 Banto代行"},
            {"id": "c", "status": "pending"},
        ]
        self.assertEqual(runner.ledger_last_sender(vendors), "番頭さん")

    def test_last_segment_wins(self):
        vendors = [{"id": "a", "contacted_at": "2026-12-16", "notes": "Banto代行 | 再送 hawk"}]
        self.assertEqual(runner.ledger_last_sender(vendors), "ホーク")

    def test_unknown_falls_back_to_lane_default(self):
        vendors = [{"id": "a", "contacted_at": "2026-12-16", "notes": "メール 2026-12-16"}]
        self.assertIsNone(runner.ledger_last_sender(vendors))
        self.assertEqual(runner.held_reason_writer("s9", vendors), "ホーク")
        self.assertEqual(runner.held_reason_writer("s2", vendors), "番頭さん")

    def test_s9_consult_goes_to_banto_when_banto_sent_last(self):
        text = runner.build_held_consult(
            "s9", [{"id": "mgmt-a", "name": "架空管理", "channel": "email"}], {}, writer="番頭さん"
        )
        self.assertIn(f"{BANTO} 番頭さんはこのスレに", text)
        self.assertIn("次: 番頭さんが理由を書く", text)
        self.assertNotIn("Grok", text)
        self.assertIn("翌日の束の先頭へ戻します", text)

    def test_run_lane_uses_ledger_last_sender(self):
        ledger = [
            vendor("mgmt-held", channel="email"),
            vendor("mgmt-b", channel="email"),
            vendor("mgmt-sent", "contacted", channel="email", contacted_at="2026-12-16",
                   notes="precheck 2026-12-16 Banto代行"),
        ]
        state: dict = {"lanes": {"s9": {}}}
        offered(state["lanes"]["s9"], "mgmt-held", 24 * 3, 24 * 2)
        r, ev = self.run_lane("s9", ledger, state, stale=False)
        consult = texts(ev, "consult")
        self.assertIn(f"{BANTO} 番頭さん", consult)
        self.assertNotIn("Grok", consult)
        self.assertEqual(r["held_writer"], "番頭さん")
        ops = runner.build_ops_alert(
            {**r, "stall_status": "stale_marks", "refill": {"ok": True, "skipped": True}}
        )
        self.assertIn(f"{BANTO} 番頭さんが #consult", ops)

    def test_hawk_mention(self):
        self.assertEqual(runner.sender_mention("ホーク"), f"{HAWK} ホーク")


# ---------------------------------------------------------------------------
# 5. フォームの止まり
# ---------------------------------------------------------------------------


class FormBlockTests(unittest.TestCase):
    def _apply(self, v: dict, status: str, note: str) -> dict:
        v = dict(v)
        s2list._apply_one_mark(v, status=status, note=note, send_date="2026-12-18", kind="re")
        return v

    def test_classify(self):
        c = s2list.classify_form_block
        self.assertEqual(c("営業お断り 2026-12-15"), "sales_refusal")
        self.assertEqual(c("営業目的のお問い合わせはご遠慮ください"), "sales_refusal")
        self.assertEqual(c("reCAPTCHA で止まった"), "robot")
        self.assertEqual(c("ロボット確認"), "robot")
        self.assertEqual(c("Googleフォームのサインインが必要"), "google_signin")
        self.assertEqual(c("accounts.google.com に飛ぶ"), "google_signin")
        self.assertEqual(c("タイムアウト"), "")
        self.assertEqual(c("経路重複: chubu-010済"), "")

    def test_sales_refusal_becomes_skip(self):
        v = self._apply(vendor("chubu-a"), "pending", "営業お断り")
        self.assertEqual(v["status"], "skip")
        self.assertEqual(v["channel"], "web_form")

    def test_robot_is_rerouted_not_skipped(self):
        v = self._apply(vendor("chubu-a", contact_email="info@a.example.com"), "skip", "ロボット確認")
        self.assertEqual(v["status"], "pending", "外さず候補に残す")
        self.assertEqual(v["channel"], "email")
        self.assertIn(s2list.FORM_REROUTE_TAG, v["notes"])

    def test_google_signin_without_email_goes_phone(self):
        v = self._apply(vendor("chubu-a", status="discovered"), "skip", "Googleサインイン")
        self.assertEqual(v["status"], "discovered")
        self.assertEqual(v["channel"], "phone")

    def test_reroute_is_idempotent(self):
        v = self._apply(vendor("chubu-a"), "skip", "ロボット確認")
        before = dict(v)
        changed = s2list._apply_one_mark(v, status="skip", note="ロボット確認", send_date="2026-12-18", kind="re")
        self.assertFalse(changed)
        self.assertEqual(v, before)

    def test_contacted_is_not_reclassified(self):
        v = self._apply(vendor("chubu-a"), "contacted", "送信済（ロボット確認は通過）")
        self.assertEqual(v["status"], "contacted")
        self.assertEqual(v["channel"], "web_form")

    def test_rerouted_vendor_moves_behind_forms(self):
        v = self._apply(vendor("chubu-a"), "skip", "ロボット確認")
        rows = [v, vendor("chubu-b")]
        self.assertEqual([r["id"] for r in s2list._form_first(rows)], ["chubu-b", "chubu-a"])


if __name__ == "__main__":
    unittest.main()
