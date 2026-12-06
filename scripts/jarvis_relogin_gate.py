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


def resolve_otp_form(page, acc: dict[str, Any] | None) -> tuple[Any, Any, str]:
    """設定にある欄とボタンだけを探す。戻り: (入力欄, 送信ボタン, 理由)。理由は ok / no_input / no_submit。

    入力欄: otp_input_selector（無ければ autocomplete=one-time-code のみ）。見えている要素が 1 つだけの時に限る。
    ボタン: otp_submit_selector か otp_submit_text（完全一致のボタン／リンク）。設定が無ければ押さない。
    """
    acc = acc or {}
    in_sel = str(acc.get("otp_input_selector") or "").strip() or DEFAULT_OTP_INPUT
    inp = _single_visible(page.locator(in_sel))
    if inp is None:
        return None, None, "no_input"
    sub_sel = str(acc.get("otp_submit_selector") or "").strip()
    sub_text = str(acc.get("otp_submit_text") or "").strip()
    btn = None
    if sub_sel:
        btn = _single_visible(page.locator(sub_sel))
    elif sub_text:
        btn = _single_visible(page.get_by_role("button", name=sub_text, exact=True))
        if btn is None:
            btn = _single_visible(page.get_by_role("link", name=sub_text, exact=True))
    if btn is None:
        return None, None, "no_submit"
    return inp, btn, "ok"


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
