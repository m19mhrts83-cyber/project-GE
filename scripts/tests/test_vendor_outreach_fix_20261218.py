#!/usr/bin/env python3
"""業者開拓フォローの直し（2026-12-18 4者協議の決まり1〜5）の単体テスト。

ネットワーク・Mac・Slack・Supabase 不要。社名と URL は架空。

1. 束に補欠: 上限は「送れた数」。候補は上限の2倍渡し、送れた数が上限に届いたら止める。
   売買の指示の「スキップ分を別店で埋めない」をやめ、同じキューの次の社で埋める
2. 保留の出口: 「送って」と答えた社は --release-hold で翌日の束の先頭へ戻す（14日待ちに頼らない）
3. 保留の宛先: 理由を書く人は台帳の「最後に送った人」（Grok の決め打ちをやめる）
4. 上限: Phase 2 の上限 6（12/16 松野さん決定「全担当合計6」）が Phase の上限で削られない
5. フォームの止まり: 営業お断り＝skip、ロボット確認・Googleサインイン＝メールの宛先がある社はメールへ回す印、
   無い社は skip（電話の道はやめた・2026-12-23）。channel=phone は読み側で skip 扱い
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

# Slack ID は config/personal.example.env の変数から読む（実値は書かない。ダミーで試す）
_ENV = mock.patch.dict("os.environ", {"SLACK_BANTO_USER_ID": "U000BANTO", "SLACK_HAWK_USER_ID": "U000HAWK"})
BANTO = "<@U000BANTO>"
HAWK = "<@U000HAWK>"


def setUpModule() -> None:
    _ENV.start()


def tearDownModule() -> None:
    _ENV.stop()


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

    @staticmethod
    def _held_state() -> dict:
        state: dict = {"lanes": {"s2": {}, "s9": {}}}
        offered(state["lanes"]["s2"], "chubu-a", 24 * 3, 24 * 2)
        offered(state["lanes"]["s9"], "mgmt-b", 24 * 3, 24 * 2)
        return state

    def test_apply_saves_state_by_lane(self):
        saved: dict = {}
        with mock.patch.object(runner, "load_state", return_value=self._held_state()), \
             mock.patch.object(runner, "save_state", side_effect=lambda s: saved.update(s)):
            rc = runner.run_release(
                args=self._args(release_hold="chubu-a,mgmt-b", release_by="番頭さん", apply=True)
            )
        self.assertEqual(rc, 0)
        self.assertIn("chubu-a", saved["lanes"]["s2"]["released"])
        self.assertIn("mgmt-b", saved["lanes"]["s9"]["released"])

    def test_dry_run_does_not_save(self):
        with mock.patch.object(runner, "load_state", return_value=self._held_state()), \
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
        self.assertEqual(runner.held_reason_writer("s4", vendors), "ホーク")
        self.assertEqual(runner.held_reason_writer("s9", vendors), "番頭さん")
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

    def test_google_signin_without_email_stays_skip(self):
        v = self._apply(vendor("chubu-a", status="discovered"), "skip", "Googleサインイン")
        self.assertEqual(v["status"], "skip", "宛先が無ければ skip のまま（電話に回さない）")
        self.assertEqual(v["channel"], "web_form")
        self.assertNotIn(s2list.FORM_REROUTE_TAG, v.get("notes") or "")

    def test_robot_without_email_pending_status_becomes_skip(self):
        v = self._apply(vendor("chubu-a"), "pending", "ロボット確認")
        self.assertEqual(v["status"], "skip")
        self.assertNotEqual(v["channel"], "phone")

    def test_reroute_never_sets_phone(self):
        for kw in ({}, {"contact_email": "info@a.example.com"}, {"email": "info@a.example.com"}):
            v = self._apply(vendor("chubu-a", **kw), "skip", "reCAPTCHA")
            self.assertNotEqual(v["channel"], "phone", kw)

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
        v = self._apply(vendor("chubu-a", contact_email="info@a.example.com"), "skip", "ロボット確認")
        rows = [v, vendor("chubu-b")]
        self.assertEqual([r["id"] for r in s2list._form_first(rows)], ["chubu-b", "chubu-a"])


# ---------------------------------------------------------------------------
# PR #1129 点検の直し（[1]〜[6]）
# ---------------------------------------------------------------------------


class ReleaseForceGateTests(LaneHarness):
    """[1] 戻す印だけで束を出すのは1日1回・今日まだ束を渡していない日だけ。上限は今日の送信を引く。"""

    def _s9_state(self, **lane_kw) -> dict:
        state: dict = {"lanes": {"s9": dict(lane_kw)}}
        lst = state["lanes"]["s9"]
        offered(lst, "mgmt-held", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["mgmt-held"], by="番頭さん")
        return state

    LEDGER = [vendor("mgmt-a", channel="email"), vendor("mgmt-held", channel="email")]

    def test_s9_no_second_bundle_on_a_day_a_bundle_was_given(self):
        state = self._s9_state(last_send_resume_at=runner.now_iso())
        r, ev = self.run_lane("s9", self.LEDGER, state, stale=False)
        self.assertEqual(texts(ev, "outbox"), "", "今日すでに束を渡した日は出さない")
        self.assertIn("mgmt-held", state["lanes"]["s9"]["released"], "印は翌日に持ち越す")

    def test_force_only_once_a_day(self):
        today = runner.now_jst().date().isoformat()
        state = self._s9_state(release_forced_day=today)
        _, ev = self.run_lane("s9", self.LEDGER, state, stale=False)
        self.assertEqual(texts(ev, "outbox"), "")

    def test_forced_kick_records_the_day(self):
        state = self._s9_state()
        _, ev = self.run_lane("s9", self.LEDGER, state, stale=False)
        self.assertEqual(batch_ids(texts(ev, "outbox"))[0], "mgmt-held")
        lst = state["lanes"]["s9"]
        self.assertEqual(lst["release_forced_day"], runner.now_jst().date().isoformat())
        self.assertFalse(runner.release_force_allowed(lst))

    def test_send_resume_subtracts_sent_today(self):
        rows = [vendor(f"mgmt-{i}", channel="email") for i in range(3)]
        with mock.patch.object(runner, "load_s9", return_value={"settings": {"daily_outreach_limit": 1}, "vendors": rows}), \
             mock.patch.object(runner, "s9_next_pending", return_value=rows), \
             mock.patch.object(runner, "write_outbox_md") as w:
            r = runner.write_send_resume("s9", dry_run=False, sent_today=1)
        w.assert_not_called()
        self.assertTrue(r["skipped"])
        self.assertIn("上限まで送信済み", r["reason"])

    def test_s2_release_only_is_addon_without_unsent_returning(self):
        ledger = [vendor("chubu-a"), vendor("chubu-unsent"), vendor("chubu-held")]
        state: dict = {"lanes": {"s2": {"last_batch_id": "2026-W51"}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-unsent", 30)  # 前の束で渡し、印はまだ無い（今日送ったかもしれない）
        offered(lst, "chubu-held", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["chubu-held"], by="番頭さん")
        with mock.patch.object(runner, "s2_weekly_rollover_due", return_value=False):
            r, ev = self.run_lane("s2", ledger, state, stale=False)
        body = texts(ev, "outbox")
        self.assertEqual(batch_ids(body), ["chubu-held"], "答えた社だけ。印の無い社を先頭に戻さない")
        self.assertIn("保留の出口 · 追加分", body)
        self.assertIn("日ごとに全部の束を合わせて数える", body)
        self.assertNotIn("【追加バッチ", body)
        self.assertEqual(lst["last_batch_id"], "2026-W51", "今のバッチは置き換えない")
        self.assertNotIn("chubu-held", lst["released"])

    def test_s2_release_waits_when_batch_given_today(self):
        ledger = [vendor("chubu-a"), vendor("chubu-held")]
        state: dict = {"lanes": {"s2": {"last_batch_id": "2026-W51", "last_refill_at": runner.now_iso()}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-held", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["chubu-held"], by="番頭さん")
        with mock.patch.object(runner, "s2_weekly_rollover_due", return_value=False):
            _, ev = self.run_lane("s2", ledger, state, stale=False)
        self.assertEqual(texts(ev, "outbox"), "")
        self.assertIn("chubu-held", lst["released"])


class ReleaseDropTests(LaneHarness):
    """[2] 束に入れられない社の印は消して理由を残す（束が出続けない）。"""

    def test_s9_phone_only_is_dropped_and_no_bundle(self):
        ledger = [vendor("mgmt-a", channel="email"), vendor("mgmt-tel", channel="phone", contact_url="")]
        state: dict = {"lanes": {"s9": {}}}
        lst = state["lanes"]["s9"]
        offered(lst, "mgmt-tel", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["mgmt-tel"], by="松野さん")
        # 平日の本日分（2026-12-30〜）は別の決まり。ここでは戻す印だけで束が出ないことを見る
        with mock.patch.object(runner, "s9_daily_handoff_due", return_value=""):
            _, ev = self.run_lane("s9", ledger, state, stale=False)
        self.assertEqual(texts(ev, "outbox"), "")
        self.assertEqual(lst["released"], {})
        self.assertIn("メール／フォームだけ", lst["release_dropped"]["mgmt-tel"]["reason"])

    def test_s2_duplicate_domain_is_dropped(self):
        ledger = [
            vendor("chubu-sent", "contacted", contact_url="https://same.example.com/a"),
            vendor("chubu-dup", "discovered", contact_url="https://same.example.com/b"),
        ]
        state: dict = {"lanes": {"s2": {}}}
        lst = state["lanes"]["s2"]
        runner.release_holds(lst, ["chubu-dup"], by="番頭さん")
        with mock.patch.object(runner, "load_s2", return_value={"vendors": ledger}):
            self.assertEqual(runner.released_pending_ids("s2", lst), [])
        self.assertIn("重複の疑い", lst["release_dropped"]["chubu-dup"]["reason"])

    def test_old_release_expires(self):
        ledger = [vendor("chubu-old")]
        lst: dict = {}
        old = runner.datetime.now(runner.timezone.utc) - runner.timedelta(days=runner.RELEASE_MAX_DAYS + 1)
        runner.release_holds(lst, ["chubu-old"], by="番頭さん", at=old)
        with mock.patch.object(runner, "load_s2", return_value={"vendors": ledger}):
            self.assertEqual(runner.released_pending_ids("s2", lst), [])
        self.assertIn("chubu-old", lst["release_dropped"])

    def test_ledger_read_failure_keeps_marks(self):
        lst: dict = {}
        runner.release_holds(lst, ["chubu-a"], by="番頭さん")
        with mock.patch.object(runner, "load_s2", side_effect=RuntimeError("x")):
            self.assertEqual(runner.released_pending_ids("s2", lst), [])
        self.assertIn("chubu-a", lst["released"], "読めない時は消さない")


class WithFirstTests(unittest.TestCase):
    """[3] S4/S9 の先頭にも同じ除外を通す。[6] 先頭が上限を超えない。"""

    def _run(self, ledger, first, limit, **kw):
        data = {"vendors": ledger}
        with mock.patch.object(runner, "load_s4", return_value=data):
            return [v["id"] for v in runner._with_first("s4", [], first, limit, **kw)]

    def test_duplicate_suspect_not_put_first(self):
        ledger = [
            vendor("repair-sent", "contacted", contact_url="https://same.example.com/a"),
            vendor("repair-dup", "discovered", contact_url="https://same.example.com/b"),
            vendor("repair-ok"),
        ]
        self.assertEqual(self._run(ledger, ["repair-dup", "repair-ok"], 4), ["repair-ok"])

    def test_excluded_not_put_first(self):
        ledger = [vendor("repair-a"), vendor("repair-b")]
        self.assertEqual(self._run(ledger, ["repair-a", "repair-b"], 4, exclude={"repair-a"}), ["repair-b"])

    def test_head_capped_at_limit(self):
        ledger = [vendor(f"repair-{i}") for i in range(5)]
        self.assertEqual(len(self._run(ledger, [f"repair-{i}" for i in range(5)], 2)), 2)


class RerouteSavedTests(unittest.TestCase):
    """[4] メール・電話へ回す印（channel）が本番の DB 経路で保存され、送り手に渡る。"""

    def test_mark_columns_include_channel(self):
        import jarvis_kurashift_vendor_marks_apply as ma

        self.assertIn("channel", ma.MARK_COLUMNS["re"])
        self.assertIn("channel", ma.MARK_COLUMNS["mgmt"])

    def test_db_fields_carry_rerouted_channel(self):
        import jarvis_kurashift_vendor_marks_apply as ma

        v = vendor("chubu-a", contact_email="info@a.example.com")
        s2list._apply_one_mark(v, status="skip", note="ロボット確認", send_date="2026-12-18", kind="re")
        fields = ma.db_fields_from_vendor("re", v)
        self.assertEqual(fields["channel"], "email")
        self.assertEqual(fields["status"], "pending")

    def test_route_note_reaches_sender(self):
        v = vendor("chubu-a", contact_email="info@a.example.com")
        s2list._apply_one_mark(v, status="skip", note="Googleサインイン", send_date="2026-12-18", kind="re")
        slim = runner._slim_vendor_for_kick(v)
        self.assertIn(s2list.FORM_REROUTE_TAG, slim["route_note"])
        self.assertEqual(slim["channel"], "email")


class ReleaseValidationTests(unittest.TestCase):
    """[5] 保留中の社だけ受け付ける。レーン違いはエラーで、何も戻さない。"""

    def _args(self, **kw):
        base = dict(release_hold="", release_by="番頭さん", lane="all", apply=True)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_grace_vendor_rejected(self):
        state: dict = {"lanes": {"s2": {}}}
        offered(state["lanes"]["s2"], "chubu-grace", 26, 1)  # 2回渡したが猶予中（保留ではない）
        with mock.patch.object(runner, "load_state", return_value=state), \
             mock.patch.object(runner, "save_state") as sv:
            rc = runner.run_release(args=self._args(release_hold="chubu-grace"))
        self.assertEqual(rc, 2)
        sv.assert_not_called()
        self.assertEqual(state["lanes"]["s2"]["offers"]["chubu-grace"]["count"], 2, "回数は消さない")

    def test_lane_mismatch_rejected(self):
        state: dict = {"lanes": {"s2": {}, "s9": {}}}
        offered(state["lanes"]["s2"], "chubu-a", 24 * 3, 24 * 2)
        offered(state["lanes"]["s9"], "mgmt-b", 24 * 3, 24 * 2)
        with mock.patch.object(runner, "load_state", return_value=state), \
             mock.patch.object(runner, "save_state") as sv:
            rc = runner.run_release(args=self._args(release_hold="chubu-a,mgmt-b", lane="s2"))
        self.assertEqual(rc, 2)
        sv.assert_not_called()
        self.assertNotIn("released", state["lanes"]["s2"])

    def test_consulted_vendor_accepted(self):
        state: dict = {"lanes": {"s2": {"held_consulted": {"chubu-c": "2026-12-15T00:00:00+00:00"}}}}
        with mock.patch.object(runner, "load_state", return_value=state), \
             mock.patch.object(runner, "save_state"):
            rc = runner.run_release(args=self._args(release_hold="chubu-c"))
        self.assertEqual(rc, 0)
        self.assertIn("chubu-c", state["lanes"]["s2"]["released"])


class MinorFixTests(unittest.TestCase):
    """[6] 軽いもの。"""

    def test_negated_sales_refusal_is_not_skip(self):
        c = s2list.classify_form_block
        self.assertEqual(c("ロボット確認あり・営業お断りの記載なし"), "robot")
        self.assertEqual(c("営業お断りの記載なし"), "")
        self.assertEqual(c("営業お断り・ロボット確認あり"), "sales_refusal")

    def test_format_doc_phase2_is_6(self):
        body = (REPO / "config/grok_vendor_outreach_format.md").read_text(encoding="utf-8")
        self.assertFalse("2=5" in body)
        self.assertTrue("2=6" in body)

    def test_paste_says_limit_is_per_day_across_bundles(self):
        for rel in (
            "config/grok_vendor_outreach_bot_grok_paste.md",
            "config/grok_realestate_bucho_grok_paste.md",
        ):
            body = (REPO / rel).read_text(encoding="utf-8")
            self.assertTrue("日ごとに全部の束を合わせて数える" in body, rel)


class SameDayReleaseThenRefillTests(LaneHarness):
    """PR #1129 再点検 (1)(2): 朝に保留の出口・追加分を出した日に、-r 束で朝の社を戻さない・上限を満額で付けない。"""

    def _state(self) -> dict:
        old = (runner.datetime.now(runner.timezone.utc) - runner.timedelta(hours=30)).isoformat()
        state: dict = {"lanes": {"s2": {"last_batch_id": "2026-W51", "last_refill_at": old}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-held", 24 * 3, 24 * 2)
        runner.release_holds(lst, ["chubu-held"], by="番頭さん")
        return state

    LEDGER = [vendor("chubu-a"), vendor("chubu-b"), vendor("chubu-held")]

    def test_second_run_same_day_defers_r_batch(self):
        state = self._state()
        lst = state["lanes"]["s2"]
        with mock.patch.object(runner, "s2_weekly_rollover_due", return_value=False):
            _, ev1 = self.run_lane("s2", self.LEDGER, state, stale=False)
            self.assertEqual(batch_ids(texts(ev1, "outbox")), ["chubu-held"], "朝: 追加分")
            self.assertEqual(runner.today_release_ids(lst), {"chubu-held"})
            # 同じ日の2回目: 停滞（前の束から24時間超）でも -r は翌日へ
            r2, ev2 = self.run_lane("s2", self.LEDGER, state, stale=True)
        self.assertEqual(texts(ev2, "outbox"), "", "同じ日に -r 束を出さない")
        self.assertEqual(lst["last_batch_id"], "2026-W51")

    def test_weekly_batch_same_day_excludes_morning_vendor_and_says_daily_total(self):
        state = self._state()
        lst = state["lanes"]["s2"]
        with mock.patch.object(runner, "s2_weekly_rollover_due", return_value=False):
            self.run_lane("s2", self.LEDGER, state, stale=False)
        with mock.patch.object(runner, "s2_weekly_rollover_due", return_value=True):
            _, ev = self.run_lane("s2", self.LEDGER, state, stale=True)
        body = texts(ev, "outbox")
        ids = batch_ids(body)
        self.assertTrue(ids, "週替わりのバッチは出す")
        self.assertNotIn("chubu-held", ids, "朝に追加分で渡した社は印の前でも入れない")
        self.assertIn("日ごとに全部の束を合わせて数える", body)
        self.assertEqual(lst["offers"]["chubu-held"]["count"], 1)

    def test_next_day_record_is_ignored(self):
        lst = {"release_given": {"day": "2000-01-01", "ids": ["chubu-x"]}}
        self.assertEqual(runner.today_release_ids(lst), set())

    def test_release_addon_subtracts_sent_today(self):
        data = {"settings": {"daily_outreach_limit": 1}, "vendors": [vendor("chubu-held")]}
        with mock.patch.object(runner, "load_s2", return_value=data), \
             mock.patch.object(runner, "write_outbox_md") as w:
            r = runner.write_s2_release_addon(dry_run=False, first=["chubu-held"], sent_today=1)
        w.assert_not_called()
        self.assertTrue(r["skipped"])
        self.assertIn("上限まで送信済み", r["reason"])

    def test_paste_phase2_is_6_per_day_total(self):
        body = (REPO / "config/grok_vendor_outreach_bot_grok_paste.md").read_text(encoding="utf-8")
        self.assertFalse("Phase 2（5社/日）" in body)
        self.assertTrue("Phase 2（**6社/日**" in body)


class S9SenderBantoTests(LaneHarness):
    """2026-12-18 松野さん決定: 管理会社（S9）の送信も番頭さんに固定。ホークは S9 を送らない。S4 は変えない。"""

    def test_lane_sender(self):
        self.assertEqual(runner.lane_sender("s9"), "番頭さん")
        self.assertEqual(runner.lane_sender("s2"), "番頭さん")
        self.assertEqual(runner.lane_sender("s4"), "ホーク")
        self.assertEqual(runner.lane_sender_mention("s9"), f"{BANTO} 番頭さん")
        self.assertEqual(runner.lane_sender_mention("s4"), "ホーク")

    def test_held_writer_is_banto_even_if_hawk_sent_last(self):
        vendors = [{"id": "mgmt-a", "contacted_at": "2026-12-16", "notes": "precheck 2026-12-16 hawk"}]
        self.assertEqual(runner.held_reason_writer("s9", vendors), "番頭さん")
        self.assertEqual(runner.held_reason_writer("s4", vendors), "ホーク")

    def test_s9_send_resume_tells_hawk_not_to_send(self):
        rows = [vendor(f"mgmt-{i}", channel="email") for i in range(3)]
        out: dict = {}

        def outbox(*, action, title, body, dry_run, priority="high"):
            out["b"] = body
            return {"ok": True}

        with mock.patch.object(runner, "load_s9", return_value={"settings": {"daily_outreach_limit": 1}, "vendors": rows}), \
             mock.patch.object(runner, "s9_next_pending", return_value=rows), \
             mock.patch.object(runner, "write_outbox_md", side_effect=outbox):
            runner.write_send_resume("s9", dry_run=False)
        self.assertIn("S9 の送り手は番頭さん", out["b"])
        self.assertIn("ホークは送らず", out["b"])

    def test_s9_refill_tells_hawk_not_to_send(self):
        rows = [vendor("mgmt-a", channel="email")]
        out: dict = {}

        def outbox(*, action, title, body, dry_run, priority="high"):
            out["b"] = body
            return {"ok": True}

        with mock.patch.object(runner, "load_s9", return_value={"vendors": rows}), \
             mock.patch.object(runner, "s9_next_pending", return_value=rows), \
             mock.patch.object(runner, "write_outbox_md", side_effect=outbox):
            runner.write_s9_refill(dry_run=False)
        self.assertIn("S9 の送り手は番頭さん", out["b"])

    def test_s9_held_consult_in_run_lane_goes_to_banto(self):
        ledger = [vendor("mgmt-held", channel="email"), vendor("mgmt-b", channel="email")]
        state: dict = {"lanes": {"s9": {}}}
        offered(state["lanes"]["s9"], "mgmt-held", 24 * 3, 24 * 2)
        r, ev = self.run_lane("s9", ledger, state, stale=False)
        consult = texts(ev, "consult")
        self.assertIn(f"{BANTO} 番頭さん", consult)
        self.assertNotIn("ホーク", consult)
        self.assertEqual(r["held_writer"], "番頭さん")

    def test_grok_paste_has_no_s9_send_instruction(self):
        mgmt = (REPO / "config/grok_mgmt_vendor_bot_grok_paste.md").read_text(encoding="utf-8")
        self.assertTrue("S9 の送信は番頭さん" in mgmt)
        self.assertTrue("あなた（Grok）は送らない" in mgmt)
        bucho = (REPO / "config/grok_realestate_bucho_grok_paste.md").read_text(encoding="utf-8")
        self.assertFalse("S2+S4(+任意S9)" in bucho)
        self.assertFalse("明示日のみ最大1社" in bucho)
        outreach = (REPO / "config/grok_vendor_outreach_bot_grok_paste.md").read_text(encoding="utf-8")
        self.assertFalse("S4/S9 も同型" in outreach)

    def test_routine_relations_and_dept_say_grok_sends_s4_only(self):
        """アイテム544: Grok は S4 だけ送る。S2・S9 は番頭さん。"""
        routine = (REPO / "config/grok_bucho_routine_本日分.md").read_text(encoding="utf-8")
        for old in ("S2送信 最大3社", "S9は既定スキップ", "S2 送信最大3社", "明示日のみ・最大1社", "1日最大3社。完了ごとに --mark"):
            self.assertFalse(old in routine, old)
        self.assertTrue("S2（売買の業者）・S9（管理会社）の送信はしない" in routine)
        rel = (REPO / "config/grok_orca_relations.yaml").read_text(encoding="utf-8")
        self.assertFalse("実行=Grok（検索・定型送信・mark）" in rel)
        self.assertTrue("定型送信・mark=番頭さん" in rel)
        dept = (REPO / "docs/AIエージェントチーム/500_不動産パイプライン実行室/01_部門.md").read_text(encoding="utf-8")
        self.assertFalse("516〔Grok:S2+S4+S9〕" in dept)
        self.assertTrue("516〔Grok:S4・番頭さん:S2+S9〕" in dept)




# ---------------------------------------------------------------------------
# 2026-12-23 電話の道をやめる（松野さん決定・000大佐経由）
# ---------------------------------------------------------------------------


class NoPhoneRouteTests(unittest.TestCase):
    """channel=phone は読み側で skip 扱い。メールの宛先があれば email。台帳は書き換えない。"""

    OLD_PHONE = vendor("chubu-p", channel="phone", notes="経路:メール・電話へ（フォーム止まり: ロボット確認）")

    def test_effective_channel(self):
        ec = s2list.effective_channel
        self.assertEqual(ec(vendor("a", channel="phone")), "")
        self.assertEqual(ec(vendor("a", channel="phone", contact_email="x@a.example.com")), "email")
        self.assertEqual(ec(vendor("a", channel="email")), "email")
        self.assertEqual(ec(vendor("a")), "web_form")
        self.assertTrue(s2list.is_phone_only(vendor("a", channel="phone")))
        self.assertFalse(s2list.is_phone_only(vendor("a", channel="phone", email="x@a.example.com")))

    def test_next_pending_drops_phone_only_and_keeps_ledger(self):
        ledger = [
            self.OLD_PHONE,
            vendor("chubu-m", channel="phone", contact_email="x@m.example.com"),
            vendor("chubu-f"),
        ]
        before = [dict(v) for v in ledger]
        with mock.patch.object(s2list, "load_list", return_value={"vendors": ledger}):
            ids = [v["id"] for v in s2list.next_pending(limit=10)]
            all_ids = [v["id"] for v in s2list.next_pending(limit=10, include_phone_only=True)]
        self.assertNotIn("chubu-p", ids)
        self.assertIn("chubu-m", ids)
        self.assertIn("chubu-f", ids)
        self.assertIn("chubu-p", all_ids)
        self.assertEqual(ledger, before, "台帳は書き換えない")

    def test_batch_fills_to_12_past_phone_only(self):
        """電話だけの社が混じっても、次の社で埋めて1日分12社（上限6＋補欠6）に届く。"""
        ledger = []
        for i in range(30):
            ledger.append(vendor(f"chubu-{i:03d}", channel="phone") if i % 2 else vendor(f"chubu-{i:03d}"))
        with mock.patch.object(s2list, "load_list", return_value={
                "settings": {"outreach_phase": 2, "daily_outreach_limit": 6}, "vendors": ledger}), \
             mock.patch.object(s2list, "enrich_vendor", side_effect=lambda v: dict(v)), \
             mock.patch.object(s2list, "contacted_snapshot", return_value=([], [], [])), \
             mock.patch.object(s2list, "load_form_contact", return_value={"name": "x"}):
            p = s2list.build_batch_week_payload(batch_days=1)
        self.assertEqual(len(p["vendors"]), 12)
        self.assertFalse(any(v.get("channel") == "phone" for v in p["vendors"]))

    def test_slim_old_tag_and_phone_with_email(self):
        v = dict(self.OLD_PHONE, contact_email="x@p.example.com")
        slim = runner._slim_vendor_for_kick(v, "s2")
        self.assertEqual(slim["channel"], "email")
        self.assertIn("経路:メール・電話へ", slim["route_note"])

    def test_s9_phone_with_email_is_sendable(self):
        rows = [
            {"id": "mgmt-p", "name": "架空管理p", "channel": "phone", "status": "pending"},
            {"id": "mgmt-m", "name": "架空管理m", "channel": "phone", "status": "pending",
             "contact_email": "x@m.example.com"},
        ]
        with mock.patch.object(runner, "load_s9", return_value={"vendors": rows}), \
             mock.patch.object(runner, "s9_focus_lane", return_value=""), \
             mock.patch.object(runner, "s9_next_pending", side_effect=lambda **kw: list(rows)):
            ids = [v["id"] for v in runner.s9_sendable_focus(5)]
        self.assertEqual(ids, ["mgmt-m"])

    def test_release_drops_phone_only_s2(self):
        ledger = [self.OLD_PHONE, vendor("chubu-f")]
        lst: dict = {}
        with mock.patch.object(runner, "load_s2", return_value={"vendors": ledger}):
            runner.release_holds(lst, ["chubu-p", "chubu-f"], by="番頭さん")
            self.assertEqual(runner.released_insertable("s2", ["chubu-p", "chubu-f"]), ["chubu-f"])
            self.assertEqual(runner.released_pending_ids("s2", lst), ["chubu-f"])

    def test_texts_have_no_phone_route(self):
        self.assertNotIn("電話へ", s2list.FORM_BLOCK_RULES)
        self.assertIn("電話はしない", s2list.FORM_BLOCK_RULES)
        self.assertIn("次の社で埋める", s2list.FORM_BLOCK_RULES)
        body = (REPO / "config/grok_vendor_outreach_bot_grok_paste.md").read_text(encoding="utf-8")
        self.assertNotIn("メール・電話へ回す", body)
        doc = (REPO / "docs/AIエージェントチーム/500_不動産パイプライン実行室/516_業者開拓フォロー係/CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("メール（無ければ電話）", doc)




class Pr1305ReviewTests(unittest.TestCase):
    """PR #1305 点検の直し（束 JSON の channel・S4 の保留の出口・送り済みへの止まりの印・メールのドメイン重複）。"""

    def test_batch_json_gives_phone_with_email_as_email(self):
        ledger = [
            vendor("chubu-m", channel="phone", contact_email="x@m.example.com"),
            vendor("chubu-f"),
        ]
        with mock.patch.object(s2list, "load_list", return_value={
                "settings": {"outreach_phase": 2, "daily_outreach_limit": 6}, "vendors": ledger}), \
             mock.patch.object(s2list, "enrich_vendor", side_effect=lambda v: dict(v)), \
             mock.patch.object(s2list, "contacted_snapshot", return_value=([], [], [])), \
             mock.patch.object(s2list, "load_form_contact", return_value={"name": "x"}):
            p = s2list.build_batch_week_payload(batch_days=1)
        by = {v["id"]: v for v in p["vendors"]}
        self.assertEqual(by["chubu-m"]["channel"], "email")
        self.assertEqual(by["chubu-f"]["channel"], "web_form")
        self.assertEqual(ledger[0]["channel"], "phone", "台帳は書き換えない")

    def test_s4_release_keeps_phone_vendors(self):
        ledger = [vendor("repair-tel", channel="phone"), vendor("repair-f")]
        lst: dict = {}
        with mock.patch.object(runner, "load_s4", return_value={"vendors": ledger}):
            runner.release_holds(lst, ["repair-tel", "repair-f"], by="番頭さん")
            self.assertEqual(
                runner.released_insertable("s4", ["repair-tel", "repair-f"]), ["repair-tel", "repair-f"]
            )
            self.assertEqual(runner.released_pending_ids("s4", lst), ["repair-tel", "repair-f"])

    def test_contacted_vendor_unchanged_by_skip_robot(self):
        for kw in (
            {"status": "contacted", "contacted_at": "2026-12-20"},
            {"status": "pending", "contacted_at": "2026-12-20"},
            {"status": "replied", "contacted_at": "2026-12-20", "contact_email": "x@a.example.com"},
        ):
            v = vendor("chubu-a", **kw)
            before = dict(v)
            for note in ("ロボット確認", "Googleサインイン"):
                changed = s2list._apply_one_mark(v, status="skip", note=note, send_date="2026-12-23", kind="re")
                self.assertFalse(changed, (kw, note))
                self.assertEqual(v, before, (kw, note))

    def test_email_domain_duplicate(self):
        from jarvis_vendor_url_lib import domain_duplicate_ids

        rows = [
            vendor("chubu-sent", status="contacted", contact_email="info@same.example.com"),
            vendor("chubu-dup", status="discovered", contact_url="", url="",
                   contact_email="sales@same.example.com"),
            vendor("chubu-free1", status="contacted", contact_email="a@gmail.com"),  # public-ok: フリーメール判定の架空アドレス
            vendor("chubu-free2", status="discovered", contact_url="", url="", contact_email="b@gmail.com"),  # public-ok: フリーメール判定の架空アドレス
            vendor("chubu-other", status="discovered", contact_url="", url="",
                   contact_email="info@other.example.com"),
        ]
        self.assertEqual(domain_duplicate_ids(rows), {"chubu-dup"})



class Pr1305Review2Tests(unittest.TestCase):
    """PR #1305 再点検の直し。"""

    def test_sales_refusal_passes_on_contacted(self):
        v = vendor("chubu-a", status="contacted", contacted_at="2026-12-20")
        changed = s2list._apply_one_mark(v, status="skip", note="営業お断り", send_date="2026-12-23", kind="re")
        self.assertTrue(changed)
        self.assertEqual(v["status"], "skip", "追いかけから外す")
        self.assertEqual(v["contacted_at"], "2026-12-20", "送った記録は残す")
        self.assertIn("営業お断り", v["notes"])

    def test_robot_on_contacted_unchanged(self):
        v = vendor("chubu-a", status="contacted", contacted_at="2026-12-20", contact_email="x@a.example.com")
        before = dict(v)
        self.assertFalse(s2list._apply_one_mark(v, status="skip", note="reCAPTCHA", send_date="2026-12-23", kind="re"))
        self.assertEqual(v, before)

    def test_precheck_sent_is_protected(self):
        v = vendor("mgmt-a", status="pending", precheck_sent_at="2026-12-20", contact_email="x@a.example.com")
        before = dict(v)
        self.assertFalse(s2list._apply_one_mark(v, status="skip", note="ロボット確認", send_date="2026-12-23", kind="mgmt"))
        self.assertEqual(v, before)

    def test_free_mail_subdomain_and_chubu_isp_excluded(self):
        from jarvis_vendor_url_lib import email_host

        self.assertEqual(email_host({"contact_email": "a@abc.commufa.jp"}), "")  # public-ok: ISP判定の架空アドレス
        self.assertEqual(email_host({"contact_email": "a@commufa.jp"}), "")  # public-ok: ISP判定の架空アドレス
        self.assertEqual(email_host({"contact_email": "a@mb.ccnet.ne.jp"}), "")  # public-ok: ISP判定の架空アドレス
        self.assertEqual(email_host({"contact_email": "a@ezweb.ne.jp"}), "")  # public-ok: ISP判定の架空アドレス
        self.assertEqual(email_host({"contact_email": "a@mail.example.co.jp"}), "mail.example.co.jp")

    def test_s4_slim_keeps_channel(self):
        v = vendor("repair-a", channel="phone", contact_email="x@a.example.com")
        self.assertEqual(runner._slim_vendor_for_kick(v, "s4")["channel"], "phone")
        self.assertEqual(runner._slim_vendor_for_kick(v, "s9")["channel"], "email")
        self.assertEqual(runner._slim_vendor_for_kick(vendor("repair-b", channel="phone"), "s4")["channel"], "phone")


if __name__ == "__main__":
    unittest.main()
