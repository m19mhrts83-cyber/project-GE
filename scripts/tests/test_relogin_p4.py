#!/usr/bin/env python3
"""再ログイン P4（アイテム321）：サイト設定・URL ガード・dry-run・1 回だけ本番・強制時のパスワード変更。

偽のサイト・偽の画面・偽の保存先だけ。実在のサイトにも保管庫にも触れない。
"""
from __future__ import annotations

import json
import os
import re
import string
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_credential_store as store  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_relogin_requests as rq  # noqa: E402
import jarvis_relogin_site_run as run  # noqa: E402
import jarvis_relogin_sites as sites  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
NOON = datetime(2026, 12, 7, 12, 0, tzinfo=JST)
OLD_PW = "Old-Pass-0001!zz"
CODE = "482913"


def good_site(**over):
    s = {
        "id": "fakebank", "label": "架空銀行", "layer": "L3",
        "login_url": "https://login.fakebank.example/signin",
        "allowed_hosts": ["login.fakebank.example"],
        "login": {"username_selector": "#u", "password_selector": "#p", "submit_selector": "#go", "logout_selector": "#out", "logout_text": ""},
        "markers": {
            "success_selector": "#home", "wrong_password": ["IDまたはパスワードが違います"], "locked": ["ロックされました"],
            "maintenance": ["メンテナンス中"], "change_required": ["パスワードを変更してください"], "otp_required": ["認証コードを入力"],
        },
        "otp": {"channel": "none"},
        "password_change": {
            "enabled": True, "current_selector": "#cur", "new_selector": "#new", "confirm_selector": "#cfm",
            "submit_selector": "#chg", "success_text": ["変更しました"], "policy": {"min_length": 12, "max_length": 20, "symbols": "!#$%"},
        },
        "limits": {"daily_limit": 2},
    }
    s.update(over)
    return s


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.tmp)})
        self._env.start()
        audit.clear_secrets()
        store.set_notifier(None)
        self.be = store.MemoryBackend()
        self.reqs = rq.MemoryStore()

    def tearDown(self) -> None:
        store.set_notifier(None)
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def seed(self, user="user-1", pw=OLD_PW):
        self.be.set("fakebank", "username", "current", user)
        self.be.set("fakebank", "password", "current", pw)

    def audit_text(self) -> str:
        p = self.tmp / "relogin_audit.jsonl"
        return p.read_text(encoding="utf-8") if p.is_file() else ""


