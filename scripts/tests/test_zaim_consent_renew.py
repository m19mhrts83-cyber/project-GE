#!/usr/bin/env python3
"""Zaim 連携の同意の自動更新の枠組み（アイテム822 段6a）。

偽の銀行・偽の画面・偽の保存先・架空の値だけ。ブラウザ・ネットワーク・実在のサイト・保管庫・Supabase には触れない。
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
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
import jarvis_relogin_site_run as site_run  # noqa: E402
import jarvis_relogin_sites as sites  # noqa: E402
import jarvis_zaim_consent_ledger as cl  # noqa: E402
import jarvis_zaim_consent_renew as cr  # noqa: E402
import jarvis_zaim_link_log as linklog  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
NOON = datetime(2027, 1, 4, 12, 0, tzinfo=JST)
BROKEN = "2027-01-04T09:00:00+0900"
SITE = "fakebank"
ACC = "fb"

# 架空の値（どこにも出てはいけない物）
PW = "Fake-Pass-zz!Q"
STORE_NO = "STORE-zeta-x"
ACCOUNT_NO = "ACCT-omega-k"
CODE = "CODE-kappa"
VALUES = (PW, STORE_NO, ACCOUNT_NO, CODE)

TERMS = "この同意は、残高と入出金明細を照会するためのものです。\n有効期間は同意の日から 90 日です。"
SCOPE = ["残高の照会", "入出金明細の照会"]
ROSTER = {"accounts": [
    {"id": ACC, "label": "架空銀行F", "link_method": "api", "consent_days": 90, "online_match": ["架空銀行F"]},
    {"id": "other", "label": "架空銀行G", "link_method": "api", "online_match": ["架空銀行G"]},
]}


def good_site(**consent_over):
    consent = {
        "account": ACC,
        "fields": [{"name": "store_no", "selector": "#store"}, {"name": "account_no", "selector": "#acct"}],
        "login_marker": ["口座番号を入力"], "consent_marker": ["連携に同意する"],
        "scope_selector": "#scope li", "scope_allowlist": list(SCOPE),
        "terms_selector": "#terms", "terms_fingerprint": cr.terms_fingerprint(TERMS),
        "agree_selector": "#agree",
    }
    consent.update(consent_over)
    return {
        "id": SITE, "label": "架空銀行F", "layer": "L3",
        "allowed_hosts": ["consent.fakebank.example"],
        "login": {"password_selector": "#p", "submit_selector": "#go"},
        "markers": {"wrong_password": ["パスワードが違います"], "locked": ["ロックされました"]},
        "otp": {"channel": "none"},
        "consent": consent,
    }


def good_page(**over):
    page = {"scope_items": list(SCOPE), "scope_text": "許可する内容: 残高の照会 入出金明細の照会", "terms_text": TERMS,
            "agree_count": 1, "agree_labels": ["同意する"], "field_names": ["店番号", "口座番号", "パスワード"]}
    page.update(over)
    return page


def decision(did, **over):
    d = {"decision_id": did, "item": "架空の事項", "ai_proposal": "", "owner_choice": "", "owner_reason": "",
         "target": "架空", "scope": "次回基準", "valid_until": None, "revoked": False, "revision": None, "run_id": None,
         "recorded_at": "2026-12-31T12:00:00+0900", "status": "adopted"}
    d.update(over)
    return d


def good_policy(*extra):
    return {"version": 1, "decisions": [
        decision("zaim-q1"), decision("zaim-q2"), decision("zaim-q3"),
        decision("zaim-copy-fakebank", kind="password_copy", site=SITE, account=ACC,
                 recorded_at="2027-01-02T10:00:00+0900"), *extra,
    ]}


class FakeSession:
    """偽の画面。決めた順に画面の語を返すだけ。受け取った値はメモリに持つ（テストが漏れを確かめるため）。"""

    def __init__(self, *, opened="ok", screen="login", after_login="consent", after_otp="consent", page=None,
                 after_agree="returned", raise_at=""):
        self.opened, self._screen, self.after_login, self.after_otp = opened, screen, after_login, after_otp
        self.page, self.after_agree, self.raise_at = page if page is not None else good_page(), after_agree, raise_at
        self.calls: list[str] = []
        self.got: dict = {}

    def _call(self, name):
        self.calls.append(name)
        if self.raise_at == name:
            # 本物の例外文には入力した値が混ざりうる。捨てられることを確かめるために、わざと入れる
            raise RuntimeError(f"locator failed while typing {PW} / {ACCOUNT_NO}")

    def open_relink(self):
        self._call("open_relink")
        return self.opened

    def screen(self):
        self._call("screen")
        return self._screen

    def login(self, values, password):
        self.got = {"values": dict(values), "password": password}
        self._call("login")
        return self.after_login

    def submit_otp(self, code):
        self.got["code"] = code
        self._call("submit_otp")
        return self.after_otp

    def consent_page(self):
        self._call("consent_page")
        return self.page

    def press_agree(self):
        self._call("press_agree")
        return self.after_agree

    def close(self):
        self.calls.append("close")


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {
            "JARVIS_RELOGIN_STATE_DIR": str(self.tmp),
            "JARVIS_ZAIM_LINK_LOG": str(self.tmp / "zaim_link_actions.jsonl"),
            "JARVIS_ZAIM_CONSENT_LEDGER": str(self.tmp / "zaim_consent_ledger.private.json"),
            "JARVIS_ZAIM_AUTO_POLICY": str(self.tmp / "zaim_auto_policy.private.json"),
            "JARVIS_ZAIM_CONSENT_OBSERVE_LOG": str(self.tmp / "zaim_consent_observe.private.jsonl"),
        })
        self._env.start()
        for k in ("JARVIS_RELOGIN_DISABLE", "JARVIS_ZAIM_CONSENT_RENEW_DISABLE", "DEBUG"):
            os.environ.pop(k, None)
        audit.clear_secrets()
        store.set_notifier(None)
        self.be = store.MemoryBackend()
        self.reqs = rq.MemoryStore()
        self.site = good_site()
        self.sites = {SITE: self.site}
        self.policy = good_policy()
        self.led = self.make_ledger("armed_once")
        self.saved: list[dict] = []
        self.seed()
        self.mark_dry_run()

    def tearDown(self) -> None:
        store.set_notifier(None)
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def fresh(self) -> None:
        """同じテストの中で、状態を作り直す（片付けてから用意し直す）。"""
        self.tearDown()
        self.setUp()

    # ---- 用意
    def make_ledger(self, mode="armed_once", **fields):
        led = cl.empty_ledger()
        e = cl.ensure_entry(led, ROSTER["accounts"][0])
        e.update({"renew_mode": mode, "broken_since": BROKEN, "granted_at": "2026-10-06", "granted_by": "owner",
                  "granted_basis": "owner"})
        e.update(fields)
        return led

    def entry(self):
        return self.led["accounts"][ACC]

    def seed(self):
        self.be.set(SITE, "store_no", "current", STORE_NO)
        self.be.set(SITE, "account_no", "current", ACCOUNT_NO)
        self.be.set(SITE, "password", "current", PW)

    def mark_dry_run(self, site=None):
        m = site_run._load_marks()
        m.setdefault(SITE, {})["consent_dryrun_ok"] = site_run.config_hash(site or self.site)
        site_run._save_marks(m)

    def persist(self, data):
        self.saved.append(copy.deepcopy(data))

    def select(self, *, now=NOON, env=None, policy="use", led="use", sites_=None, roster=ROSTER, preflight=None, policy_error=""):
        return cr.select_targets(
            sites_ if sites_ is not None else self.sites,
            consent_ledger=self.led if led == "use" else led, policy=self.policy if policy == "use" else policy,
            roster_cfg=roster, now=now, marks=site_run._load_marks(), backend=self.be, env=env,
            preflight=preflight or (lambda ch: (True, "ok")), policy_error=policy_error,
        )

    def target(self, **kw):
        t = self.select(**kw)
        self.assertEqual(len(t), 1)
        return t[0]

    def renew(self, session, *, target=None, persist="use", now=NOON, env=None, otp_fetcher=None, site=None):
        return cr.renew_one(
            target or self.target(), site or self.site, session, consent_ledger=self.led,
            persist=self.persist if persist == "use" else persist, now=now, run_id="consent-test-run", backend=self.be,
            request_store=self.reqs, env=env, now_fn=lambda: 0.0,
            otp_fetcher=otp_fetcher or (lambda **kw: None),
        )

    # ---- 読み戻し
    def links(self):
        return linklog.load(days=None) or []

    def audit_rows(self):
        p = self.tmp / "relogin_audit.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []

    def everything_written(self) -> str:
        out = []
        for p in sorted(self.tmp.rglob("*")):
            if p.is_file():
                out.append(p.read_text(encoding="utf-8", errors="replace"))
        out.append(json.dumps(self.led, ensure_ascii=False))
        out.append(json.dumps(self.saved, ensure_ascii=False))
        out.append(json.dumps([r for r in self.reqs.rows.values()], ensure_ascii=False))
        return "\n".join(out)

    def assert_no_values(self, *more: str) -> None:
        blob = self.everything_written() + "\n".join(more)
        for v in VALUES:
            self.assertNotIn(v, blob)

    def assert_stopped(self, res, reason, *, status="stopped", kind="decision"):
        self.assertEqual((res["status"], res["reason"]), (status, reason))
        self.assertEqual(ledger.check(SITE, now=NOON).reason, "stopped")  # 再ログイン台帳で止まる
        e = self.entry()
        self.assertEqual((e["renew_mode"], e["stopped_reason"]), ("stopped", reason))  # 同意の台帳でも止まる
        self.assertEqual([r["kind"] for r in self.reqs.rows.values()], [kind])  # 依頼の行は 1 件
        self.assertEqual(self.links()[-1]["result"], reason)
        self.assertFalse(linklog.is_success(self.links()[-1]))
        self.assertTrue(self.saved)  # 台帳を保存した
        self.assertEqual(self.select()[0]["eligible"], False)  # 同じ回にやり直さない


# ---------------------------------------------------------------- 同意ページの確かめ


class ConsentPageTest(unittest.TestCase):
    def check(self, site=None, **page):
        return cr.check_consent_page(site or good_site(), good_page(**page))

    def test_readonly_scope_and_same_terms_is_ok(self) -> None:
        r = self.check()
        self.assertEqual((r["reason"], r["scope_ok"], r["terms_match"], r["scope_items"]), ("ok", True, True, 2))

    def test_spacing_and_width_do_not_matter(self) -> None:
        r = self.check(scope_items=["残高の 照会", "　入出金明細の照会\n"], terms_text=TERMS.replace("。", "。 \n　"))
        self.assertEqual(r["reason"], "ok")
        self.assertEqual(cr.terms_fingerprint(" a　b\n"), cr.terms_fingerprint("ab"))

    def test_item_outside_the_allowlist_is_not_readonly(self) -> None:
        r = self.check(scope_items=[*SCOPE, "住所の照会"])
        self.assertEqual((r["reason"], r["off_list"], r["scope_ok"]), ("scope_not_readonly", 1, False))

    def test_forbidden_word_anywhere_in_the_scope_area_stops(self) -> None:
        for word in ("振込", "送金", "振替", "出金", "お支払い", "登録の変更", "Transfer",
                     "購入", "売却", "売買", "注文", "お申込", "申し込み"):
            r = self.check(scope_text=f"許可する内容: 残高の照会 {word}")
            self.assertEqual((r["reason"], r["forbidden"]), ("scope_not_readonly", True), word)
        # 許可リストに書いてあっても、禁止の語を含む項目は通さない
        s = good_site(scope_allowlist=[*SCOPE, "振込の受付"])
        self.assertEqual(self.check(s, scope_items=[*SCOPE, "振込の受付"])["reason"], "scope_not_readonly")

    def test_only_listed_readonly_compounds_are_exempt_from_the_withdrawal_word(self) -> None:
        self.assertEqual(cr.BENIGN_COMPOUNDS, ("入出金明細", "入出金履歴", "入出金照会"))  # 足す時は意図して 1 つずつ
        self.assertFalse(self.check()["forbidden"])  # 「入出金明細の照会」は「出金」と読まない
        for word in ("入出金明細の照会", "入出金履歴", "入出金 照会", "入出金明細・入出金履歴の照会"):
            s = good_site(scope_allowlist=[*SCOPE, word])
            r = self.check(s, scope_items=[*SCOPE, word], scope_text=f"許可する内容: 残高の照会 {word}")
            self.assertEqual((r["reason"], r["forbidden"]), ("ok", False), word)
        s = good_site(scope_allowlist=[*SCOPE, "出金"])
        self.assertTrue(self.check(s, scope_items=[*SCOPE, "出金"])["forbidden"])

    def test_bare_deposit_and_withdrawal_in_free_text_stops(self) -> None:
        # 裸の「入出金」は読み取りの語と見なさない。権限の欄の自由文にあれば押さない
        for text in ("入出金", "入出金の受付", "入出金を行います", "入出金サービス", "ご入出金"):
            r = self.check(scope_text=f"許可する内容: 残高の照会 入出金明細の照会 {text}")
            self.assertEqual((r["reason"], r["forbidden"], r["scope_ok"]), ("scope_not_readonly", True, False), text)
        # 項目として出ても、許可リストに書いてあっても通さない
        s = good_site(scope_allowlist=[*SCOPE, "入出金"])
        r = self.check(s, scope_items=[*SCOPE, "入出金"])
        self.assertEqual((r["reason"], r["off_list"], r["forbidden"]), ("scope_not_readonly", 0, True))
        # 読み取りの複合語を除いた跡で、前後の字がつながって禁止の語が消えることも、新しく出来ることも無い
        self.assertTrue(self.check(scope_text="入出金明細 出金の受付")["forbidden"])
        self.assertTrue(self.check(scope_text="出金入出金明細")["forbidden"])
        self.assertFalse(self.check(scope_text="出入出金明細金")["forbidden"])

    def test_unreadable_scope_is_never_ok(self) -> None:
        self.assertEqual(self.check(scope_items=[])["reason"], "scope_not_readonly")
        self.assertEqual(self.check(scope_items=None)["reason"], "scope_not_readonly")
        self.assertEqual(self.check(good_site(scope_allowlist=[]))["reason"], "scope_not_readonly")

    def test_changed_or_missing_terms_stop(self) -> None:
        self.assertEqual(self.check(terms_text=TERMS + "振込にも使います。")["reason"], "terms_changed")
        self.assertEqual(self.check(terms_text="")["reason"], "terms_changed")
        self.assertEqual(self.check(good_site(terms_fingerprint=""))["reason"], "terms_changed")

    def test_scope_is_checked_before_terms(self) -> None:
        self.assertEqual(self.check(scope_items=["振込"], terms_text="別の文")["reason"], "scope_not_readonly")

    def test_site_can_only_add_forbidden_words(self) -> None:
        s = good_site(forbidden_scope_words=["住所"], scope_allowlist=[*SCOPE, "住所の照会"])
        self.assertEqual(self.check(s, scope_items=[*SCOPE, "住所の照会"])["reason"], "scope_not_readonly")
        self.assertIn("振込", cr.forbidden_words(s))


class ConsentConfigTest(unittest.TestCase):
    def test_good_config_passes_and_op_is_allowed(self) -> None:
        self.assertEqual(sites.validate_consent(good_site()), [])
        self.assertEqual(sites.validate_site(good_site(), op="consent_renew"), [])
        self.assertIn("consent_renew", sites.ALLOWED_OPS)

    def test_public_yaml_site_cannot_run_consent(self) -> None:
        s = sites.load_sites(private=Path("/nonexistent/none.json"))
        for site in s.values():
            self.assertTrue(sites.validate_site(site, op="consent_renew"))  # 公開の設定だけでは動かない

    def test_missing_parts_are_listed(self) -> None:
        no = good_site()
        no.pop("consent")
        self.assertEqual(sites.validate_consent(no), ["consent"])
        for key in ("account", "login_marker", "consent_marker", "scope_selector", "terms_selector", "scope_allowlist",
                    "agree_selector"):
            self.assertIn(f"consent.{key}", sites.validate_consent(good_site(**{key: "" if "selector" in key or key == "account" else []})))
        self.assertIn("consent.terms_fingerprint", sites.validate_consent(good_site(terms_fingerprint="abc")))
        self.assertIn("allowed_hosts", sites.validate_consent({**good_site(), "allowed_hosts": []}))
        self.assertIn("markers.wrong_password/locked", sites.validate_consent({**good_site(), "markers": {"locked": ["x"]}}))
        self.assertIn("login.password_selector", sites.validate_consent({**good_site(), "login": {"submit_selector": "#go"}}))
        sms = {**good_site(), "otp": {"channel": "sms_messages", "sender_hint": "", "input_selector": ""}}
        self.assertIn("otp.form", sites.validate_consent(sms))

    def test_fields_must_be_named_unique_and_never_the_password(self) -> None:
        for bad in ([], [{"name": "store_no", "selector": ""}], [{"name": "Store No", "selector": "#s"}],
                    [{"name": "password", "selector": "#p"}],
                    [{"name": "store_no", "selector": "#a"}, {"name": "store_no", "selector": "#b"}]):
            self.assertIn("consent.fields", sites.validate_consent(good_site(fields=bad)))

    def test_observe_needs_less_but_press_modes_need_everything(self) -> None:
        early = good_site(scope_allowlist=[], terms_fingerprint="", agree_selector="")
        self.assertEqual(sites.validate_consent(early, mode="observe"), [])
        for mode in ("armed_once", "auto"):
            self.assertEqual(
                sites.validate_consent(early, mode=mode),
                ["consent.scope_allowlist", "consent.terms_fingerprint", "consent.agree_selector"],
            )
        self.assertEqual(sites.validate_consent(good_site(), mode="human"), ["consent_mode_not_allowed:human"])


# ---------------------------------------------------------------- 方針の記録


class PolicyTest(_Tmp):
    def basis(self, policy):
        return cr.policy_basis(policy, site_id=SITE, account_id=ACC, today=NOON.date())

    def test_adopted_decisions_are_applied_with_their_ids(self) -> None:
        self.assertEqual(self.basis(good_policy()), (True, ["zaim-q1", "zaim-q3", "zaim-copy-fakebank"], "ok"))
        by_account = {"decisions": [decision("zaim-q1"), decision("zaim-q3"), decision("c2", kind="password_copy", account=ACC)]}
        self.assertEqual(self.basis(by_account), (True, ["zaim-q1", "zaim-q3", "c2"], "ok"))  # site は書かなくてよい

    def test_base_answers_must_be_adopted_and_valid(self) -> None:
        for over in ({"status": "proposed"}, {"status": "declined"}, {"revoked": True}, {"scope": "今回だけ"},
                     {"valid_until": "2027-01-03"}, {"valid_until": "いつか"}, {"revoked": None}):
            p = {"decisions": [decision("zaim-q1"), decision("zaim-q3", **over),
                               decision("c", kind="password_copy", site=SITE, account=ACC)]}
            self.assertEqual(self.basis(p)[::2], (False, "policy_base_missing"), over)
        self.assertEqual(self.basis({"decisions": [decision("zaim-q1")]})[2], "policy_base_missing")
        self.assertTrue(self.basis(good_policy(decision("x", valid_until="2027-01-04")))[0])  # 期限の当日までは有効

    def test_copy_approval_is_per_account(self) -> None:
        none = {"decisions": [decision("zaim-q1"), decision("zaim-q3")]}
        self.assertEqual(self.basis(none), (False, ["zaim-q1", "zaim-q3"], "copy_not_approved"))

        def with_copy(**kw):
            return {"decisions": [*none["decisions"], decision("c", kind="password_copy", **kw)]}

        self.assertEqual(self.basis(with_copy(account=ACC, site=SITE))[2], "ok")
        # site だけの記録は適用しない（どの口座の了承か分からない）
        self.assertEqual(self.basis(with_copy(site=SITE)), (False, ["zaim-q1", "zaim-q3"], "copy_not_approved"))
        self.assertEqual(self.basis(with_copy(site=SITE, account=""))[2], "copy_not_approved")
        self.assertEqual(self.basis(with_copy(site=SITE, account=None))[2], "copy_not_approved")
        # 別の口座・別のサイトの記録は適用しない
        self.assertEqual(self.basis(with_copy(account="other", site=SITE))[2], "copy_not_approved")
        self.assertEqual(self.basis(with_copy(account=ACC, site="another_bank"))[2], "copy_not_approved")
        self.assertEqual(self.basis(with_copy(account=ACC, status="proposed"))[2], "copy_not_approved")
        # 口座 id が分からない時は、どの記録も適用しない
        blank = cr.policy_basis(with_copy(account="", site=SITE), site_id=SITE, account_id="", today=NOON.date())
        self.assertEqual(blank[2], "copy_not_approved")

    def test_same_site_other_account_is_not_covered_by_the_neighbours_approval(self) -> None:
        # 同じサイトに口座 A・B がある。A の了承で B は通らない
        policy_a = good_policy()  # account=ACC（口座 A）だけ了承
        b = cr.policy_basis(policy_a, site_id=SITE, account_id="other", today=NOON.date())
        self.assertEqual(b, (False, ["zaim-q1", "zaim-q3"], "copy_not_approved"))
        both = good_policy(decision("zaim-copy-fakebank-b", kind="password_copy", site=SITE, account="other"))
        self.assertEqual(cr.policy_basis(both, site_id=SITE, account_id="other", today=NOON.date())[1][-1], "zaim-copy-fakebank-b")
        self.assertEqual(self.basis(both)[1][-1], "zaim-copy-fakebank")  # A には A の了承が適用される
        # B の了承を取り消しても、A の了承は残る（口座ごとに新しい記録を見る）
        b_revoked = good_policy(
            decision("zaim-copy-fakebank-b", kind="password_copy", site=SITE, account="other"),
            decision("zaim-copy-fakebank-b2", kind="password_copy", site=SITE, account="other", revoked=True,
                     recorded_at="2027-01-03T10:00:00+0900"))
        self.assertEqual(cr.policy_basis(b_revoked, site_id=SITE, account_id="other", today=NOON.date())[2], "copy_not_approved")
        self.assertEqual(self.basis(b_revoked)[2], "ok")

    def test_latest_record_wins_so_a_revocation_stops(self) -> None:
        revoked = good_policy(decision("zaim-copy-fakebank-r", kind="password_copy", site=SITE, account=ACC, revoked=True,
                                       recorded_at="2027-01-03T10:00:00+0900"))
        self.assertEqual(self.basis(revoked)[2], "copy_not_approved")
        q3 = good_policy(decision("zaim-q3", revoked=True, recorded_at="2027-01-03T10:00:00+0900"))
        self.assertEqual(self.basis(q3)[2], "policy_base_missing")

    def test_unreadable_policy_is_an_error_not_an_empty_policy(self) -> None:
        p = self.tmp / "zaim_auto_policy.private.json"
        with self.assertRaises(cr.PolicyError) as c:
            cr.load_policy()
        self.assertEqual(str(c.exception), "policy_missing")
        p.write_text("{broken", encoding="utf-8")
        with self.assertRaises(cr.PolicyError) as c:
            cr.load_policy()
        self.assertEqual(str(c.exception), "policy_unreadable")
        p.write_text(json.dumps({"decisions": {}}), encoding="utf-8")
        with self.assertRaises(cr.PolicyError) as c:
            cr.load_policy()
        self.assertEqual(str(c.exception), "policy_shape")
        p.write_text(json.dumps(good_policy()), encoding="utf-8")
        self.assertEqual(len(cr.load_policy()["decisions"]), 4)


# ---------------------------------------------------------------- Z09: 対象選び


class SelectTest(_Tmp):
    def reasons(self, **kw):
        return self.target(**kw)["reasons"]

    def test_all_conditions_met(self) -> None:
        t = self.target()
        self.assertTrue(t["eligible"])
        self.assertEqual((t["site"], t["account"], t["mode"], t["reason"]), (SITE, ACC, "armed_once", ""))
        self.assertEqual(t["decision_ids"], ["zaim-q1", "zaim-q3", "zaim-copy-fakebank"])
        self.assertEqual(t["config_hash"], site_run.config_hash(self.site))
        self.assert_no_values(json.dumps(t, ensure_ascii=False))

    def test_sites_without_consent_config_are_not_listed(self) -> None:
        plain = {k: v for k, v in good_site().items() if k != "consent"}
        self.assertEqual(self.select(sites_={"plain": plain}), [])

    def test_kill_switches(self) -> None:
        self.assertEqual(self.reasons(env={"JARVIS_ZAIM_CONSENT_RENEW_DISABLE": "1"}), ["disabled"])
        self.assertEqual(self.reasons(env={"DEBUG": "pw:api"}), ["debug_pw"])
        with mock.patch.dict(os.environ, {"JARVIS_RELOGIN_DISABLE": "1"}):
            self.assertEqual(self.reasons(), ["global_off"])

    def test_roster_and_consent_ledger(self) -> None:
        self.assertEqual(self.reasons(roster={"accounts": []}), ["not_in_roster"])
        self.assertIn("consent_ledger_unreadable", self.reasons(led=None))  # 読めない台帳は「対象なし」ではなく不可
        self.assertIn("not_in_ledger", self.reasons(led=cl.empty_ledger()))

    def test_only_observe_armed_once_auto_and_only_after_a_break(self) -> None:
        for mode in ("human", "stopped"):
            self.led = self.make_ledger(mode)
            self.assertEqual(self.reasons(), [f"mode_{mode}"])
        self.led = self.make_ledger("armed_once", broken_since=None)
        self.assertEqual(self.reasons(), ["not_expired"])  # 期限の前に同意し直すことはしない

    def test_one_press_per_break_and_armed_once_only_once(self) -> None:
        self.led = self.make_ledger("armed_once", armed_used="2027-01-04T09:30:00+0900")
        self.assertEqual(self.reasons(), ["armed_once_used"])
        self.led = self.make_ledger("auto", bot_consent_at="2027-01-04T09:30:00+0900",
                                    confirmed_config=site_run.config_hash(self.site))
        self.assertEqual(self.reasons(), ["already_pressed"])
        # 前の止まりで押した記録は、新しい止まりを妨げない
        self.led = self.make_ledger("auto", bot_consent_at="2026-10-06T09:30:00+0900",
                                    confirmed_config=site_run.config_hash(self.site))
        self.assertEqual(self.reasons(), [])
        self.led = self.make_ledger("observe", observed_for=BROKEN)
        self.assertEqual(self.reasons(), ["already_observed"])

    def test_auto_requires_the_config_that_was_confirmed(self) -> None:
        self.led = self.make_ledger("auto", confirmed_config="0" * 16)
        self.assertEqual(self.reasons(), ["config_changed"])
        self.led = self.make_ledger("auto")  # 確かめた記録が無い auto も動かない
        self.assertEqual(self.reasons(), ["config_changed"])

    def test_policy_must_be_readable_and_approved(self) -> None:
        self.assertEqual(self.reasons(policy=None, policy_error="policy_missing"), ["policy_missing"])
        self.assertEqual(self.reasons(policy=None), ["policy_unreadable"])
        no_copy = {"decisions": [decision("zaim-q1"), decision("zaim-q3")]}
        t = self.target(policy=no_copy)
        self.assertEqual((t["reasons"], t["decision_ids"]), (["copy_not_approved"], []))
        site_only = {"decisions": [*no_copy["decisions"], decision("c", kind="password_copy", site=SITE)]}
        self.assertEqual(self.reasons(policy=site_only), ["copy_not_approved"])

    def test_other_account_on_the_same_site_is_not_selected_by_the_neighbours_approval(self) -> None:
        # サイトの設定が口座 B を指している。方針の記録にあるのは口座 A の了承だけ → B は動かない
        self.site["consent"]["account"] = "other"
        cl.ensure_entry(self.led, ROSTER["accounts"][1]).update({"renew_mode": "armed_once", "broken_since": BROKEN})
        self.mark_dry_run()
        t = self.target()
        self.assertEqual((t["account"], t["eligible"], t["reasons"], t["decision_ids"]), ("other", False, ["copy_not_approved"], []))
        s = FakeSession()
        res = cr.renew_one(t, self.site, s, consent_ledger=self.led, persist=self.persist, now=NOON, backend=self.be)
        self.assertEqual((res["status"], s.calls), ("blocked", []))
        self.policy = good_policy(decision("zaim-copy-fakebank-b", kind="password_copy", site=SITE, account="other"))
        self.assertEqual(self.target()["decision_ids"], ["zaim-q1", "zaim-q3", "zaim-copy-fakebank-b"])

    def test_config_and_dry_run_mark(self) -> None:
        self.site["consent"]["agree_selector"] = ""
        t = self.target()
        self.assertEqual((t["reasons"], t["problems"]), (["config_incomplete"], ["consent.agree_selector"]))
        self.site["consent"]["agree_selector"] = "#agree2"  # 設定を変えたら、dry-run をやり直すまで動かない
        self.assertEqual(self.reasons(), ["dry_run_needed"])
        self.mark_dry_run()
        self.assertEqual(self.reasons(), [])

    def test_store_fields_must_all_exist(self) -> None:
        self.be.delete(SITE, "account_no", "current")
        t = self.target()
        self.assertEqual((t["reasons"], t["fields"]), (["missing_info"], {"store_no": True, "account_no": False, "password": True}))

        class Broken:
            name = "broken"

            def get(self, *a):
                raise store.CredentialStoreError(f"read_failed {PW}")

        self.be = Broken()
        t = self.target()
        self.assertEqual(t["reasons"], ["store_unreadable"])
        self.assertNotIn(PW, json.dumps(t))

    def test_code_route_must_be_automatic_and_ready(self) -> None:
        otp = {"sender_hint": "架空銀行F", "input_selector": "#otp", "submit_text": "認証する"}
        self.site["otp"] = {"channel": "app_onetime_pw", **otp}
        self.mark_dry_run()
        self.assertEqual(self.reasons(), ["otp_app_only"])  # 銀行アプリの中のコードの銀行は対象外
        self.site["otp"] = {"channel": "sms_messages", **otp}
        self.mark_dry_run()
        self.assertEqual(self.reasons(preflight=lambda ch: (False, "no_full_disk_access")), ["otp_route_unready"])
        self.assertEqual(self.reasons(preflight=lambda ch: (True, "ok")), [])

    def test_relogin_ledger_gates(self) -> None:
        self.assertEqual(self.reasons(now=NOON.replace(hour=23)), ["night"])
        self.assertEqual(self.reasons(now=NOON.replace(hour=6)), ["night"])
        ledger.record_attempt(SITE, "consent_renew", now=NOON)
        self.assertEqual(self.reasons(), ["daily_limit"])  # 1 日 1 回まで
        self.assertEqual(self.reasons(now=NOON.replace(day=5)), [])
        ledger.stop(SITE, "password_wrong", now=NOON)
        self.assertEqual(self.reasons(now=NOON.replace(day=5)), ["stopped"])
        (self.tmp / "relogin_ledger.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.reasons(now=NOON.replace(day=5)), ["ledger_unreadable"])


# ---------------------------------------------------------------- Z10: 手順と止まる条件


class RenewTest(_Tmp):
    def test_armed_once_presses_once_and_records_that_the_bot_consented(self) -> None:
        s = FakeSession()
        res = self.renew(s)
        self.assertEqual((res["status"], res["pressed"], res["ledger_saved"]), ("renewed", True, True))
        self.assertEqual(res["decision_ids"], ["zaim-q1", "zaim-q3", "zaim-copy-fakebank"])
        self.assertEqual(s.calls, ["open_relink", "screen", "login", "consent_page", "press_agree", "close"])
        self.assertEqual(s.got, {"values": {"store_no": STORE_NO, "account_no": ACCOUNT_NO}, "password": PW})
        e = self.entry()
        # 「押した」記録は残るが、同意日はまだ動かさない（成功の判定は台帳の --update）
        self.assertEqual((e["bot_consent_at"], e["bot_consent_run"], e["bot_consent_result"]),
                         ("2027-01-04T12:00:00+0900", "consent-test-run", "returned"))
        self.assertEqual(e["bot_consent_config"], site_run.config_hash(self.site))
        self.assertEqual((e["granted_by"], e["granted_at"], e["renew_mode"]), ("owner", "2026-10-06", "armed_once"))
        self.assertEqual(e["armed_used"], "2027-01-04T12:00:00+0900")
        self.assertEqual([h["event"] for h in e["history"]], ["armed_used", "bot_consent_pressed"])
        last = self.links()[-1]
        self.assertEqual((last["key"], last["action"], last["trigger"], last["result"]), (ACC, "consent_renew", "expiry", "renewed"))
        self.assertEqual(ledger.attempts_today(SITE, now=NOON), 1)
        self.assertEqual(self.reqs.rows, {})
        self.assertEqual(ledger.check(SITE, now=NOON.replace(day=5)).ok, True)  # 止めていない
        self.assertEqual(len(self.saved), 2)  # 「1回だけ」の印を先に保存 → 押した後に保存
        self.assert_no_values(json.dumps(res, ensure_ascii=False))

        # 2 度目は動かない（同じ日・次の日とも）
        for now in (NOON, NOON.replace(day=5)):
            t = self.target(now=now)
            self.assertFalse(t["eligible"])
            self.assertIn("armed_once_used", t["reasons"])
            s2 = FakeSession()
            self.assertEqual(self.renew(s2, target=t, now=now)["status"], "blocked")
            self.assertEqual(s2.calls, [])

    def test_ledger_update_confirms_the_bot_consent_and_moves_to_auto(self) -> None:
        self.renew(FakeSession())
        snap = {"status": "ok", "fetched_at": "2027-01-05T09:00:00+0900", "accounts": [
            {"website": "架空銀行F", "account": "架空銀行F", "last_updated": "2027-01-04T12:03:00+0900", "notice": None,
             "group": "3日以内に更新予定", "auto_unsupported": False, "periodic_only": False, "link_broken": False}]}
        later = NOON.replace(day=5)
        ev = cl.observe(self.led, snap, ROSTER, linklog.load(days=120, now=later), later)
        e = self.entry()
        self.assertEqual(ev, [{"id": ACC, "event": "recovered", "by": "bot"}])
        self.assertEqual((e["granted_by"], e["granted_basis"], e["granted_at"]), ("bot", "bot", "2027-01-04"))
        self.assertEqual((e["renew_mode"], e["armed_used"]), ("auto", None))
        self.assertEqual(e["confirmed_config"], site_run.config_hash(self.site))
        self.assertTrue(e["bot_confirmed_at"])
        lines = [t for _a, _k, t in cl.morning_lines(self.led, ROSTER, later)]
        self.assertEqual(len(lines), 1)
        self.assertIn("同意を更新しました", lines[0])  # 朝のまとめに「ボットが同意を更新した」が 1 行出る
        row = next(r for r in cl.status_rows(self.led, ROSTER, later) if r["id"] == ACC)
        self.assertEqual((row["granted_by"], row["bot_confirmed"], row["renew_mode"]), ("bot", True, "auto"))
        # 次に切れた時は auto で動ける（設定が確かめた時のまま）
        e["broken_since"] = "2027-04-05T09:00:00+0900"
        self.assertTrue(self.target(now=datetime(2027, 4, 5, 12, 0, tzinfo=JST))["eligible"])

    def test_consent_recorded_in_the_ledger_counts_even_if_the_action_log_was_lost(self) -> None:
        self.renew(FakeSession())
        snap = {"status": "ok", "fetched_at": "2027-01-05T09:00:00+0900", "accounts": [
            {"website": "架空銀行F", "account": "架空銀行F", "last_updated": "2027-01-04T12:00:00+0900", "notice": None,
             "group": "3日以内に更新予定", "auto_unsupported": False, "periodic_only": False, "link_broken": False}]}
        self.assertEqual(cl.observe(self.led, snap, ROSTER, [], NOON.replace(day=5))[0]["by"], "bot")

    def test_late_recovery_is_not_credited_to_the_bot(self) -> None:
        self.renew(FakeSession())
        snap = {"status": "ok", "fetched_at": "2027-01-08T09:00:00+0900", "accounts": [
            {"website": "架空銀行F", "account": "架空銀行F", "last_updated": "2027-01-07T15:00:00+0900", "notice": None,
             "group": "3日以内に更新予定", "auto_unsupported": False, "periodic_only": False, "link_broken": False}]}
        later = NOON.replace(day=8)
        ev = cl.observe(self.led, snap, ROSTER, linklog.load(days=120, now=later), later)
        e = self.entry()
        self.assertEqual(ev[0]["by"], "unknown")  # 押してから 3 日後に通った更新は、ボットの成果と数えない
        self.assertEqual((e["granted_by"], e["renew_mode"]), ("unknown", "armed_once"))
        self.assertTrue(e["armed_used"])  # 自動には上がらず、「1回だけ」も使ったまま

    def test_already_on_the_consent_page_skips_login(self) -> None:
        s = FakeSession(screen="consent")
        self.assertEqual(self.renew(s)["status"], "renewed")
        self.assertEqual(s.calls, ["open_relink", "screen", "consent_page", "press_agree", "close"])

    def test_wrong_password_stops_without_retyping(self) -> None:
        s = FakeSession(after_login="wrong_password")
        res = self.renew(s)
        self.assert_stopped(res, "password_wrong", kind="password_wrong")
        self.assertEqual(s.calls.count("login"), 1)  # 打ち直し 0 回
        self.assertNotIn("press_agree", s.calls)
        self.assertNotIn("consent_page", s.calls)
        self.assertFalse(res["pressed"])
        self.assertIsNone(self.entry().get("bot_consent_at"))
        self.assertEqual(s.calls[-1], "close")
        self.assert_no_values(json.dumps(res, ensure_ascii=False))

    def test_lock_warning_stops(self) -> None:
        for screen_at in ("screen", "after_login"):
            self.fresh()
            s = FakeSession(**{screen_at: "locked"})
            res = self.renew(s)
            self.assert_stopped(res, "locked", kind="locked")
            self.assertNotIn("press_agree", s.calls)

    def test_scope_not_readonly_does_not_press(self) -> None:
        for page in (good_page(scope_items=[*SCOPE, "振込"]), good_page(scope_items=[*SCOPE, "住所の照会"]),
                     good_page(scope_text="残高の照会 入出金明細の照会 送金の受付"), good_page(scope_items=[])):
            self.fresh()
            s = FakeSession(page=page)
            res = self.renew(s)
            self.assert_stopped(res, "scope_not_readonly")
            self.assertNotIn("press_agree", s.calls)
            self.assertFalse(res["pressed"])
            row = next(r for r in self.audit_rows() if r["event"] == "consent_page")
            self.assertEqual((row["scope_ok"], row["result"]), (False, "scope_not_readonly"))

    def test_terms_changed_does_not_press(self) -> None:
        s = FakeSession(page=good_page(terms_text=TERMS + "なお、振込の指図にも用います。"))
        res = self.renew(s)
        self.assert_stopped(res, "terms_changed")
        self.assertNotIn("press_agree", s.calls)
        row = next(r for r in self.audit_rows() if r["event"] == "consent_page")
        self.assertEqual((row["scope_ok"], row["terms_match"], row["scope_items"]), (True, False, 2))

    def test_other_stops_before_pressing(self) -> None:
        cases = [
            (dict(opened="menu_ambiguous"), "relink_menu_ambiguous", "decision"),
            (dict(opened="destructive_only"), "relink_menu_ambiguous", "decision"),  # 「解除」「リセット」しか無い
            (dict(opened="blocked"), "url_blocked", "decision"),
            (dict(screen="notice"), "unknown_screen", "unknown_screen"),
            (dict(after_login="maintenance"), "unknown_screen", "unknown_screen"),
            (dict(after_login="form_ambiguous"), "form_ambiguous", "decision"),
            (dict(after_login="blocked"), "url_blocked", "decision"),
            (dict(page=good_page(agree_count=0)), "agree_ambiguous", "decision"),
            (dict(page=good_page(agree_count=2)), "agree_ambiguous", "decision"),
            (dict(raise_at="login"), "session_error", "decision"),
            (dict(raise_at="consent_page"), "session_error", "decision"),
        ]
        for kw, reason, kind in cases:
            self.fresh()
            s = FakeSession(**kw)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                res = self.renew(s)
            self.assert_stopped(res, reason, kind=kind)
            self.assertNotIn("press_agree", s.calls, kw)
            self.assertEqual(s.calls[-1], "close", kw)
            self.assert_no_values(json.dumps(res, ensure_ascii=False), err.getvalue())

    def test_code_is_used_once_and_a_second_request_stops(self) -> None:
        otp = {"channel": "sms_messages", "sender_hint": "架空銀行F", "input_selector": "#otp", "submit_text": "認証する"}
        self.site["otp"] = otp
        self.mark_dry_run()
        asked: list[dict] = []

        def fetch(**kw):
            asked.append(kw)
            return CODE

        s = FakeSession(after_login="otp_required")
        self.assertEqual(self.renew(s, otp_fetcher=fetch)["status"], "renewed")
        self.assertEqual((s.got["code"], len(asked), s.calls.count("submit_otp")), (CODE, 1, 1))
        self.assertEqual(asked[0]["otp_channel"], "sms_messages")
        self.assert_no_values()

        self.fresh()
        self.site["otp"] = otp
        self.mark_dry_run()
        s = FakeSession(after_login="otp_required", after_otp="otp_required")
        self.assert_stopped(self.renew(s, otp_fetcher=lambda **kw: CODE), "otp_again")
        self.assertEqual(s.calls.count("submit_otp"), 1)
        self.assert_no_values()

        self.fresh()
        self.site["otp"] = otp
        self.mark_dry_run()
        s = FakeSession(after_login="otp_required")

        def boom(**kw):
            raise RuntimeError(f"fetch failed {CODE}")

        self.assert_stopped(self.renew(s, otp_fetcher=boom), "otp_unavailable")
        self.assertNotIn("submit_otp", s.calls)

    def test_unknown_result_after_pressing_stops_and_never_presses_again(self) -> None:
        for kw in (dict(after_agree="unknown"), dict(raise_at="press_agree")):
            self.fresh()
            s = FakeSession(**kw)
            res = self.renew(s)
            self.assert_stopped(res, "unknown_result", status="unknown", kind="unknown_screen")
            self.assertEqual(s.calls.count("press_agree"), 1)
            self.assertTrue(res["pressed"])
            e = self.entry()
            self.assertEqual((e["bot_consent_result"], e["renew_mode"]), ("unknown", "stopped"))  # 押した事実は残す
            self.assertTrue(e["bot_consent_at"])
            self.assert_no_values(json.dumps(res, ensure_ascii=False))

    def test_observe_records_the_page_shape_and_does_not_press(self) -> None:
        self.site["consent"].update({"scope_allowlist": [], "terms_fingerprint": "", "agree_selector": ""})  # 見るだけの前は未設定
        self.led = self.make_ledger("observe")
        self.mark_dry_run()
        page = good_page(scope_text=f"許可する内容: 残高の照会（口座 {ACCOUNT_NO} 12345678）", field_names=["店番号", PW])
        s = FakeSession(page=page)
        res = self.renew(s)
        self.assertEqual((res["status"], res["pressed"], res["observation_saved"], res["ledger_saved"]), ("observed", False, True, True))
        self.assertEqual(res["check"], "scope_not_readonly")  # 許可リストがまだ無いので「読み取りだけ」とは言わない
        self.assertNotIn("press_agree", s.calls)
        self.assertEqual(s.calls[-1], "close")
        obs = [json.loads(x) for x in (self.tmp / "zaim_consent_observe.private.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(obs), 1)
        o = obs[0]
        self.assertEqual((o["site"], o["account"], o["scope_items"], o["agree_labels"], o["agree_count"]),
                         (SITE, ACC, SCOPE, ["同意する"], 1))
        self.assertEqual(o["terms_fingerprint"], cr.terms_fingerprint(TERMS))  # 文そのものでなく指紋だけ
        self.assertNotIn("terms_text", o)
        self.assertNotIn("12345678", json.dumps(o, ensure_ascii=False))  # 番号に見える数字の並びは伏せる
        self.assertEqual(oct((self.tmp / "zaim_consent_observe.private.jsonl").stat().st_mode & 0o777), "0o600")
        e = self.entry()
        self.assertEqual((e["renew_mode"], e["observed_for"]), ("observe", BROKEN))
        self.assertIsNone(e.get("bot_consent_at"))
        self.assertEqual(self.links()[-1]["result"], "observed")
        self.assertTrue(ledger.check(SITE, now=NOON.replace(day=5)).ok)  # 見るだけは止めない
        self.assertEqual(self.reqs.rows, {})
        self.assertEqual(self.target(now=NOON.replace(day=5))["reasons"], ["already_observed"])  # 同じ止まりで 2 度見ない
        self.assert_no_values(json.dumps(res, ensure_ascii=False))

    def test_observe_still_stops_on_a_wrong_password(self) -> None:
        self.led = self.make_ledger("observe")
        self.assert_stopped(self.renew(FakeSession(after_login="wrong_password")), "password_wrong", kind="password_wrong")

    def test_nothing_is_opened_when_the_gate_fails(self) -> None:
        good = self.target()
        cases = [
            ({**good, "eligible": False}, {}, "not_eligible"),
            ({**good, "decision_ids": []}, {}, "not_eligible"),
            ({**good, "config_hash": "0" * 16}, {}, "config_changed"),
            ({**good, "mode": "auto"}, {}, "mode_changed"),
            (good, {"env": {"JARVIS_ZAIM_CONSENT_RENEW_DISABLE": "1"}}, "disabled"),
            (good, {"env": {"DEBUG": "pw:*"}}, "debug_pw"),
            (good, {"now": NOON.replace(hour=22)}, "night"),
            (good, {"persist": None}, "ledger_unwritable"),
        ]
        for target, kw, reason in cases:
            s = FakeSession()
            res = self.renew(s, target=target, **kw)
            self.assertEqual((res["status"], res["reason"]), ("blocked", reason))
            self.assertEqual(s.calls, [])
        self.assertEqual(ledger.attempts_today(SITE, now=NOON), 0)  # 見送りは試行に数えない

        def fail(_data):
            raise cl.LedgerError("ledger_unwritable")

        self.led = self.make_ledger("armed_once")
        s = FakeSession()
        self.assertEqual(self.renew(s, target=self.target(), persist=fail)["reason"], "ledger_unwritable")
        self.assertEqual(s.calls, [])  # 「1回だけ」の印を保存できなければ始めない

    def test_missing_credentials_ask_a_human_and_open_nothing(self) -> None:
        t = self.target()
        self.be.delete(SITE, "password", "current")
        s = FakeSession()
        res = self.renew(s, target=t)
        self.assertEqual((res["status"], res["reason"]), ("no_credentials", "missing_info"))
        self.assertEqual(s.calls, [])
        self.assertEqual([r["kind"] for r in self.reqs.rows.values()], ["missing_info"])

    def test_values_never_reach_audit_ledger_log_or_output(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            res = self.renew(FakeSession())
        self.assert_no_values(json.dumps(res, ensure_ascii=False), out.getvalue())
        events = [r["event"] for r in self.audit_rows()]
        self.assertEqual(events, ["consent_start", "consent_login", "consent_page", "consent_agreed"])
        self.assertEqual(self.audit_rows()[0]["criteria_id"], "zaim-q1,zaim-q3,zaim-copy-fakebank")  # 適用した基準を追える
        for r in self.audit_rows():
            self.assertLessEqual(set(r) - {"at", "run_id", "event"}, audit.ALLOWED_FIELDS)

    def test_audit_keeps_counts_and_booleans_only(self) -> None:
        row = audit.record("consent_page", site=SITE, scope_items=3, scope_ok=1, terms_match="yes", mode="auto",
                           scope_text="残高の照会")
        self.assertEqual((row["scope_items"], row["scope_ok"], row["terms_match"], row["mode"]), (3, True, True, "auto"))
        self.assertNotIn("scope_text", row)
        self.assertIsNone(audit.record("consent_page", scope_items="1234567")["scope_items"])
        self.assertIsNone(audit.record("consent_page", scope_items=1234567)["scope_items"])


# ---------------------------------------------------------------- 台帳の記録


class LedgerRecordTest(unittest.TestCase):
    def led(self, mode="armed_once"):
        led = cl.empty_ledger()
        cl.ensure_entry(led, ROSTER["accounts"][0]).update({"renew_mode": mode, "granted_at": "2026-10-06", "granted_by": "owner"})
        return led

    def test_pressing_is_recorded_without_moving_the_grant_date(self) -> None:
        led = self.led()
        self.assertTrue(cl.record_bot_consent(led, ACC, NOON, run_id="r1", config_hash="abc"))
        e = led["accounts"][ACC]
        self.assertEqual((e["granted_at"], e["granted_by"]), ("2026-10-06", "owner"))
        self.assertEqual((e["bot_consent_at"], e["bot_consent_result"], e["bot_confirmed_at"]), ("2027-01-04T12:00:00+0900", "returned", None))
        self.assertEqual(e["history"][-1]["event"], "bot_consent_pressed")
        self.assertFalse(cl.record_bot_consent(led, "nobody", NOON))
        cl.record_bot_consent(led, ACC, NOON, result="なにか")
        self.assertEqual(e["bot_consent_result"], "unknown")

    def test_stop_keeps_a_short_reason_word_only(self) -> None:
        led = self.led("auto")
        self.assertTrue(cl.record_bot_stop(led, ACC, "terms_changed", NOON, run_id="r1"))
        e = led["accounts"][ACC]
        self.assertEqual((e["renew_mode"], e["stopped_reason"]), ("stopped", "terms_changed"))
        self.assertEqual(e["history"][-1], {"at": "2027-01-04T12:00:00+0900", "event": "bot_stopped", "reason": "terms_changed",
                                            "frm": "auto", "run_id": "r1"})
        cl.record_bot_stop(led, ACC, f"自由な文 {PW}", NOON)
        self.assertEqual(e["stopped_reason"], "other")
        # 止まった後は、人が human に戻す所からしか進めない
        self.assertEqual(cl.set_mode(led, ACC, "auto", NOON)[0], False)
        self.assertEqual(cl.set_mode(led, ACC, "human", NOON), (True, "ok"))

    def test_armed_once_mark_is_single_use_until_a_human_rearms(self) -> None:
        led = self.led()
        self.assertTrue(cl.mark_armed_used(led, ACC, NOON))
        self.assertFalse(cl.mark_armed_used(led, ACC, NOON))
        self.assertFalse(cl.mark_armed_used(self.led("auto"), ACC, NOON))
        cl.set_mode(led, ACC, "observe", NOON)
        cl.set_mode(led, ACC, "armed_once", NOON)
        self.assertIsNone(led["accounts"][ACC]["armed_used"])


# ---------------------------------------------------------------- dry-run


class DryRunTest(_Tmp):
    def run_dry(self, **kw):
        kw.setdefault("consent_ledger", self.led)
        kw.setdefault("policy", self.policy)
        return cr.dry_run(self.sites, roster_cfg=ROSTER, now=NOON, backend=self.be, preflight=lambda ch: (True, "ok"), **kw)

    def test_dry_run_reports_without_opening_anything(self) -> None:
        (self.tmp / "relogin_site_marks.json").unlink()
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):  # ブラウザを import したら落ちる
            res = self.run_dry()
        self.assertEqual((res["dry_run"], res["opened_browser"]), (True, False))
        row = res["sites"][0]
        self.assertEqual((row["site"], row["account"], row["mode"], row["site_ready"], row["would_run"]),
                         (SITE, ACC, "armed_once", True, True))
        self.assertEqual(row["decision_ids"], ["zaim-q1", "zaim-q3", "zaim-copy-fakebank"])
        self.assertEqual(row["fields"], {"store_no": True, "account_no": True, "password": True})  # 有無だけ
        self.assertEqual(site_run._load_marks()[SITE]["consent_dryrun_ok"], row["config_hash"])  # 通った印
        # 何も試していない・何も止めていない・台帳も行動の記録も動かしていない
        self.assertEqual(ledger.attempts_today(SITE, now=NOON), 0)
        self.assertEqual(self.links(), [])
        self.assertEqual(self.saved, [])
        self.assertEqual(self.reqs.rows, {})
        self.assertIsNone(self.entry().get("bot_consent_at"))
        self.assertEqual([r["event"] for r in self.audit_rows()], ["consent_dry_run"])
        self.assert_no_values(json.dumps(res, ensure_ascii=False))

    def test_incomplete_config_leaves_no_mark(self) -> None:
        (self.tmp / "relogin_site_marks.json").unlink()
        self.site["consent"]["terms_fingerprint"] = ""
        row = self.run_dry()["sites"][0]
        self.assertEqual((row["site_ready"], row["would_run"], row["problems"]), (False, False, ["consent.terms_fingerprint"]))
        self.assertEqual(row["reasons"], ["config_incomplete"])
        self.assertEqual(site_run._load_marks(), {})

    def test_human_mode_is_checked_as_the_requested_mode_but_would_not_run(self) -> None:
        self.led = self.make_ledger("human")
        early = good_site(scope_allowlist=[], terms_fingerprint="", agree_selector="")
        self.sites = {SITE: early}
        row = self.run_dry()["sites"][0]
        self.assertEqual((row["checked_as"], row["site_ready"], row["would_run"]), ("observe", True, False))
        self.assertIn("mode_human", row["reasons"])
        row = self.run_dry(as_mode="armed_once")["sites"][0]
        self.assertEqual((row["checked_as"], row["site_ready"]), ("armed_once", False))

    def test_unreadable_policy_or_ledger_is_reported_not_ignored(self) -> None:
        row = self.run_dry(policy=None, policy_error="policy_unreadable")["sites"][0]
        self.assertEqual((row["would_run"], row["reasons"]), (False, ["policy_unreadable"]))
        row = self.run_dry(consent_ledger=None)["sites"][0]
        self.assertIn("consent_ledger_unreadable", row["reasons"])

    def test_only_site_filter(self) -> None:
        self.assertEqual(self.run_dry(only_site="another")["sites"], [])
        self.assertEqual(len(self.run_dry(only_site=SITE)["sites"]), 1)

    def test_cli_has_no_live_entry(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cr.main([])
        self.assertEqual((rc, json.loads(out.getvalue())), (2, {"ok": False, "reason": "dry_run_only"}))
        for flag in ("--live", "--live-once", "--yes", "--run"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cr.main([flag])

    def test_cli_dry_run_reads_local_files_only(self) -> None:
        (self.tmp / "zaim_auto_policy.private.json").write_text(json.dumps(self.policy), encoding="utf-8")
        cl.save_ledger(self.led, now=NOON)
        out = io.StringIO()
        with mock.patch.object(sites, "load_sites", return_value=self.sites), \
                mock.patch.object(cl, "_load_cfg", return_value=ROSTER), \
                mock.patch.object(store, "default_backend", return_value=self.be), \
                contextlib.redirect_stdout(out):
            rc = cr.main(["--dry-run", "--site", SITE])
        data = json.loads(out.getvalue())
        self.assertEqual((rc, data["ok"], data["opened_browser"], data["notes"]), (0, True, False, {}))
        self.assertEqual(data["sites"][0]["site"], SITE)
        self.assert_no_values(out.getvalue())
        # 設定に無いサイト・方針の記録が無い時
        with mock.patch.object(sites, "load_sites", return_value=self.sites), contextlib.redirect_stdout(io.StringIO()) as o2:
            self.assertEqual(cr.main(["--dry-run", "--site", "nope"]), 1)
        self.assertEqual(json.loads(o2.getvalue())["reason"], "unknown_site_or_no_consent")
        (self.tmp / "zaim_auto_policy.private.json").unlink()
        out3 = io.StringIO()
        with mock.patch.object(sites, "load_sites", return_value=self.sites), \
                mock.patch.object(cl, "_load_cfg", return_value=ROSTER), \
                mock.patch.object(store, "default_backend", return_value=self.be), \
                contextlib.redirect_stdout(out3):
            cr.main(["--dry-run"])
        d3 = json.loads(out3.getvalue())
        self.assertEqual(d3["notes"], {"policy": "policy_missing"})
        self.assertIn("policy_missing", d3["sites"][0]["reasons"])


if __name__ == "__main__":
    unittest.main()
