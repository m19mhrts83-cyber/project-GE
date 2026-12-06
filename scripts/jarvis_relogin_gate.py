#!/usr/bin/env python3
"""再ログインの共通ゲート（アイテム321 P0）。playwright に依存しない純粋な部分。

  - 口座設定の引き方（normalize_otp_channel / account_by_match / site_id_for）
  - OTP 入力欄・ボタンを「設定にあるものだけ」で探す（resolve_otp_form）
  - 始めてよい口座の選別（gate_names：事前点検・再ログイン台帳）と、試行の記録（log_attempt）

値（パスワード・コード）は扱わない。
"""
from __future__ import annotations

import hashlib
import re
import sys
from typing import Any

import jarvis_login_otp as login_otp
import jarvis_relogin_audit as audit
import jarvis_relogin_ledger as ledger

CHANNEL_ALIASES = {
    "sms": "sms_messages",
    "sms_messages": "sms_messages",
    "gmail": "gmail_api",
    "gmail_api": "gmail_api",
    "none": "none",
    "off": "none",
    "": "none",
}


def normalize_otp_channel(raw: str | None) -> str:
    key = str(raw or "").strip().lower()
    return CHANNEL_ALIASES.get(key, key)


def account_by_match(cfg: dict[str, Any], name: str) -> dict[str, Any] | None:
    for acc in cfg.get("accounts") or []:
        if not isinstance(acc, dict):
            continue
        m = str(acc.get("match") or "")
        if m and (m in name or name in m):
            return acc
    return None


DEFAULT_OTP_INPUT = "input[autocomplete='one-time-code']"


def site_id_for(acc: dict[str, Any] | None, name: str) -> str:
    """台帳・監査用のサイト id。設定の id を使い、無ければ名前から機械的に作る（口座番号は入れない）。"""
    sid = str((acc or {}).get("id") or "").strip()
    if sid:
        return sid
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", name).strip("_").lower()
    if not slug:  # 日本語だけの名前は衝突しないよう短いハッシュにする
        slug = "acct_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return slug[:40]


def _single_visible(locator):
    """見えている要素がちょうど 1 つならそれ、そうでなければ None（推測で選ばない）。"""
    try:
        n = locator.count()
    except Exception:
        return None
    seen = []
    for i in range(min(n, 20)):
        el = locator.nth(i)
        try:
            if el.is_visible():
                seen.append(el)
        except Exception:
            continue
    return seen[0] if len(seen) == 1 else None


def resolve_form(page, *, input_selector: str, submit_selector: str = "", submit_text: str = "") -> tuple[Any, Any, str]:
    """設定にある欄とボタンだけを探す。戻り: (入力欄, 送信ボタン, 理由)。理由は ok / no_input / no_submit。

    見えている要素がちょうど 1 つの時だけ採る。ボタンは CSS か、ボタン／リンクの文字の完全一致。設定が無ければ押さない。
    """
    inp = _single_visible(page.locator(input_selector)) if input_selector else None
    if inp is None:
        return None, None, "no_input"
    btn = None
    if submit_selector:
        btn = _single_visible(page.locator(submit_selector))
    elif submit_text:
        btn = _single_visible(page.get_by_role("button", name=submit_text, exact=True))
        if btn is None:
            btn = _single_visible(page.get_by_role("link", name=submit_text, exact=True))
    if btn is None:
        return None, None, "no_submit"
    return inp, btn, "ok"


def resolve_otp_form(page, acc: dict[str, Any] | None) -> tuple[Any, Any, str]:
    """ログインのコード用。入力欄は otp_input_selector（無ければ autocomplete=one-time-code のみ）。
    ボタンは otp_submit_selector か otp_submit_text。"""
    acc = acc or {}
    return resolve_form(
        page,
        input_selector=str(acc.get("otp_input_selector") or "").strip() or DEFAULT_OTP_INPUT,
        submit_selector=str(acc.get("otp_submit_selector") or "").strip(),
        submit_text=str(acc.get("otp_submit_text") or "").strip(),
    )


def gate_names(
    names: list[str],
    cfg: dict[str, Any],
    *,
    run_id: str,
    launchd: bool,
    try_otp: bool,
    enforce_ledger: bool,
) -> tuple[list[str], list[dict]]:
    """始めてよい口座だけ返し、始めない口座は理由つきの結果にする。

    - try_otp で SMS 口座の時は、先に chat.db を開けるか（フルディスクアクセス）を確かめる。
      開けないなら更新も押さない（コードを読めないまま SMS を発火させない）。
    - 自動実行（--from-stale）は再ログイン台帳の上限（1 日 2 回・夜間なし・停止中）を守る。
    """
    allowed: list[str] = []
    skipped: list[dict] = []
    sms_ok: tuple[bool, str] | None = None
    for name in names:
        acc = account_by_match(cfg, name)
        site = site_id_for(acc, name)
        if try_otp and normalize_otp_channel((acc or {}).get("otp_channel")) == "sms_messages":
            if sms_ok is None:
                sms_ok = login_otp.preflight("sms_messages")
                if not sms_ok[0]:
                    print(
                        f"# 事前点検に失敗: {sms_ok[1]}（フルディスクアクセスを確認）。SMS 口座は始めません",
                        file=sys.stderr,
                    )
            if not sms_ok[0]:
                audit.record(
                    "preflight", run_id=run_id, site=site, step="N03", actor="program",
                    check="chat_db", result="failed", reason=sms_ok[1], launchd=launchd,
                )
                skipped.append(
                    {"name": name, "ok": False, "reason": "preflight_failed", "detail": sms_ok[1]}
                )
                continue
        if enforce_ledger:
            dec = ledger.check(site)
            if not dec.ok:
                audit.record(
                    "ledger_gate", run_id=run_id, site=site, step="N02", actor="program",
                    result="skipped", reason=dec.reason, launchd=launchd,
                )
                skipped.append({"name": name, "ok": True, "skipped": dec.reason})
                continue
        allowed.append(name)
    return allowed, skipped