class ConfigTest(_Tmp):
    def test_public_yaml_has_no_real_values_and_is_not_runnable(self) -> None:
        s = sites.load_sites(private=self.tmp / "none.json")
        n = s["nomura_mochikabu"]
        self.assertEqual(n["layer"], "L3")
        self.assertEqual(n["allowed_hosts"], [])
        self.assertEqual(n["login_url"], "")
        self.assertFalse(n["password_change"]["enabled"])
        self.assertTrue(sites.validate_site(n))  # 設定が足りない＝動かない
        raw = (REPO / "config" / "relogin_sites.yaml").read_text(encoding="utf-8")
        self.assertNotRegex(raw, r"https?://")  # 公開リポに実 URL を書かない

    def test_private_overlay_deep_merges(self) -> None:
        over = {"sites": {"nomura_mochikabu": {"allowed_hosts": ["x.example"], "login": {"username_selector": "#u"}}, "new_site": {"layer": "L3"}}}
        pp = self.tmp / "p.json"
        pp.write_text(json.dumps(over), encoding="utf-8")
        s = sites.load_sites(private=pp)
        self.assertEqual(s["nomura_mochikabu"]["allowed_hosts"], ["x.example"])
        self.assertEqual(s["nomura_mochikabu"]["login"]["username_selector"], "#u")
        self.assertIn("password_selector", s["nomura_mochikabu"]["login"])  # 上書きしていない欄は残る
        self.assertEqual(s["new_site"]["layer"], "L3")

    def test_unreadable_config_raises_instead_of_empty(self) -> None:
        pp = self.tmp / "p.json"
        pp.write_text("{broken", encoding="utf-8")
        with self.assertRaises(sites.SiteConfigError):
            sites.load_sites(private=pp)
        with self.assertRaises(sites.SiteConfigError):
            sites.load_sites(path=self.tmp / "missing.yaml", private=self.tmp / "none.json")

    def test_validate(self) -> None:
        self.assertEqual(sites.validate_site(good_site()), [])
        self.assertEqual(sites.validate_site(good_site(), op="password_change"), [])
        self.assertIn("allowed_hosts", sites.validate_site(good_site(allowed_hosts=[])))
        self.assertIn("login_url_not_allowed", sites.validate_site(good_site(login_url="https://evil.example/")))
        self.assertIn("login_url_not_allowed", sites.validate_site(good_site(login_url="http://login.fakebank.example/")))
        self.assertIn("markers.wrong_password/locked", sites.validate_site(good_site(markers={**good_site()["markers"], "locked": []})))
        self.assertEqual(sites.validate_site(good_site(), op="transfer"), ["op_not_allowed:transfer"])
        pc = {**good_site()["password_change"], "enabled": False}
        self.assertIn("password_change.enabled", sites.validate_site(good_site(password_change=pc), op="password_change"))
        no_logout = good_site(login={**good_site()["login"], "logout_selector": ""})
        self.assertIn("login.logout", sites.validate_site(no_logout))
        sms = good_site(otp={"channel": "sms_messages", "sender_hint": "架空", "input_selector": "", "submit_text": ""})
        self.assertIn("otp.form", sites.validate_site(sms))

    def test_ops_are_exactly_four(self) -> None:
        # 2026-12-31 松野さんの答え（アイテム822）で「同意の更新（読み取りだけ）」が 1 つ増えた。これ以外は足さない
        self.assertEqual(sites.ALLOWED_OPS, ("login_check", "password_change", "logout", "consent_renew"))
        self.assertEqual(sites.validate_site(good_site(), op="transfer"), ["op_not_allowed:transfer"])


class UrlGuardTest(_Tmp):
    S = good_site()

    def test_host_scheme_and_forbidden_paths(self) -> None:
        ok = lambda u: sites.url_allowed(self.S, u)  # noqa: E731
        self.assertEqual(ok("https://login.fakebank.example/signin"), (True, "ok"))
        self.assertEqual(ok("about:blank"), (True, "internal"))
        self.assertEqual(ok("http://login.fakebank.example/signin")[1], "not_https")
        self.assertEqual(ok("https://evil.example/signin")[1], "host_not_allowed")
        self.assertEqual(ok("https://x.login.fakebank.example/")[1], "host_not_allowed")  # サブドメインは別
        self.assertEqual(ok("https://login.fakebank.example.evil.example/")[1], "host_not_allowed")
        for bad in (
            "https://login.fakebank.example/ib/Transfer/start",
            "https://login.fakebank.example/payment?x=1",
            "https://login.fakebank.example/menu?next=%E6%8C%AF%E8%BE%BC",  # 振込（URL エンコード）
            "https://login.fakebank.example/soukin",
            "https://login.fakebank.example/trade/order",
        ):
            self.assertEqual(ok(bad), (False, "forbidden_path"), bad)

    def test_site_specific_forbidden_pattern(self) -> None:
        s = good_site(forbidden_path_patterns=["/settings/"])
        self.assertEqual(sites.url_allowed(s, "https://login.fakebank.example/settings/profile"), (False, "forbidden_path"))

    def test_route_guard_aborts_only_disallowed_navigation(self) -> None:
        handlers: list = []

        class Page:
            def route(self, pattern, fn):
                handlers.append((pattern, fn))

        sites.install_route_guard(Page(), self.S, site_id="fakebank", run_id="r1")
        self.assertEqual(handlers[0][0], "**/*")
        fn = handlers[0][1]

        def call(url, rtype):
            route = mock.Mock()
            req = mock.Mock(url=url, resource_type=rtype)
            fn(route, req)
            return route

        r = call("https://login.fakebank.example/ib/transfer", "document")
        r.abort.assert_called_once()
        r.continue_.assert_not_called()
        r = call("https://evil.example/", "subdocument")
        r.abort.assert_called_once()
        r = call("https://login.fakebank.example/signin", "document")
        r.continue_.assert_called_once()
        r = call("https://cdn.other.example/app.js", "script")  # 画像・スクリプト等は通す（移動ではない）
        r.continue_.assert_called_once()
        self.assertIn("forbidden_path", self.audit_text())


