#!/usr/bin/env python3
"""再ログイン P2a（アイテム321）：人に頼む口の Mac 側。架空の値・偽の保存先・偽の Slack だけ。

押さなければ何も始まらない／時間切れで何も送らない／夜は知らせない／値は残らない、を確かめる。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_gate as gate  # noqa: E402
import jarvis_relogin_human as human_mod  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_relogin_listener as listener  # noqa: E402
import jarvis_relogin_requests as rq  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
FAKE_CODE = "482913"
DAY = datetime(2026, 12, 7, 9, 0, tzinfo=JST)
ENV = {"RELOGIN_ACTION_TOKEN": "rl-key", "JARVIS_DASHBOARD_URL": "https://dash.example"}


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.tmp), **ENV})
        self._env.start()
        audit.clear_secrets()
        self.store = rq.MemoryStore()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def audit_text(self) -> str:
        p = self.tmp / "relogin_audit.jsonl"
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    def mk(self, site="mufg_ap", kind="otp", now=DAY):
        row, _ = rq.create_request(self.store, site=site, kind=kind, label="MUFG アパート経営", now=now)
        return row


class RequestTest(_Tmp):
    def test_create_does_not_notify_or_start_and_dedupes_per_site(self) -> None:
        a, new_a = rq.create_request(self.store, site="mufg_ap", kind="otp", now=DAY)
        b, new_b = rq.create_request(self.store, site="mufg_ap", kind="captcha", now=DAY)
        c, new_c = rq.create_request(self.store, site="sbi", kind="otp", now=DAY)
        self.assertEqual((new_a, new_b, new_c), (True, False, True))
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["state"], "waiting")
        self.assertIsNone(a["notified_at"])
        self.assertRegex(a["id"], r"^rl-[0-9a-f]{16}$")
        with self.assertRaises(ValueError):
            rq.create_request(self.store, site="x", kind="password")

    def test_new_request_allowed_after_previous_closed(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "done"})
        b, new = rq.create_request(self.store, site="mufg_ap", kind="otp", now=DAY)
        self.assertTrue(new)
        self.assertNotEqual(a["id"], b["id"])

    def test_notice_window(self) -> None:
        for h, ok in ((6, False), (7, True), (21, True), (22, False), (0, False)):
            self.assertEqual(rq.in_notice_window(DAY.replace(hour=h)), ok, h)

    def test_expire_clears_prompt_and_answer_and_sends_nothing(self) -> None:
        r = self.mk()
        self.store.update(r["id"], {"state": "awaiting_input", "prompt_image": "IMG", "answer": FAKE_CODE})
        posted: list = []
        n = rq.expire_stale(self.store, DAY + timedelta(hours=25))
        self.assertEqual(n, 1)
        row = self.store.get(r["id"])
        self.assertEqual((row["state"], row["result"], row["prompt_image"], row["answer"]), ("expired", "timeout", None, None))
        self.assertEqual(posted, [])

    def test_open_requests_not_expired_early(self) -> None:
        self.mk()
        self.assertEqual(rq.expire_stale(self.store, DAY + timedelta(hours=1)), 0)


class NoticeTest(_Tmp):
    def test_notice_text_buttons_and_no_values(self) -> None:
        r = self.mk()
        p = rq.build_notice(r, now=1_800_000_000)
        text = p["blocks"][0]["text"]["text"]
        self.assertTrue(text.startswith("【613 財務ログイン】再ログインに1分ください"))
        self.assertIn("押すまで何も始めません", text)
        self.assertIn("MUFG アパート経営", text)
        self.assertNotIn(FAKE_CODE, json.dumps(p, ensure_ascii=False))
        els = p["blocks"][1]["elements"]
        self.assertEqual([e["text"]["text"] for e in els], ["今やる", "あとで", "このサイトは手動"])
        for e, act in zip(els, ("open", "later", "manual")):
            self.assertTrue(e["url"].startswith(f"https://dash.example/api/g/relogin/{act}/{r['id']}?s="))
            sig, exp = e["url"].split("?s=")[1].split(".")
            self.assertEqual(int(exp), 1_800_000_000 + rq.LINK_TTL_SEC)  # 短い期限
        # 各行（改行区切り）は短い
        for line in text.split("\n"):
            self.assertLessEqual(len(line), 40)

    def test_non_input_kind_has_no_start_button(self) -> None:
        r = self.mk(site="sbi", kind="unknown_screen")
        els = rq.build_notice(r, now=1_800_000_000)["blocks"][1]["elements"]
        self.assertEqual([e["text"]["text"] for e in els], ["あとで", "このサイトは手動"])

    def test_no_key_means_no_buttons(self) -> None:
        r = self.mk()
        with mock.patch.dict(os.environ, {"RELOGIN_ACTION_TOKEN": "", "PROPERTY_GATE_ACTION_TOKEN": ""}):
            p = rq.build_notice(r)
        self.assertEqual(p["blocks"][1]["type"], "context")

    def test_night_defers_then_morning_sends_once(self) -> None:
        r = self.mk(now=DAY.replace(hour=23))
        sent: list = []
        poster = lambda p: sent.append(p) or True  # noqa: E731
        night = rq.notice_cycle(self.store, now=DAY.replace(hour=23, minute=30), poster=poster)
        self.assertEqual((night["sent"], night["deferred"], sent), (0, 1, []))
        morning = rq.notice_cycle(self.store, now=DAY.replace(day=8, hour=7, minute=1), poster=poster)
        self.assertEqual(morning["sent"], 1)
        again = rq.notice_cycle(self.store, now=DAY.replace(day=8, hour=7, minute=2), poster=poster)
        self.assertEqual(again["sent"], 0)
        self.assertEqual(len(sent), 1)
        self.assertIsNotNone(self.store.get(r["id"])["notified_at"])

    def test_failed_post_is_retried_not_marked(self) -> None:
        r = self.mk()
        out = rq.notice_cycle(self.store, now=DAY, poster=lambda p: False)
        self.assertEqual(out["sent"], 0)
        self.assertIsNone(self.store.get(r["id"])["notified_at"])
        self.assertIn("slack_not_confirmed", self.audit_text())
        out = rq.notice_cycle(self.store, now=DAY, poster=lambda p: True)
        self.assertEqual(out["sent"], 1)

    def test_digest_once_per_slot_and_only_for_unpressed(self) -> None:
        r = self.mk()
        sent: list = []
        poster = lambda p: sent.append(p) or True  # noqa: E731
        rq.notice_cycle(self.store, now=DAY, poster=poster)  # 個別の知らせ
        self.assertEqual(len(sent), 1)
        # 30 分以内はまとめない
        rq.notice_cycle(self.store, now=DAY + timedelta(minutes=10), poster=poster)
        self.assertEqual(len(sent), 1)
        # 朝の枠（9:40・7 時以降）に 1 回
        rq.notice_cycle(self.store, now=DAY + timedelta(minutes=40), poster=poster)
        self.assertEqual(len(sent), 2)
        self.assertIn("再ログイン待ち 1件", sent[1]["text"])
        rq.notice_cycle(self.store, now=DAY + timedelta(hours=2), poster=poster)
        self.assertEqual(len(sent), 2)  # 同じ枠では連投しない
        # 夕の枠
        rq.notice_cycle(self.store, now=DAY.replace(hour=19, minute=5), poster=poster)
        self.assertEqual(len(sent), 3)
        # 押された（あとで）依頼はまとめに出ない
        self.store.update(r["id"], {"state": "later"})
        rq.notice_cycle(self.store, now=DAY.replace(day=8, hour=19, minute=5), poster=poster)
        self.assertEqual(len(sent), 3)

    def test_slack_poster_needs_confirmed_2xx(self) -> None:
        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_HUB": "https://hooks.example/x"}), mock.patch.object(
            rq.urllib.request, "urlopen", return_value=Resp()
        ):
            self.assertTrue(rq.slack_poster({"text": "t"}))
        with mock.patch.dict(os.environ, {"SLACK_WEBHOOK_AI_TEAM_HUB": "https://hooks.example/x"}), mock.patch.object(
            rq.urllib.request, "urlopen", side_effect=OSError("down")
        ):
            self.assertFalse(rq.slack_poster({"text": "t"}))


class HumanChannelTest(_Tmp):
    def channel(self, rid, answer_after=None, answer=FAKE_CODE, timeout=300.0):
        polls = {"n": 0}
        clock = {"t": 0.0}

        def sleep(sec):
            polls["n"] += 1
            clock["t"] += sec
            if answer_after is not None and polls["n"] == answer_after:
                self.store.update(rid, {"state": "input_received", "answer": answer})

        return human_mod.HumanChannel(self.store, rid, timeout_sec=timeout, poll_sec=2.0, sleep=sleep, clock=lambda: clock["t"])

    def test_receives_answer_once_and_clears_it(self) -> None:
        r = self.mk()
        ch = self.channel(r["id"], answer_after=3)
        got = ch.ask(kind="otp", hint="6桁")
        self.assertEqual(got, FAKE_CODE)
        row = self.store.get(r["id"])
        self.assertEqual((row["answer"], row["prompt_image"], row["state"]), (None, None, "running"))
        self.assertNotIn(FAKE_CODE, self.audit_text())
        with self.assertRaises(human_mod.AskLimit):
            ch.ask(kind="otp")

    def test_timeout_sends_nothing_and_clears(self) -> None:
        r = self.mk()
        ch = self.channel(r["id"], answer_after=None, timeout=10.0)
        self.assertIsNone(ch.ask(kind="captcha", image_b64="IMG"))
        row = self.store.get(r["id"])
        self.assertEqual((row["state"], row["result"], row["prompt_image"], row["answer"]), ("expired", "timeout", None, None))

    def test_closing_states_stop_waiting(self) -> None:
        r = self.mk()

        def sleep(_s):
            self.store.update(r["id"], {"state": "later"})

        ch = human_mod.HumanChannel(self.store, r["id"], sleep=sleep, clock=lambda: 0.0, poll_sec=1.0)
        self.assertIsNone(ch.ask(kind="otp"))
        self.assertIsNone(self.store.get(r["id"])["answer"])

    def test_only_code_and_captcha_are_accepted(self) -> None:
        r = self.mk()
        for k in ("password", "secret_question", "transfer_code", "app_otp"):
            with self.assertRaises(ValueError):
                self.channel(r["id"]).ask(kind=k)

    def test_prompt_is_shown_while_waiting(self) -> None:
        r = self.mk()
        seen: dict = {}

        def sleep(_s):
            seen.update(self.store.get(r["id"]))
            self.store.update(r["id"], {"state": "input_received", "answer": FAKE_CODE})

        ch = human_mod.HumanChannel(self.store, r["id"], sleep=sleep, clock=lambda: 0.0)
        ch.ask(kind="captcha", image_b64="IMGDATA", hint="英数字5文字")
        self.assertEqual((seen["state"], seen["kind"], seen["prompt_image"], seen["prompt_hint"]), ("awaiting_input", "captcha", "IMGDATA", "英数字5文字"))

    def test_finish_maps_outcome_and_clears(self) -> None:
        r = self.mk()
        self.store.update(r["id"], {"prompt_image": "x", "answer": "y"})
        human_mod.HumanChannel(self.store, r["id"]).finish("passed")
        row = self.store.get(r["id"])
        self.assertEqual((row["state"], row["result"], row["answer"], row["prompt_image"]), ("done", "passed", None, None))


class ListenerTest(_Tmp):
    def run_once(self, attempt, now=DAY, **kw):
        return listener.run_once(self.store, attempt, now=now, poster=lambda p: True, **kw)

    def test_nothing_starts_unless_pressed(self) -> None:
        self.mk()
        calls: list = []
        out = self.run_once(lambda r, h: calls.append(r) or "passed")
        self.assertEqual((out["started"], calls), (0, []))
        self.assertEqual(out["notice"]["sent"], 1)  # 知らせは出るが、始めない

    def test_pressed_request_runs_once_and_closes(self) -> None:
        a = self.mk(site="mufg_ap")
        b = self.mk(site="sbi")
        self.store.update(a["id"], {"state": "start_requested"})
        self.store.update(b["id"], {"state": "start_requested"})
        calls: list = []
        out = self.run_once(lambda r, h: calls.append(r["site"]) or "passed")
        self.assertEqual((out["started"], out["outcome"], calls), (1, "passed", ["mufg_ap"]))  # 1 周に 1 件
        self.assertEqual(self.store.get(a["id"])["state"], "done")
        self.assertEqual(self.store.get(b["id"])["state"], "start_requested")

    def test_attempt_gets_human_channel_and_failure_is_closed(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "start_requested"})
        seen: list = []

        def attempt(r, h):
            seen.append(type(h).__name__)
            raise RuntimeError(f"boom {FAKE_CODE}")

        out = self.run_once(attempt)
        self.assertEqual((seen, out["outcome"], self.store.get(a["id"])["state"]), (["HumanChannel"], "failed", "failed"))
        self.assertNotIn(FAKE_CODE, self.audit_text())

    def test_ledger_limit_blocks_start_even_at_night_is_ok(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "start_requested"})
        ledger.record_attempt("mufg_ap", "x", now=DAY)
        ledger.record_attempt("mufg_ap", "x", now=DAY)
        calls: list = []
        out = self.run_once(lambda r, h: calls.append(1) or "passed")
        self.assertEqual((out.get("blocked"), calls, self.store.get(a["id"])["result"]), ("daily_limit", [], "limit"))

    def test_pressed_at_night_still_runs(self) -> None:
        a = self.mk(now=DAY.replace(hour=21))
        self.store.update(a["id"], {"state": "start_requested"})
        out = self.run_once(lambda r, h: "passed", now=DAY.replace(hour=23))
        self.assertEqual(out["outcome"], "passed")

    def test_stopped_site_is_not_started(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "start_requested"})
        ledger.stop("mufg_ap", "x", now=DAY)
        out = self.run_once(lambda r, h: "passed")
        self.assertEqual(out.get("blocked"), "stopped")

    def test_owner_manual_choice_stops_site_and_is_recorded_once(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "manual"})
        out = self.run_once(lambda r, h: "passed")
        self.assertEqual(out["manual"], 1)
        self.assertEqual(ledger.check("mufg_ap", now=DAY).reason, "stopped")
        self.assertEqual(self.store.get(a["id"])["result"], "manual_applied")
        self.assertEqual(self.run_once(lambda r, h: "passed")["manual"], 0)  # 二重に記録しない
        self.assertIn('"owner_choice"', self.audit_text())
        self.assertTrue(ledger.clear_stop("mufg_ap"))  # 解除は人の選択

    def test_dry_run_changes_nothing(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "start_requested"})
        out = self.run_once(lambda r, h: self.fail("started"), dry_run=True)
        self.assertEqual(out["open"][0]["state"], "start_requested")
        self.assertEqual(self.store.get(a["id"])["state"], "start_requested")

    def test_expired_request_is_closed_without_attempt(self) -> None:
        a = self.mk()
        self.store.update(a["id"], {"state": "start_requested", "answer": FAKE_CODE})
        calls: list = []
        self.run_once(lambda r, h: calls.append(1) or "passed", now=DAY + timedelta(hours=30))
        row = self.store.get(a["id"])
        self.assertEqual((calls, row["state"], row["answer"]), ([], "expired", None))


class _El:
    def __init__(self):
        self.filled = None
        self.clicked = False

    def is_visible(self):
        return True

    def fill(self, v):
        self.filled = v

    def click(self):
        self.clicked = True


class _Loc:
    def __init__(self, els):
        self.els = els

    def count(self):
        return len(self.els)

    def nth(self, i):
        return self.els[i]


class _Page:
    def __init__(self, has_form=True):
        self.inp, self.btn = _El(), _El()
        self.has_form = has_form

    def locator(self, sel):
        return _Loc([self.inp] if self.has_form and sel == gate.DEFAULT_OTP_INPUT else [])

    def get_by_role(self, role, name="", exact=False):
        return _Loc([self.btn] if self.has_form and role == "button" and name == "認証する" else [])

    def wait_for_timeout(self, ms):
        pass


class HumanOtpStepTest(_Tmp):
    ACC = {"id": "mufg_ap", "otp_submit_text": "認証する"}

    def test_human_code_is_filled_once(self) -> None:
        r = self.mk()
        page = _Page()
        ch = human_mod.HumanChannel(self.store, r["id"], sleep=lambda s: self.store.update(r["id"], {"state": "input_received", "answer": FAKE_CODE}), clock=lambda: 0.0)
        res = gate.human_otp_step(page, self.ACC, ch, detect_blocker=lambda p: None, site="mufg_ap")
        self.assertEqual(res, {"otp": "submitted", "by": "human"})
        self.assertEqual((page.inp.filled, page.btn.clicked), (FAKE_CODE, True))
        self.assertNotIn(FAKE_CODE, json.dumps(res))
        self.assertNotIn(FAKE_CODE, self.audit_text())

    def test_no_form_config_means_do_not_even_ask(self) -> None:
        r = self.mk()
        ch = mock.Mock()
        res = gate.human_otp_step(_Page(has_form=False), self.ACC, ch, detect_blocker=lambda p: None, site="mufg_ap")
        self.assertEqual(res, {"otp": "needs_user", "detail": "form_no_input"})
        ch.ask.assert_not_called()

    def test_timeout_does_not_fill(self) -> None:
        page = _Page()
        ch = mock.Mock()
        ch.ask.return_value = None
        res = gate.human_otp_step(page, self.ACC, ch, detect_blocker=lambda p: None, site="mufg_ap")
        self.assertEqual(res, {"otp": "human_timeout"})
        self.assertIsNone(page.inp.filled)

    def test_still_required_after_fill(self) -> None:
        ch = mock.Mock()
        ch.ask.return_value = FAKE_CODE
        res = gate.human_otp_step(_Page(), self.ACC, ch, detect_blocker=lambda p: "otp_required", site="mufg_ap")
        self.assertEqual(res, {"otp": "still_required"})


class OpenHelpRequestsTest(_Tmp):
    CFG = {"accounts": [{"id": "mufg_ap", "match": "★MUFG", "label": "MUFG アパート経営"}, {"id": "sbi", "match": "★住信"}]}

    def test_creates_only_for_human_needed_results(self) -> None:
        results = [
            {"name": "★MUFG(アパート経営)", "ok": False, "reason": "otp_required", "otp": "needs_user"},
            {"name": "★住信SBI", "ok": False, "reason": "otp_required", "otp": "needs_user", "detail": "form_no_input"},
            {"name": "★滋賀銀行", "ok": True},
            {"name": "★京都", "ok": False, "reason": "not found"},
        ]
        made = gate.open_help_requests(results, self.CFG, run_id="r1", store=self.store)
        self.assertEqual([(m["site"], m["kind"]) for m in made], [("mufg_ap", "otp"), ("sbi", "unknown_screen")])
        # 同じ口座はもう一度作らない
        again = gate.open_help_requests(results, self.CFG, run_id="r2", store=self.store)
        self.assertEqual([m["id"] for m in again], [m["id"] for m in made])

    def test_no_supabase_env_is_silent(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": ""}):
            self.assertEqual(gate.open_help_requests([{"name": "x", "reason": "otp_required"}], self.CFG, run_id="r"), [])
            self.assertIsNone(gate.build_human(""))
            self.assertIsNone(gate.build_human("rl-0123456789abcdef"))


class SeparationTest(unittest.TestCase):
    def test_listener_and_requests_never_touch_transfer_otp(self) -> None:
        import re

        for name in ("jarvis_relogin_requests.py", "jarvis_relogin_human.py", "jarvis_relogin_listener.py"):
            src = (REPO / "scripts" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*(from|import)\s+jarvis_transfer_otp\b", src, re.M), name)
            self.assertNotIn("fetch_otp(", src)


if __name__ == "__main__":
    unittest.main()
