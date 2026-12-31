#!/usr/bin/env python3
"""Zaim 連携の同意の台帳（アイテム822 段3）: 架空の口座・日付だけ。ネットワーク・Todoist・Slack・銀行サイトは使わない。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_consent_ledger as cl  # noqa: E402
import jarvis_zaim_link_kpi as kpi  # noqa: E402

JST = cl.JST
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=JST)

CFG = {
    "todoist_notify": {"lane": "ai_raimo", "label": "要Jarvis連携,quick"},
    "accounts": [
        {"id": "pa", "label": "架空銀行P", "link_method": "api", "consent_days": 90, "online_match": ["架空銀行P"]},
        {"id": "ro", "label": "架空銀行R（延長型）", "link_method": "api", "consent_days": 7, "consent_rolling": True,
         "online_match": ["架空銀行R"]},
        {"id": "un", "label": "架空銀行U（日数不明）", "link_method": "api", "online_match": ["架空銀行U"]},
        {"id": "id", "label": "架空カードI", "link_method": "idpw", "online_match": ["架空カードI"]},
        {"id": "nm", "label": "架空銀行N（名前なし）", "link_method": "api"},
    ],
}


def cfg():
    return copy.deepcopy(CFG)


def row(website, updated="2026-12-30T10:00:00+0900", **kw):
    r = {"website": website, "account": website, "last_updated": updated, "auto_unsupported": False, "notice": None,
         "group": "3日以内に更新予定", "periodic_only": False, "link_broken": False}
    r.update(kw)
    return r


def snap(*rows, fetched="2026-12-31T09:00:00+0900"):
    return {"status": "ok", "fetched_at": fetched, "accounts": list(rows)}


def ledger_with(**entries):
    led = cl.empty_ledger()
    for aid, fields in entries.items():
        acc = next(a for a in CFG["accounts"] if a["id"] == aid)
        e = cl.ensure_entry(led, acc)
        e.update(fields)
    return led


def ok_runner(task_id="t1"):
    calls = []

    def run(cmd):
        calls.append(cmd)
        out = json.dumps({"ok": True, "id": task_id}) if "create-task" in cmd else "commented"
        return mock.Mock(returncode=0, stdout=out + "\n", stderr="")

    run.calls = calls
    return run


class ExpiryTests(unittest.TestCase):
    def test_fixed_term_from_granted_date(self):
        e = ledger_with(pa={"granted_at": "2026-12-31"})["accounts"]["pa"]
        x = cl.expiry(e, NOW)
        self.assertEqual((x["expires_at"], x["basis"], x["days_left"]), ("2027-03-31", "terms", 90))

    def test_screen_confirmed_expiry_wins(self):
        e = ledger_with(pa={"granted_at": "2026-12-31", "expires_at": "2027-03-30", "expires_basis": "screen"})["accounts"]["pa"]
        x = cl.expiry(e, NOW)
        self.assertEqual((x["expires_at"], x["basis"]), ("2027-03-30", "screen"))

    def test_unknown_days_is_estimated_90_and_labelled(self):
        e = ledger_with(un={"granted_at": "2026-12-25"})["accounts"]["un"]
        x = cl.expiry(e, NOW)
        self.assertEqual((x["expires_at"], x["basis"]), ("2027-03-25", "estimated"))

    def test_observed_lifetime_shortens_the_estimate(self):
        e = ledger_with(un={"granted_at": "2026-12-25", "lifetimes": [60, 75]})["accounts"]["un"]
        self.assertEqual(cl.expiry(e, NOW)["expires_at"], "2027-02-23")

    def test_no_granted_date_is_unconfirmed_not_guessed(self):
        e = ledger_with(un={})["accounts"]["un"]
        x = cl.expiry(e, NOW)
        self.assertEqual((x["expires_at"], x["basis"], x["days_left"]), (None, "unknown", None))
        self.assertIsNone(cl.view(e, NOW))

    def test_rolling_is_last_ok_plus_days_and_never_guessed(self):
        e = ledger_with(ro={"last_ok_at": "2026-12-30T10:00:00+0900"})["accounts"]["ro"]
        x = cl.expiry(e, NOW)
        self.assertEqual((x["expires_at"], x["days_left"], x["rolling"]), ("2027-01-06", 6, True))
        e2 = ledger_with(ro={})["accounts"]["ro"]
        self.assertIsNone(cl.expiry(e2, NOW)["expires_at"])


class ObserveTests(unittest.TestCase):
    def test_break_is_recorded_once(self):
        led = ledger_with(pa={"granted_at": "2026-09-01"})
        s = snap(row("架空銀行P", group="更新再開の操作待ち", notice="ログインの有効期限が切れました。"))
        ev = cl.observe(led, s, cfg(), [], NOW)
        self.assertEqual(ev, [{"id": "pa", "event": "broken"}])
        since = led["accounts"]["pa"]["broken_since"]
        self.assertTrue(since)
        self.assertEqual(cl.observe(led, s, cfg(), [], NOW), [])  # 2回目は出来事にしない
        self.assertEqual(led["accounts"]["pa"]["broken_since"], since)

    def test_recovery_sets_new_grant_date_and_unknown_actor(self):
        led = ledger_with(pa={"granted_at": "2026-09-30", "granted_basis": "owner", "granted_by": "owner",
                              "broken_since": "2026-12-20T09:00:00+0900", "notified_for": "2026-12-29"})
        ev = cl.observe(led, snap(row("架空銀行P", "2026-12-30T10:00:00+0900")), cfg(), [], NOW)
        e = led["accounts"]["pa"]
        self.assertEqual(ev, [{"id": "pa", "event": "recovered", "by": "unknown"}])
        self.assertEqual((e["granted_at"], e["granted_by"], e["granted_basis"]), ("2026-12-30", "unknown", "observed"))
        self.assertIsNone(e["broken_since"])
        self.assertIsNone(e["notified_for"])
        self.assertEqual(e["lifetimes"], [81])  # 9/30 → 12/20
        self.assertEqual(cl.expiry(e, NOW)["expires_at"], "2027-03-30")

    def test_recovery_by_bot_only_when_action_log_has_success(self):
        led = ledger_with(pa={"broken_since": "2026-12-20T09:00:00+0900"})
        acts = [{"key": "pa", "action": "consent_renew", "result": "renewed", "at": "2026-12-30T09:30:00+0900"}]
        ev = cl.observe(led, snap(row("架空銀行P", "2026-12-30T10:00:00+0900")), cfg(), acts, NOW)
        self.assertEqual(ev[0]["by"], "bot")
        self.assertEqual(led["accounts"]["pa"]["granted_basis"], "bot")
        # 失敗した記録・別の口座の記録は数えない
        led2 = ledger_with(pa={"broken_since": "2026-12-20T09:00:00+0900"})
        acts2 = [{"key": "pa", "action": "consent_renew", "result": "failed", "at": "2026-12-30T09:30:00+0900"},
                 {"key": "ro", "action": "consent_renew", "result": "renewed", "at": "2026-12-30T09:30:00+0900"}]
        self.assertEqual(cl.observe(led2, snap(row("架空銀行P")), cfg(), acts2, NOW)[0]["by"], "unknown")

    def test_healthy_row_does_not_invent_a_grant_date(self):
        led = ledger_with(un={})
        cl.observe(led, snap(row("架空銀行U")), cfg(), [], NOW)
        self.assertIsNone(led["accounts"]["un"]["granted_at"])

    def test_not_a_consent_problem_changes_nothing(self):
        led = ledger_with(pa={"granted_at": "2026-12-01"})
        s = snap(row("架空銀行P", notice="現在メンテナンス中です。"))
        self.assertEqual(cl.observe(led, s, cfg(), [], NOW), [])
        self.assertIsNone(led["accounts"]["pa"]["broken_since"])

    def test_unmatched_or_shared_rows_are_left_alone(self):
        led = ledger_with()
        cl.observe(led, snap(row("架空銀行P"), row("架空銀行P 別口座")), cfg(), [], NOW)
        self.assertEqual(led["accounts"]["pa"]["screen"], "shared")
        self.assertEqual(led["accounts"]["nm"].get("screen"), "unmatched")
        self.assertNotIn("id", led["accounts"])  # idpw の口座は台帳の対象外

    def test_rolling_tracks_last_successful_update_only_forward(self):
        led = ledger_with(ro={})
        cl.observe(led, snap(row("架空銀行R", "2026-12-30T10:00:00+0900")), cfg(), [], NOW)
        self.assertTrue(led["accounts"]["ro"]["last_ok_at"].startswith("2026-12-30"))
        cl.observe(led, snap(row("架空銀行R", "2026-12-20T10:00:00+0900")), cfg(), [], NOW)
        self.assertTrue(led["accounts"]["ro"]["last_ok_at"].startswith("2026-12-30"))  # 古い写しで戻さない


class NoticeTests(unittest.TestCase):
    def test_window_boundaries(self):
        for left, due in ((15, False), (14, True), (0, True), (-3, True)):
            granted = (NOW.date() + timedelta(days=left - 90)).isoformat()
            e = ledger_with(pa={"granted_at": granted})["accounts"]["pa"]
            self.assertEqual(cl.needs_notice(e, NOW) is not None, due, left)

    def test_not_for_rolling_auto_unknown_or_broken(self):
        base = {"granted_at": "2026-10-10"}
        self.assertIsNone(cl.needs_notice(ledger_with(ro={"last_ok_at": "2026-12-01T10:00:00+0900"})["accounts"]["ro"], NOW))
        self.assertIsNone(cl.needs_notice(ledger_with(pa={**base, "renew_mode": "auto"})["accounts"]["pa"], NOW))
        self.assertIsNone(cl.needs_notice(ledger_with(un={})["accounts"]["un"], NOW))
        self.assertIsNone(cl.needs_notice(ledger_with(pa={**base, "broken_since": "2026-12-30T09:00:00+0900"})["accounts"]["pa"], NOW))

    def test_create_records_only_after_success_and_never_twice(self):
        led = ledger_with(pa={"granted_at": "2026-10-10", "hints": ["店番号 123", "口座番号 1234567", "1Password: 架空項目"]})
        run = ok_runner("t9")
        out = cl.notify(led, cfg(), NOW, runner=run)
        self.assertEqual(out, [{"id": "pa", "action": "created", "task": "t9"}])
        e = led["accounts"]["pa"]
        self.assertEqual((e["notified_for"], e["todoist_task_id"]), ("2027-01-08", "t9"))
        cmd = run.calls[0]
        text = " ".join(cmd)
        self.assertIn("create-task", cmd)
        self.assertNotIn("complete", text)
        self.assertIn("店番号 123", text)
        self.assertNotIn("1234567", text)  # 数字が長く続く手がかり（口座番号）は書かない
        self.assertEqual(cmd[cmd.index("--due") + 1], "2027-01-01")  # 期限の7日前
        self.assertEqual(cl.notify(led, cfg(), NOW, runner=run), [])  # 2回目は起票しない
        self.assertEqual(len(run.calls), 1)

    def test_failed_create_is_retried_next_time(self):
        led = ledger_with(pa={"granted_at": "2026-10-10"})
        bad = mock.Mock(return_value=mock.Mock(returncode=1, stdout="", stderr="x"))
        self.assertEqual(cl.notify(led, cfg(), NOW, runner=bad)[0]["action"], "create_failed")
        self.assertIsNone(led["accounts"]["pa"]["notified_for"])
        self.assertEqual(cl.notify(led, cfg(), NOW, runner=ok_runner())[0]["action"], "created")

    def test_create_without_task_id_is_not_recorded(self):
        led = ledger_with(pa={"granted_at": "2026-10-10"})
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="not json\n", stderr=""))
        self.assertEqual(cl.notify(led, cfg(), NOW, runner=run)[0]["action"], "create_failed")
        self.assertIsNone(led["accounts"]["pa"]["notified_for"])

    def test_estimated_expiry_is_labelled_in_the_task(self):
        led = ledger_with(un={"granted_at": "2026-10-10"})
        run = ok_runner()
        cl.notify(led, cfg(), NOW, runner=run)
        note = run.calls[0][run.calls[0].index("--note") + 1]
        self.assertIn("推定", note)
        self.assertIn("実際の期限を確かめて", note)

    def test_dry_run_runs_nothing_and_records_nothing(self):
        led = ledger_with(pa={"granted_at": "2026-10-10"})
        run = ok_runner()
        out = cl.notify(led, cfg(), NOW, dry_run=True, runner=run)
        self.assertEqual(out[0]["action"], "create")
        self.assertEqual(run.calls, [])
        self.assertIsNone(led["accounts"]["pa"]["notified_for"])

    def test_changed_estimate_in_same_period_comments_instead_of_a_second_task(self):
        led = ledger_with(un={"granted_at": "2026-10-10", "notified_for": "2027-01-08", "notified_cycle": "2026-10-10",
                              "todoist_task_id": "t5", "lifetimes": [80]})
        run = ok_runner()
        out = cl.notify(led, cfg(), NOW, runner=run)
        self.assertEqual(out, [{"id": "un", "action": "commented", "task": "t5"}])
        self.assertNotIn("create-task", run.calls[0])
        self.assertEqual(led["accounts"]["un"]["notified_for"], "2026-12-29")

    def test_recovery_comments_on_the_old_task_and_never_closes(self):
        led = ledger_with(pa={"granted_at": "2026-12-30", "granted_by": "unknown", "notified_cycle": "2026-10-10",
                              "notified_for": "2027-01-08", "todoist_task_id": "t5"})
        run = ok_runner()
        out = cl.notify(led, cfg(), NOW, runner=run)
        self.assertEqual(out, [{"id": "pa", "action": "commented", "task": "t5"}])
        text = " ".join(run.calls[0])
        self.assertIn("comment", run.calls[0])
        self.assertIn("同意の更新を確認しました。最終更新 12/30", text)
        self.assertNotIn("complete", text)
        self.assertEqual(cl.notify(led, cfg(), NOW, runner=run), [])  # コメントも1回だけ

    def test_task_text_has_no_account_numbers_or_names_only_the_generic_label(self):
        led = ledger_with(pa={"granted_at": "2026-10-10", "display": "非公開の表示名"})
        run = ok_runner()
        cl.notify(led, cfg(), NOW, runner=run)
        self.assertNotIn("非公開の表示名", " ".join(run.calls[0]))
        self.assertIn("架空銀行P", run.calls[0][run.calls[0].index("--title") + 1])


class MorningTests(unittest.TestCase):
    def test_bot_renewal_line_once(self):
        led = ledger_with(pa={"granted_at": "2026-12-31", "granted_by": "bot", "granted_basis": "bot"})
        items = cl.morning_lines(led, cfg(), NOW)
        self.assertEqual([k for _a, k, _t in items], ["renewed:2026-12-31"])
        self.assertIn("同意を更新しました", items[0][2])
        cl.mark_reported(led, items)
        self.assertEqual(cl.morning_lines(led, cfg(), NOW), [])

    def test_rolling_warns_only_at_two_days_or_less(self):
        near = ledger_with(ro={"last_ok_at": "2026-12-26T10:00:00+0900"})  # 失効 1/2 → あと2日
        self.assertEqual(len(cl.morning_lines(near, cfg(), NOW)), 1)
        far = ledger_with(ro={"last_ok_at": "2026-12-29T10:00:00+0900"})
        self.assertEqual(cl.morning_lines(far, cfg(), NOW), [])

    def test_due_line_for_manual_bank_but_not_for_auto(self):
        led = ledger_with(pa={"granted_at": "2026-10-10"})
        self.assertEqual(len(cl.morning_lines(led, cfg(), NOW)), 1)
        led["accounts"]["pa"]["renew_mode"] = "auto"
        self.assertEqual(cl.morning_lines(led, cfg(), NOW), [])

    def test_post_requires_confirmed_delivery_and_the_morning_window(self):
        led = ledger_with(pa={"granted_at": "2026-12-31", "granted_by": "bot"})
        sent = []
        self.assertEqual(cl.post_morning(led, cfg(), NOW.replace(hour=6), lambda p: sent.append(p) or True), 0)  # 夜明け前
        self.assertEqual(cl.post_morning(led, cfg(), NOW.replace(hour=23), lambda p: True), 0)
        self.assertEqual(cl.post_morning(led, cfg(), NOW, lambda p: False), 0)  # 届いたと確かめられない
        self.assertEqual(led["accounts"]["pa"]["morning_reported"], [])
        self.assertEqual(cl.post_morning(led, cfg(), NOW, lambda p: sent.append(p) or True), 1)
        self.assertEqual(cl.post_morning(led, cfg(), NOW, lambda p: sent.append(p) or True), 0)  # 同じ日は1回
        self.assertEqual(len(sent), 1)
        self.assertIn("架空銀行P", json.dumps(sent[0], ensure_ascii=False))

    def test_expired_rolling_line_wording_and_held_accounts_are_skipped(self):
        led = ledger_with(ro={"last_ok_at": "2026-12-09T10:00:00+0900"})  # 12/16 失効を過ぎている
        items = cl.morning_lines(led, cfg(), NOW)
        self.assertIn("過ぎています", items[0][2])
        self.assertNotIn("あと-", items[0][2])
        held = cfg()
        held["accounts"][1]["_private_hold"] = "pending_reconsent"
        self.assertEqual(cl.morning_lines(led, held, NOW), [])

    def test_bank_side_stop_is_not_tracked(self):
        c = cfg()
        c["accounts"][0]["consent_track"] = False
        self.assertNotIn("pa", [a["id"] for a in cl.link_targets(c)])

    def test_stopped_accounts_are_not_in_the_morning_lines(self):
        led = ledger_with(pa={"granted_at": "2026-10-10", "broken_since": "2026-12-30T09:00:00+0900"})
        self.assertEqual(cl.morning_lines(led, cfg(), NOW), [])


class BreakNoticeTests(unittest.TestCase):
    def test_posted_once_per_stop_and_not_at_night_or_for_held(self):
        led = ledger_with(pa={"broken_since": "2026-12-31T09:00:00+0900"})
        sent = []
        post = lambda p: sent.append(p) or True  # noqa: E731
        self.assertEqual(cl.post_breaks(led, cfg(), NOW.replace(hour=23), post), 0)
        self.assertEqual(cl.post_breaks(led, cfg(), NOW, post), 1)
        self.assertEqual(cl.post_breaks(led, cfg(), NOW, post), 0)
        self.assertEqual(len(sent), 1)
        held = cfg()
        held["accounts"][0]["_private_hold"] = "pending_reconsent"
        led2 = ledger_with(pa={"broken_since": "2026-12-31T09:00:00+0900"})
        self.assertEqual(cl.post_breaks(led2, held, NOW, post), 0)

    def test_failed_post_is_retried(self):
        led = ledger_with(pa={"broken_since": "2026-12-31T09:00:00+0900"})
        self.assertEqual(cl.post_breaks(led, cfg(), NOW, lambda p: False), 0)
        self.assertIsNone(led["accounts"]["pa"]["broken_notified_for"])
        self.assertEqual(cl.post_breaks(led, cfg(), NOW, lambda p: True), 1)


class LedgerFileTests(unittest.TestCase):
    def test_roundtrip_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l.json"
            led = ledger_with(pa={"granted_at": "2026-12-31"})
            cl.save_ledger(led, p, now=NOW)
            self.assertEqual(oct(p.stat().st_mode & 0o777), "0o600")
            self.assertEqual(cl.load_ledger(p)["accounts"]["pa"]["granted_at"], "2026-12-31")
            self.assertFalse(list(Path(d).glob("*.tmp")))

    def test_missing_is_empty_but_unreadable_or_wrong_shape_stops(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cl.load_ledger(Path(d) / "none.json")["accounts"], {})
            bad = Path(d) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(cl.LedgerError):
                cl.load_ledger(bad)
            bad.write_text(json.dumps({"accounts": []}), encoding="utf-8")
            with self.assertRaises(cl.LedgerError):
                cl.load_ledger(bad)
            self.assertEqual(bad.read_text(encoding="utf-8"), json.dumps({"accounts": []}))  # 作り直していない

    def test_main_stops_with_rc2_and_keeps_an_unreadable_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l.json"
            p.write_text("{broken", encoding="utf-8")
            with mock.patch.dict(os.environ, {cl.ENV_LEDGER: str(p)}), mock.patch.object(cl, "_load_cfg", return_value=cfg()):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cl.main(["--update", "--dry-run"])
            self.assertEqual(rc, 2)
            self.assertEqual(p.read_text(encoding="utf-8"), "{broken")


class SeedAndModeTests(unittest.TestCase):
    def test_seed_applies_once_and_does_not_overwrite(self):
        led = cl.empty_ledger()
        seed = {"accounts": {"pa": {"granted_at": "2026-12-31", "granted_by": "owner", "granted_basis": "owner",
                                    "expires_at": "2027-03-31", "expires_basis": "screen",
                                    "hints": ["店番号 123", "契約 12345678"]},
                             "zz": {"granted_at": "2026-01-01"}}}
        self.assertEqual(cl.apply_seed(led, seed, cfg(), NOW), ["pa"])
        e = led["accounts"]["pa"]
        self.assertEqual((e["granted_by"], e["expires_basis"], e["hints"]), ("owner", "screen", ["店番号 123"]))
        e["granted_at"] = "2027-01-05"
        self.assertEqual(cl.apply_seed(led, seed, cfg(), NOW), [])
        self.assertEqual(led["accounts"]["pa"]["granted_at"], "2027-01-05")

    def test_seed_does_not_overwrite_an_observed_value(self):
        led = ledger_with(pa={"granted_at": "2026-12-30", "granted_basis": "observed"})
        cl.apply_seed(led, {"accounts": {"pa": {"granted_at": "2026-01-01"}}}, cfg(), NOW)
        self.assertEqual(led["accounts"]["pa"]["granted_at"], "2026-12-30")

    def test_mode_transitions_follow_the_order(self):
        led = ledger_with(pa={})
        self.assertEqual(cl.set_mode(led, "pa", "auto", NOW), (False, "not_allowed:human->auto"))
        self.assertEqual(cl.set_mode(led, "pa", "observe", NOW), (True, "ok"))
        self.assertEqual(cl.set_mode(led, "pa", "armed_once", NOW), (True, "ok"))
        self.assertEqual(cl.set_mode(led, "pa", "auto", NOW), (True, "ok"))
        self.assertEqual(cl.set_mode(led, "pa", "stopped", NOW), (True, "ok"))
        self.assertEqual(cl.set_mode(led, "pa", "auto", NOW), (False, "not_allowed:stopped->auto"))
        self.assertEqual(cl.set_mode(led, "pa", "human", NOW), (True, "ok"))
        self.assertEqual(cl.set_mode(led, "zz", "human", NOW), (False, "no_account"))
        self.assertEqual(cl.set_mode(led, "pa", "nope", NOW), (False, "bad_mode"))

    def test_owner_mark_sets_grant_and_clears_stop(self):
        led = ledger_with(pa={"broken_since": "2026-12-20T09:00:00+0900", "notified_for": "2027-01-08"})
        self.assertTrue(cl.mark_owner(led, "pa", date(2026, 12, 31), NOW))
        e = led["accounts"]["pa"]
        self.assertEqual((e["granted_by"], e["granted_basis"], e["granted_at"], e["broken_since"]), ("owner", "owner", "2026-12-31", None))
        self.assertFalse(cl.mark_owner(led, "zz", None, NOW))


class KpiTests(unittest.TestCase):
    def test_numbers(self):
        led = ledger_with(pa={"granted_at": "2026-10-10"}, ro={"last_ok_at": "2026-12-30T10:00:00+0900"})
        n = cl.kpi_numbers(led, cfg(), NOW)
        # pa は期限が14日以内（人の手）。ro は6日先で延長型だが、14日以内として数える。un・nm は不明
        self.assertEqual(n, {"consent_due": 2, "consent_due_human": 2, "consent_unknown": 2})
        led["accounts"]["ro"]["renew_mode"] = "observe"
        self.assertEqual(cl.kpi_numbers(led, cfg(), NOW)["consent_due_human"], 1)

    def test_unreadable_ledger_is_not_zero(self):
        self.assertEqual(cl.kpi_numbers(None, cfg(), NOW), {"consent_due": None, "consent_due_human": None, "consent_unknown": None})

    def test_kpi_build_uses_the_ledger(self):
        bank = {"updated_at": "2026-12-31T12:00:00+0900", "ok": [{"id": "pa", "label": "架空銀行P"}], "stale": [],
                "missing": [], "unlinkable": []}
        s = snap(row("架空銀行P"))
        led = ledger_with(pa={"granted_at": "2026-12-31", "granted_by": "owner"})
        rep = kpi.build(bank, s, cfg(), NOW, actions=[], history=[], consent=led)
        by = {r["key"]: r for r in rep["accounts"]}
        self.assertEqual(by["pa"]["consent"]["expires_at"], "2027-03-31")
        self.assertEqual(by["pa"]["consent"]["days_left"], 90)
        self.assertEqual(by["pa"]["consent"]["renew_mode"], "human")
        self.assertEqual(rep["kpi"]["consent_due"], 0)
        # 台帳なし（None）は今まで通り「測っていない」
        rep2 = kpi.build(bank, s, cfg(), NOW, actions=[], history=[])
        self.assertIsNone(rep2["kpi"]["consent_due"])
        self.assertIsNone(by_key(rep2)["pa"]["consent"])

    def test_empty_ledger_counts_as_not_measured(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {cl.ENV_LEDGER: str(Path(d) / "none.json")}):
                self.assertIsNone(kpi.load_consent())


def by_key(rep):
    return {r["key"]: r for r in rep["accounts"]}


class WiringTests(unittest.TestCase):
    def test_runner_updates_the_ledger_read_only_before_the_lock(self):
        runner = (REPO / "launchd" / "zaim_csv_weekly_runner.sh").read_text(encoding="utf-8")
        i = runner.index("jarvis_zaim_consent_ledger.py --update --seed --notify")
        self.assertLess(i, runner.index('PW_LOCK="${LOG_DIR}/zaim_playwright.lock"'))
        block = runner[runner.index("同意の台帳を更新する"):runner.index('PW_LOCK="${LOG_DIR}/zaim_playwright.lock"')]
        self.assertIn("JARVIS_ZAIM_CONSENT_DISABLE", block)
        self.assertIn("|| true", block)
        for pressing in ("--keepalive", "--manual-only", "--from-stale", "jarvis_zaim_reconnect", "--fetch"):
            self.assertNotIn(pressing, block)

    def test_listener_morning_hook_never_raises(self):
        import jarvis_relogin_listener as lis

        with mock.patch.object(cl, "load_ledger", side_effect=cl.LedgerError("x")):
            self.assertEqual(lis.consent_morning(), -1)

    def test_source_has_no_closing_or_pressing_calls(self):
        src = (REPO / "scripts" / "jarvis_zaim_consent_ledger.py").read_text(encoding="utf-8")
        for bad in ("complete-task", "playwright", "online_accounts.py\", \"--fetch"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