class PasswordGenTest(_Tmp):
    def test_policy_and_secrecy(self) -> None:
        pol = {"min_length": 12, "max_length": 20, "symbols": "!#$%"}
        for _ in range(50):
            pw = sites.generate_password(pol)
            self.assertTrue(12 <= len(pw) <= 20)
            self.assertTrue(any(c in string.ascii_lowercase for c in pw))
            self.assertTrue(any(c in string.ascii_uppercase for c in pw))
            self.assertTrue(any(c in string.digits for c in pw))
            self.assertTrue(any(c in "!#$%" for c in pw))
            self.assertTrue(all(c in string.ascii_letters + string.digits + "!#$%" for c in pw))
        pw = sites.generate_password(pol)
        audit.record("x", reason=f"leak {pw}")
        self.assertNotIn(pw, self.audit_text())  # 生成した値は監査に出ようとしても伏せられる

    def test_not_constant(self) -> None:
        self.assertNotEqual(sites.generate_password(), sites.generate_password())


class ClassifyTest(unittest.TestCase):
    M = good_site()["markers"]

    def test_priority_and_unknown(self) -> None:
        c = lambda body, vis=False: sites.classify_screen(body, markers=self.M, success_visible=vis)  # noqa: E731
        self.assertEqual(c("ロックされました。IDまたはパスワードが違います"), "locked")
        self.assertEqual(c("IDまたはパスワードが違います"), "wrong_password")
        self.assertEqual(c("ただいまメンテナンス中です"), "maintenance")
        self.assertEqual(c("パスワードを変更してください", True), "change_required")
        self.assertEqual(c("認証コードを入力してください"), "otp_required")
        self.assertEqual(c("ようこそ", True), "success")
        self.assertEqual(c("見たことのない画面"), "unknown")


class FakeSession:
    def __init__(self, logins=("success",), otp="success", change="changed", logout=True):
        self.logins = list(logins)
        self.otp = otp
        self.change = change
        self._logout = logout
        self.calls: list[tuple] = []

    def login(self, u, p):
        self.calls.append(("login", p))
        return self.logins.pop(0) if self.logins else "unknown"

    def submit_otp(self, code):
        self.calls.append(("otp", code))
        return self.otp

    def change_password(self, cur, new):
        self.calls.append(("change", cur, new))
        return self.change

    def logout(self):
        self.calls.append(("logout",))
        return self._logout

    def names(self):
        return [c[0] for c in self.calls]


