#!/usr/bin/env python3
"""金融機関の公式サイト（L3）の再ログイン実行（アイテム321 P4）。

  python scripts/jarvis_relogin_site_run.py --site nomura_mochikabu --dry-run            # 設定と事前点検だけ（ブラウザを開かない）
  python scripts/jarvis_relogin_site_run.py --site nomura_mochikabu --live-once --yes   # dry-run が通った設定で 1 回だけ本番

このスクリプトがするのは login_check（ログインの確認）／password_change（サイトが強制した時だけ）／logout の 3 つ。
4 つ目の consent_renew（Zaim 連携の同意の更新・読み取りだけ）は jarvis_zaim_consent_renew.py にあり、ここからは動かない。
守り（設計案 5 章）:
  - 設定が足りないサイトは動かさない（推測で補わない）。開いてよいホスト以外・振込/送金などのパスは遮断
  - パスワードが違うと言われたら即停止（打ち直さない）。ロック警告・見たことのない画面は押さずに停止（そのサイトの自動を止める）
  - 試行は台帳（1 日 2 回）に数える。コードの入力は 1 回・取れなければ人へ。画像文字は jarvis_captcha（AI 1 回→人）
  - パスワード変更は「次を保存→読み戻し→変更→新しい方でログイン確認→昇格」。結果が不明なら今と次を両方残して止める
  - 値（パスワード・コード）は監査・ログ・標準出力に出さない
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_credential_store as store  # noqa: E402
import jarvis_login_otp as login_otp  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_relogin_sites as sites_mod  # noqa: E402
from jarvis_relogin_gate import _single_visible, resolve_form  # noqa: E402

OUTCOMES = ("success", "wrong_password", "locked", "maintenance", "change_required", "otp_required", "unknown")


class Session(Protocol):
    def login(self, username: str, password: str) -> str: ...
    def submit_otp(self, code: str) -> str: ...
    def change_password(self, current: str, new: str) -> str: ...  # changed / rejected / unknown
    def logout(self) -> bool: ...


# ---------------------------------------------------------------- Playwright 実装（設定にある欄だけ）


class PlaywrightSession:
    """設定のセレクタだけで動く。見えている要素が 1 つでない時は押さずに unknown。"""

    def __init__(self, page, site: dict[str, Any]) -> None:
        self.page, self.site = page, site

    def _body(self) -> str:
        try:
            return self.page.locator("body").inner_text(timeout=3000)
        except Exception:
            return ""

    def _classify(self) -> str:
        markers = self.site.get("markers") or {}
        sel = str(markers.get("success_selector") or "").strip()
        visible = bool(sel) and _single_visible(self.page.locator(sel)) is not None
        return sites_mod.classify_screen(self._body(), markers=markers, success_visible=visible)

    def login(self, username: str, password: str) -> str:
        login = self.site.get("login") or {}
        ok, _ = sites_mod.url_allowed(self.site, str(self.site.get("login_url")))
        if not ok:
            return "unknown"
        self.page.goto(str(self.site["login_url"]), wait_until="domcontentloaded", timeout=60000)
        u = _single_visible(self.page.locator(str(login.get("username_selector") or "")))
        p = _single_visible(self.page.locator(str(login.get("password_selector") or "")))
        b = _single_visible(self.page.locator(str(login.get("submit_selector") or "")))
        if u is None or p is None or b is None:
            return "unknown"
        u.fill(username)
        p.fill(password)
        b.click()
        self.page.wait_for_timeout(3000)
        return self._classify()

    def submit_otp(self, code: str) -> str:
        otp = self.site.get("otp") or {}
        inp, btn, why = resolve_form(
            self.page, input_selector=str(otp.get("input_selector") or ""),
            submit_selector=str(otp.get("submit_selector") or ""), submit_text=str(otp.get("submit_text") or ""),
        )
        if why != "ok":
            return "unknown"
        inp.fill(code)
        btn.click()
        self.page.wait_for_timeout(3000)
        return self._classify()

    def change_password(self, current: str, new: str) -> str:
        pc = self.site.get("password_change") or {}
        cur = _single_visible(self.page.locator(str(pc.get("current_selector") or "")))
        nw = _single_visible(self.page.locator(str(pc.get("new_selector") or "")))
        cf = _single_visible(self.page.locator(str(pc.get("confirm_selector") or "")))
        sb = _single_visible(self.page.locator(str(pc.get("submit_selector") or "")))
        if None in (cur, nw, cf, sb):
            return "unknown"
        cur.fill(current)
        nw.fill(new)
        cf.fill(new)
        sb.click()
        self.page.wait_for_timeout(3000)
        body = self._body()
        if sites_mod.text_has(body, pc.get("success_text")):
            return "changed"
        if sites_mod.text_has(body, (self.site.get("markers") or {}).get("change_required")):
            return "rejected"  # まだ変更を求められている＝変わっていない
        return "unknown"

    def logout(self) -> bool:
        login = self.site.get("login") or {}
        el = None
        if str(login.get("logout_selector") or "").strip():
            el = _single_visible(self.page.locator(str(login["logout_selector"])))
        elif str(login.get("logout_text") or "").strip():
            t = str(login["logout_text"])
            el = _single_visible(self.page.get_by_role("button", name=t, exact=True)) or _single_visible(
                self.page.get_by_role("link", name=t, exact=True)
            )
        if el is None:
            return False
        el.click()
        self.page.wait_for_timeout(1500)
        return True


# ---------------------------------------------------------------- 設定の確認（dry-run）


def config_hash(site: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(site, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _marks_path() -> Path:
    return audit.state_dir() / "relogin_site_marks.json"


def _load_marks() -> dict[str, Any]:
    try:
        return json.loads(_marks_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_marks(m: dict[str, Any]) -> None:
    p = _marks_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def dry_run(site_id: str, site: dict[str, Any], *, backend: store.Backend | None = None, now=None) -> dict[str, Any]:
    """設定・保存先・事前点検・台帳を確かめるだけ。ブラウザは開かない・何も送らない・値は読まない（有無だけ）。"""
    problems = sites_mod.validate_site(site, op="login_check")
    res: dict[str, Any] = {"site": site_id, "ops_allowed": list(sites_mod.ALLOWED_OPS), "problems": problems}
    try:
        res["has_username"] = store.exists(site_id, "username", backend=backend)
        res["has_password"] = store.exists(site_id, "password", backend=backend)
    except store.CredentialStoreError as e:
        res["store_error"] = str(e)
        res["has_username"] = res["has_password"] = False
    ch = str((site.get("otp") or {}).get("channel") or "none")
    pre_ok, pre_why = login_otp.preflight(ch) if ch != "none" else (True, "ok")
    res["preflight"] = {"channel": ch, "ok": pre_ok, "reason": pre_why}
    dec = ledger.check(site_id, now=now, daily_limit=sites_mod.daily_limit(site), enforce_night=False)
    res["ledger"] = {"ok": dec.ok, "reason": dec.reason, "night_now": ledger.is_night(now or ledger.datetime.now(ledger.JST))}
    res["password_change_possible"] = not sites_mod.validate_site(site, op="password_change") and res["has_password"]
    res["ready"] = not problems and res["has_username"] and res["has_password"] and pre_ok and dec.ok
    res["config_hash"] = config_hash(site)
    if res["ready"]:
        marks = _load_marks()
        marks.setdefault(site_id, {})["dryrun_ok"] = res["config_hash"]
        _save_marks(marks)
    audit.record("dry_run", site=site_id, step="N02", actor="program", result="ok" if res["ready"] else "stopped",
                 reason=",".join(problems)[:60] if problems else "")
    return res


# ---------------------------------------------------------------- 本番（1 サイト）


def _request(request_store, site_id: str, kind: str, label: str, run_id: str) -> None:
    if request_store is None:
        return
    try:
        from jarvis_relogin_requests import create_request

        create_request(request_store, site=site_id, kind=kind, label=label, run_id=run_id)
    except Exception:
        pass


def _stop(site_id: str, reason: str, run_id: str) -> None:
    ledger.stop(site_id, reason, run_id=run_id)
    audit.record("site_stopped", run_id=run_id, site=site_id, step="N14", actor="program", result="stopped", reason=reason)


def login_check(
    site_id: str,
    site: dict[str, Any],
    session: Session,
    *,
    run_id: str = "",
    backend: store.Backend | None = None,
    request_store=None,
    now_fn: Callable[[], float] = time.time,
    enforce_night: bool = True,
    otp_fetcher: Callable[..., str | None] = login_otp.fetch_login_otp,
    try_change: bool = True,
) -> dict[str, Any]:
    """ログインの確認 1 回。結果は値を含まない dict。status: ok / blocked / no_credentials / stopped / maintenance / human_needed / error"""
    run_id = run_id or audit.new_run_id("site")
    label = str(site.get("label") or site_id)
    problems = sites_mod.validate_site(site, op="login_check")
    if problems:
        return {"status": "blocked", "problems": problems}
    dec = ledger.check(site_id, daily_limit=sites_mod.daily_limit(site), enforce_night=enforce_night)
    if not dec.ok:
        audit.record("ledger_gate", run_id=run_id, site=site_id, step="N02", actor="program", result="skipped", reason=dec.reason)
        return {"status": "blocked", "problems": [f"ledger:{dec.reason}"]}
    try:
        username = store.read(site_id, "username", backend=backend)
        password = store.read(site_id, "password", backend=backend)
    except store.CredentialStoreError as e:
        audit.record("credentials", run_id=run_id, site=site_id, step="N04", actor="program", result="stopped", reason=str(e))
        _request(request_store, site_id, "missing_info", label, run_id)
        return {"status": "no_credentials", "reason": str(e)}
    n = ledger.record_attempt(site_id, "login_check", run_id=run_id)
    since = now_fn()
    outcome = session.login(username, password)  # 打ち直さない（1 回だけ）
    del password
    audit.record("login", run_id=run_id, site=site_id, step="N05", actor="program", result=outcome, attempt_no=n)

    if outcome == "otp_required":
        otp = site.get("otp") or {}
        code = None
        try:
            if str(otp.get("channel") or "none") in ("sms_messages", "gmail_api"):
                code = otp_fetcher(
                    otp_channel=str(otp["channel"]), sender_hint=str(otp.get("sender_hint") or ""),
                    since_epoch=since, digits=otp.get("digits") or 6, timeout_sec=60,
                )
        except Exception:
            code = None
        audit.record("otp_fetch", run_id=run_id, site=site_id, step="N06", actor="program", otp_obtained=bool(code),
                     otp_channel=str(otp.get("channel") or "none"))
        if not code:
            _request(request_store, site_id, "otp", label, run_id)
            return {"status": "human_needed", "need": "otp"}
        audit.register_secret(code)
        outcome = session.submit_otp(code)  # コードの入力は 1 回
        del code
        audit.record("otp_submit", run_id=run_id, site=site_id, step="N06", actor="program", result=outcome)

    if outcome == "success":
        out = session.logout()
        audit.record("logout", run_id=run_id, site=site_id, step="N09", actor="program", result="ok" if out else "failed")
        return {"status": "ok", "logout": bool(out)}
    if outcome == "wrong_password":
        _stop(site_id, "password_wrong", run_id)
        _request(request_store, site_id, "password_wrong", label, run_id)
        return {"status": "stopped", "reason": "password_wrong"}
    if outcome == "locked":
        _stop(site_id, "locked", run_id)
        _request(request_store, site_id, "locked", label, run_id)
        return {"status": "stopped", "reason": "locked"}
    if outcome == "maintenance":
        return {"status": "maintenance"}  # 失敗に数えない（次の定時へ）
    if outcome == "change_required":
        if try_change and not sites_mod.validate_site(site, op="password_change") and store.exists(site_id, "password", backend=backend):
            return change_password_flow(site_id, site, session, run_id=run_id, backend=backend, request_store=request_store)
        _request(request_store, site_id, "decision", label, run_id)
        return {"status": "human_needed", "need": "password_change_required"}
    _stop(site_id, "unknown_screen", run_id)  # 見たことのない画面（otp の失敗も含む）は押さずに止める
    _request(request_store, site_id, "unknown_screen", label, run_id)
    return {"status": "stopped", "reason": "unknown_screen"}


def change_password_flow(
    site_id: str,
    site: dict[str, Any],
    session: Session,
    *,
    run_id: str,
    backend: store.Backend | None = None,
    request_store=None,
) -> dict[str, Any]:
    """強制された時だけ。先に保存→読み戻し→変更→新しい方で確認→昇格。不明なら今と次を両方残して止める。"""
    label = str(site.get("label") or site_id)
    be = backend
    current = store.read(site_id, "password", backend=be)
    new = sites_mod.generate_password((site.get("password_change") or {}).get("policy"))
    store.save_next(site_id, "password", new, run_id=run_id, backend=be)  # 読み戻して一致を確かめる（失敗は例外）
    res = session.change_password(current, new)
    audit.record("password_change", run_id=run_id, site=site_id, step="N08", actor="program", result=res, changed_field="password")
    if res == "rejected":  # 変わっていない＝今のまま。次は残さず…消さずに残す（消さない決まり）
        _request(request_store, site_id, "decision", label, run_id)
        return {"status": "human_needed", "need": "password_rejected", "kept": ["current", "next"]}
    if res != "changed":  # 結果が不明: 両方残して止める
        _stop(site_id, "change_unknown", run_id)
        _request(request_store, site_id, "unknown_screen", label, run_id)
        return {"status": "stopped", "reason": "change_unknown", "kept": ["current", "next"]}
    session.logout()
    # 確かめるログイン: 新しい方で 1 回、だめなら今で 1 回まで
    username = store.read(site_id, "username", backend=be)
    if session.login(username, new) == "success":
        store.promote(site_id, "password", run_id=run_id, backend=be)
        session.logout()
        del new, current
        return {"status": "ok", "changed": True, "promoted": True}
    if session.login(username, current) == "success":
        session.logout()
        _stop(site_id, "new_password_failed", run_id)
        _request(request_store, site_id, "decision", label, run_id)
        return {"status": "stopped", "reason": "new_password_failed", "kept": ["current", "next"]}
    _stop(site_id, "both_passwords_failed", run_id)
    _request(request_store, site_id, "password_wrong", label, run_id)
    return {"status": "stopped", "reason": "both_passwords_failed", "kept": ["current", "next"]}


# ---------------------------------------------------------------- CLI


def live_once(site_id: str, site: dict[str, Any], *, request_store=None) -> dict[str, Any]:
    marks = _load_marks().get(site_id, {})
    h = config_hash(site)
    if marks.get("dryrun_ok") != h:
        return {"status": "blocked", "problems": ["dry_run_needed"]}  # 設定が変わった／dry-run 未実施
    if marks.get("live_once_done") == h:
        return {"status": "blocked", "problems": ["live_once_already_done"]}
    from playwright.sync_api import sync_playwright

    run_id = audit.new_run_id("site")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        sites_mod.install_route_guard(page, site, site_id=site_id, run_id=run_id)
        try:
            res = login_check(site_id, site, PlaywrightSession(page, site), run_id=run_id, request_store=request_store, enforce_night=False)
        finally:
            browser.close()
    m = _load_marks()
    m.setdefault(site_id, {})["live_once_done"] = h
    _save_marks(m)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--live-once", action="store_true")
    ap.add_argument("--yes", action="store_true", help="--live-once の確認（人が付ける）")
    args = ap.parse_args(argv)
    try:
        sites = sites_mod.load_sites()
    except sites_mod.SiteConfigError as e:
        print(json.dumps({"ok": False, "reason": str(e)}))
        return 1
    site = sites.get(args.site)
    if not site:
        print(json.dumps({"ok": False, "reason": "unknown_site"}))
        return 1
    if args.live_once:
        if not args.yes:
            print(json.dumps({"ok": False, "reason": "yes_required"}))
            return 2
        res = live_once(args.site, site)
        print(json.dumps({"ok": res.get("status") == "ok", **res}, ensure_ascii=False))
        return 0 if res.get("status") == "ok" else 1
    res = dry_run(args.site, site)
    print(json.dumps({"ok": True, **res}, ensure_ascii=False))
    return 0 if res["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