def log_attempt(
    name: str, cfg: dict[str, Any], res: dict[str, Any], *, run_id: str, launchd: bool
) -> None:
    """台帳に 1 回数え、監査に残す（値なし）。"""
    acc = account_by_match(cfg, name)
    site = site_id_for(acc, name)
    result = "ok" if res.get("ok") else str(res.get("reason") or "failed")
    try:
        n = ledger.record_attempt(site, result, run_id=run_id)
    except OSError:
        n = 0
    audit.record(
        "update_attempt", run_id=run_id, site=site, step="N05", actor="program",
        result="ok" if res.get("ok") else "failed", reason=res.get("reason") or res.get("otp") or "",
        attempt_no=n, otp_channel=res.get("channel") or "", launchd=launchd,
    )


def fill_form(inp, btn, code: str, page) -> bool:
    """解決済みの入力欄へ入れ、解決済みのボタンを押す。コードはログに出さない。"""
    try:
        inp.fill(code)
        btn.click()
    except Exception:
        return False
    page.wait_for_timeout(2500)
    return True


def human_otp_step(page, acc: dict[str, Any] | None, human, *, detect_blocker, site: str, run_id: str = "") -> dict[str, Any]:
    """自動で取れなかったログインのコードを、松野さんが入力ページに入れた値で入れる（1 回だけ）。

    入力欄・ボタンが設定どおりに見つからない時は、人にも頼まない（頼んでも入れられない）。
    """
    inp, btn, why = resolve_otp_form(page, acc)
    if why != "ok":
        audit.record("otp_form", run_id=run_id, site=site, step="N12", actor="program", result="stopped", reason=why)
        return {"otp": "needs_user", "detail": f"form_{why}"}
    code = human.ask(kind="otp", hint=f"{(acc or {}).get('otp_digits') or 6}桁")
    if not code:
        return {"otp": "human_timeout"}
    ok = fill_form(inp, btn, code, page)
    del code
    if not ok:
        return {"otp": "fill_failed"}
    blocker = detect_blocker(page)
    if blocker == "captcha":
        return {"otp": "captcha_after_fill"}
    if blocker == "otp_required":
        return {"otp": "still_required"}
    return {"otp": "submitted", "by": "human"}


def build_human(request_id: str):
    """［今やる］の依頼の中でだけ、入力ページ経由の人の入力口を作る。"""
    if not request_id:
        return None
    try:
        from jarvis_relogin_human import HumanChannel
        from jarvis_relogin_requests import SupabaseStore

        return HumanChannel(SupabaseStore(), request_id)
    except Exception as e:  # 入力口が作れない時は人に頼まず、いつもどおり止まる
        print(f"# human channel unavailable: {type(e).__name__}", file=sys.stderr)
        return None


def open_help_requests(results: list[dict], cfg: dict[str, Any], *, run_id: str, store=None) -> list[dict]:
    """人が要る結果だけ、依頼の行を作る（N10）。手続きは始めない・知らせは待ち受けが出す。

    - コードを自動で取れなかった（アプリのコード・取得失敗）→ otp（入力ページで入れてもらう）
    - 入力欄の設定が無い・画面が分からない → unknown_screen（確認だけ。ここでは押さない）
    - 画像文字で AI が外れた／使えない → captcha（入力ページで画像を見て入れてもらう）。パズル型・チェック型 → decision
    """
    try:
        from jarvis_relogin_requests import SupabaseStore, create_request

        store = store or SupabaseStore()
    except Exception:
        return []
    made: list[dict] = []
    for r in results:
        reason = r.get("reason")
        if reason not in ("otp_required", "captcha"):
            continue
        acc = account_by_match(cfg, str(r.get("name") or ""))
        site = site_id_for(acc, str(r.get("name") or ""))
        detail = str(r.get("detail") or "")
        # 入力欄の設定が無い・見つからない（detail=form_*）は「分からない画面」、パズル型・チェック型は人が画面で（decision）。
        # それ以外は入力ページで入れてもらう
        if detail.startswith("form_"):
            kind = "unknown_screen"
        elif detail == "unsupported_type":
            kind = "decision"
        else:
            kind = "captcha" if reason == "captcha" else "otp"
        try:
            row, _new = create_request(store, site=site, kind=kind, label=str((acc or {}).get("label") or r.get("name") or ""), run_id=run_id)
            made.append(row)
        except Exception:
            continue
    return made