class LoginCheckTest(_Tmp):
    def go(self, session, site=None, **kw):
        kw.setdefault("enforce_night", False)
        return run.login_check("fakebank", site or good_site(), session, backend=self.be, request_store=self.reqs, run_id="r1", **kw)

    def kinds(self):
        return [r["kind"] for r in self.reqs.list(rq.OPEN_STATES)]

    def test_success_logs_out_counts_attempt_and_leaks_nothing(self) -> None:
        self.seed()
        s = FakeSession()
        res = self.go(s)
        self.assertEqual(res, {"status": "ok", "logout": True})
        self.assertEqual(s.names(), ["login", "logout"])
        self.assertEqual(ledger.attempts_today("fakebank"), 1)
        self.assertNotIn(OLD_PW, self.audit_text())
        self.assertNotIn("user-1", self.audit_text())

    def test_wrong_password_stops_at_once_and_never_retries(self) -> None:
        self.seed()
        s = FakeSession(logins=("wrong_password", "success"))
        res = self.go(s)
        self.assertEqual(res, {"status": "stopped", "reason": "password_wrong"})
        self.assertEqual(s.names(), ["login"])  # 打ち直し 0 回
        self.assertEqual(ledger.check("fakebank", enforce_night=False).reason, "stopped")
        self.assertEqual(self.kinds(), ["password_wrong"])
        # 止まったサイトは次も動かない
        s2 = FakeSession()
        self.assertEqual(self.go(s2)["problems"], ["ledger:stopped"])
        self.assertEqual(s2.calls, [])

    def test_locked_and_unknown_stop_the_site(self) -> None:
        for outcome, reason, kind in (("locked", "locked", "locked"), ("unknown", "unknown_screen", "unknown_screen")):
            with self.subTest(outcome):
                self.tearDown()
                self.setUp()
                self.seed()
                s = FakeSession(logins=(outcome,))
                self.assertEqual(self.go(s), {"status": "stopped", "reason": reason})
                self.assertEqual((s.names(), self.kinds()), (["login"], [kind]))

    def test_maintenance_is_not_a_stop(self) -> None:
        self.seed()
        self.assertEqual(self.go(FakeSession(logins=("maintenance",))), {"status": "maintenance"})
        self.assertTrue(ledger.check("fakebank", enforce_night=False).ok)

    def test_missing_credentials_do_not_start_or_count(self) -> None:
        s = FakeSession()
        res = self.go(s)
        self.assertEqual((res["status"], res["reason"]), ("no_credentials", "not_found"))
        self.assertEqual((s.calls, ledger.attempts_today("fakebank"), self.kinds()), ([], 0, ["missing_info"]))

    def test_incomplete_config_or_ledger_blocks_before_any_login(self) -> None:
        self.seed()
        s = FakeSession()
        res = self.go(s, site=good_site(allowed_hosts=[]))
        self.assertEqual(res["status"], "blocked")
        ledger.record_attempt("fakebank", "x")
        ledger.record_attempt("fakebank", "x")
        res = self.go(s)
        self.assertEqual(res["problems"], ["ledger:daily_limit"])
        self.assertEqual(s.calls, [])

    def test_otp_is_fetched_after_login_and_entered_once(self) -> None:
        self.seed()
        site = good_site(otp={"channel": "sms_messages", "sender_hint": "架空銀行", "digits": 6, "input_selector": "#o", "submit_text": "送信"})
        clock = iter([1000.0, 1001.0, 1002.0])
        seen: dict = {}

        def fetcher(**kw):
            seen.update(kw)
            return CODE

        s = FakeSession(logins=("otp_required",), otp="success")
        res = self.go(s, site=site, now_fn=lambda: next(clock), otp_fetcher=fetcher)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(s.names(), ["login", "otp", "logout"])
        self.assertEqual(seen["since_epoch"], 1000.0)  # ログインを押す前の時刻（それ以前の古いコードは使わない）
        self.assertEqual(seen["otp_channel"], "sms_messages")
        self.assertNotIn(CODE, self.audit_text())

    def test_otp_not_obtained_goes_to_human_and_otp_rejected_stops(self) -> None:
        self.seed()
        site = good_site(otp={"channel": "sms_messages", "sender_hint": "架空銀行", "input_selector": "#o", "submit_text": "送信"})
        s = FakeSession(logins=("otp_required",))
        res = self.go(s, site=site, otp_fetcher=lambda **kw: None)
        self.assertEqual(res, {"status": "human_needed", "need": "otp"})
        self.assertEqual((s.names(), self.kinds()), (["login"], ["otp"]))
        self.tearDown()
        self.setUp()
        self.seed()
        s = FakeSession(logins=("otp_required",), otp="wrong_password")
        res = self.go(s, site=site, otp_fetcher=lambda **kw: CODE)
        self.assertEqual(res["status"], "stopped")
        self.assertEqual(s.names().count("otp"), 1)  # コード入力 1 回

    def test_change_required_without_permission_asks_human(self) -> None:
        self.seed()
        pc = {**good_site()["password_change"], "enabled": False}
        s = FakeSession(logins=("change_required",))
        res = self.go(s, site=good_site(password_change=pc))
        self.assertEqual(res, {"status": "human_needed", "need": "password_change_required"})
        self.assertEqual(self.kinds(), ["decision"])
        self.assertNotIn("change", s.names())


class _Named(store.MemoryBackend):
    name = "fakestore"  # memory 以外の名前（一報の対象になる保存先）


class ChangePasswordTest(_Tmp):
    def setUp(self) -> None:
        super().setUp()
        self.be = _Named()

    def go(self, session, **kw):
        return run.login_check("fakebank", good_site(), session, backend=self.be, request_store=self.reqs,
                               run_id="r1", enforce_night=False, **kw)

    def test_forced_change_saves_next_first_then_promotes_after_new_login(self) -> None:
        self.seed()
        events: list = []
        store.set_notifier(events.append)
        s = FakeSession(logins=("change_required", "success"), change="changed")
        res = self.go(s)
        self.assertEqual(res, {"status": "ok", "changed": True, "promoted": True})
        names = s.names()
        self.assertEqual(names, ["login", "change", "logout", "login", "logout"])
        _, cur, new = next(c for c in s.calls if c[0] == "change")
        self.assertEqual(cur, OLD_PW)
        self.assertNotEqual(new, OLD_PW)
        # 保存先: 今＝新しい物・前＝古い物・次は空
        self.assertEqual(store.read("fakebank", "password", backend=self.be), new)
        self.assertEqual(store.read("fakebank", "password", slot="previous", backend=self.be), OLD_PW)
        self.assertFalse(store.exists("fakebank", "password", slot="next", backend=self.be))
        # 新しい方でのログイン確認に使った値は新しい物
        self.assertEqual(s.calls[3], ("login", new))
        self.assertEqual([e["event"] for e in events], ["save_next", "promote"])  # 一報は項目と時刻だけ
        text = self.audit_text()
        for v in (OLD_PW, new):
            self.assertNotIn(v, text)

    def test_next_is_saved_before_the_site_is_touched(self) -> None:
        self.seed()
        order: list[str] = []
        real = self.be.set
        self.be.set = lambda site, field, slot, value: (order.append(f"set:{slot}"), real(site, field, slot, value))[1]  # type: ignore[method-assign]

        class S(FakeSession):
            def change_password(inner, cur, new):  # noqa: N805
                order.append("site:change")
                return "changed"

        self.go(S(logins=("change_required", "success")))
        self.assertLess(order.index("set:next"), order.index("site:change"))

    def test_unknown_result_keeps_both_and_stops(self) -> None:
        self.seed()
        s = FakeSession(logins=("change_required",), change="unknown")
        res = self.go(s)
        self.assertEqual((res["status"], res["reason"], res["kept"]), ("stopped", "change_unknown", ["current", "next"]))
        self.assertTrue(store.exists("fakebank", "password", slot="next", backend=self.be))
        self.assertEqual(store.read("fakebank", "password", backend=self.be), OLD_PW)  # 今は上書きしない
        self.assertEqual(ledger.check("fakebank", enforce_night=False).reason, "stopped")

    def test_new_login_fails_but_old_works_keeps_both(self) -> None:
        self.seed()
        s = FakeSession(logins=("change_required", "unknown", "success"), change="changed")
        res = self.go(s)
        self.assertEqual((res["status"], res["reason"]), ("stopped", "new_password_failed"))
        self.assertEqual(store.read("fakebank", "password", backend=self.be), OLD_PW)  # 昇格していない
        self.assertTrue(store.exists("fakebank", "password", slot="next", backend=self.be))
        self.assertEqual(s.names().count("login"), 3)  # 確認は「次で 1 回・今で 1 回」まで

    def test_both_fail_goes_to_human(self) -> None:
        self.seed()
        s = FakeSession(logins=("change_required", "wrong_password", "wrong_password"), change="changed")
        res = self.go(s)
        self.assertEqual((res["status"], res["reason"]), ("stopped", "both_passwords_failed"))
        self.assertEqual([r["kind"] for r in self.reqs.list(rq.OPEN_STATES)], ["password_wrong"])

    def test_rejected_change_leaves_current_and_asks_human(self) -> None:
        self.seed()
        s = FakeSession(logins=("change_required",), change="rejected")
        res = self.go(s)
        self.assertEqual((res["status"], res["need"]), ("human_needed", "password_rejected"))
        self.assertEqual(store.read("fakebank", "password", backend=self.be), OLD_PW)

    def test_save_failure_never_touches_the_site(self) -> None:
        self.seed()

        class Flaky(store.MemoryBackend):
            def get(self, site, field, slot):
                v = super().get(site, field, slot)
                return v + "x" if (slot == "next" and v) else v

        self.be = Flaky()
        self.seed()
        s = FakeSession(logins=("change_required",))
        with self.assertRaises(store.CredentialStoreError):
            self.go(s)
        self.assertNotIn("change", s.names())  # 保存→読み戻しが通らなければサイトは変えない


class DryRunAndLiveOnceTest(_Tmp):
    def test_dry_run_reports_without_values_and_marks_only_when_ready(self) -> None:
        site = good_site()
        res = run.dry_run("fakebank", site, backend=self.be, now=NOON)
        self.assertFalse(res["ready"])  # 保存先に認証情報が無い
        self.assertEqual((res["has_username"], res["has_password"]), (False, False))
        self.assertFalse(run._load_marks())
        self.seed()
        res = run.dry_run("fakebank", site, backend=self.be, now=NOON)
        self.assertTrue(res["ready"])
        self.assertTrue(res["password_change_possible"])
        self.assertEqual(run._load_marks()["fakebank"]["dryrun_ok"], run.config_hash(site))
        self.assertNotIn(OLD_PW, json.dumps(res))
        self.assertNotIn("user-1", json.dumps(res))

    def test_dry_run_with_incomplete_config_is_not_ready(self) -> None:
        self.seed()
        res = run.dry_run("fakebank", good_site(allowed_hosts=[]), backend=self.be, now=NOON)
        self.assertFalse(res["ready"])
        self.assertIn("allowed_hosts", res["problems"])

    def test_live_once_requires_matching_dry_run_and_runs_only_once(self) -> None:
        site = good_site()
        self.assertEqual(run.live_once("fakebank", site)["problems"], ["dry_run_needed"])
        marks = {"fakebank": {"dryrun_ok": run.config_hash(site)}}
        run._save_marks(marks)
        # 設定を変えたら dry-run からやり直し
        changed = good_site(label="別の名前")
        self.assertEqual(run.live_once("fakebank", changed)["problems"], ["dry_run_needed"])
        marks["fakebank"]["live_once_done"] = run.config_hash(site)
        run._save_marks(marks)
        self.assertEqual(run.live_once("fakebank", site)["problems"], ["live_once_already_done"])

    def test_cli_requires_yes_for_live(self) -> None:
        import contextlib
        import io

        buf = io.StringIO()
        with mock.patch.object(sites, "load_sites", return_value={"fakebank": good_site()}), contextlib.redirect_stdout(buf):
            rc = run.main(["--site", "fakebank", "--live-once"])
        self.assertEqual(rc, 2)
        self.assertIn("yes_required", buf.getvalue())


# ---- Playwright 実装（偽の画面）


class _El:
    def __init__(self, page, name):
        self.page, self.name = page, name

    def is_visible(self):
        return True

    def fill(self, v):
        self.page.filled[self.name] = v

    def click(self):
        self.page.clicked.append(self.name)
        self.page.on_click(self.name)

    def inner_text(self, timeout=0):
        return self.page.body


class _Loc:
    def __init__(self, els):
        self.els = els

    def count(self):
        return len(self.els)

    def nth(self, i):
        return self.els[i]

    def inner_text(self, timeout=0):
        return self.els[0].inner_text()


class FakePage:
    SELECTORS = {"#u", "#p", "#go", "#out", "#cur", "#new", "#cfm", "#chg", "#home"}

    def __init__(self, *, after_login="ようこそ", home_visible=True, missing=()):
        self.body = "ログイン画面"
        self.after_login = after_login
        self.home_visible = home_visible
        self.missing = set(missing)
        self.filled: dict = {}
        self.clicked: list = []
        self.visited: list = []

    def goto(self, url, **kw):
        self.visited.append(url)

    def on_click(self, name):
        if name == "#go":
            self.body = self.after_login
        if name == "#chg":
            self.body = "変更しました"

    def locator(self, sel):
        if sel == "body":
            return _Loc([_El(self, "body")])
        if sel == "#home":
            return _Loc([_El(self, "#home")] if self.home_visible else [])
        if sel in self.SELECTORS and sel not in self.missing:
            return _Loc([_El(self, sel)])
        return _Loc([])

    def get_by_role(self, role, name="", exact=False):
        return _Loc([])

    def wait_for_timeout(self, ms):
        pass


class PlaywrightSessionTest(_Tmp):
    def test_login_success_wrong_password_and_unknown(self) -> None:
        site = good_site()
        p = FakePage()
        self.assertEqual(run.PlaywrightSession(p, site).login("u", "pw"), "success")
        self.assertEqual((p.filled["#u"], p.filled["#p"], p.clicked), ("u", "pw", ["#go"]))
        self.assertEqual(p.visited, ["https://login.fakebank.example/signin"])
        self.assertEqual(run.PlaywrightSession(FakePage(after_login="IDまたはパスワードが違います"), site).login("u", "pw"), "wrong_password")
        self.assertEqual(run.PlaywrightSession(FakePage(after_login="謎の画面", home_visible=False), site).login("u", "pw"), "unknown")

    def test_missing_field_means_unknown_and_nothing_is_typed(self) -> None:
        p = FakePage(missing={"#p"})
        self.assertEqual(run.PlaywrightSession(p, good_site()).login("u", "pw"), "unknown")
        self.assertEqual((p.filled, p.clicked), ({}, []))

    def test_login_url_outside_allowlist_is_never_opened(self) -> None:
        p = FakePage()
        s = good_site(login_url="https://evil.example/signin")
        self.assertEqual(run.PlaywrightSession(p, s).login("u", "pw"), "unknown")
        self.assertEqual(p.visited, [])

    def test_change_password_results_and_logout(self) -> None:
        site = good_site()
        p = FakePage()
        self.assertEqual(run.PlaywrightSession(p, site).change_password("old", "new"), "changed")
        self.assertEqual((p.filled["#cur"], p.filled["#new"], p.filled["#cfm"]), ("old", "new", "new"))
        self.assertEqual(run.PlaywrightSession(FakePage(missing={"#cfm"}), site).change_password("o", "n"), "unknown")
        self.assertTrue(run.PlaywrightSession(FakePage(), site).logout())
        self.assertFalse(run.PlaywrightSession(FakePage(missing={"#out"}), site).logout())


class SeparationTest(unittest.TestCase):
    def test_no_transfer_otp_import_and_no_transfer_ops(self) -> None:
        for name in ("jarvis_relogin_sites.py", "jarvis_relogin_site_run.py"):
            src = (REPO / "scripts" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*(from|import)\s+jarvis_transfer_otp\b", src, re.M), name)
            self.assertNotIn("fetch_otp(", src.replace("fetch_login_otp", ""))

    def test_transfer_side_does_not_import_site_modules(self) -> None:
        pat = re.compile(r"^\s*(from|import)\s+(jarvis_relogin_\w+|jarvis_captcha\w*)\b", re.M)
        for p in (REPO / "scripts").glob("*.py"):
            if re.search(r"transfer|ib_transfer|airwallet|sbi_net", p.name) and p.name != "jarvis_transfer_otp.py":
                self.assertIsNone(pat.search(p.read_text(encoding="utf-8")), p.name)


if __name__ == "__main__":
    unittest.main()
