#!/usr/bin/env python3
"""管理会社・事前確認への返信を estate Gmail から拾い、判定案＋返信下書きを出す。

何をする:
  estate の Gmail（API・読むだけ）で直近 N 日の受信を探し、管理会社台帳
  （config/kurashift_mgmt_vendor_list.yaml・jarvis_kurashift_mgmt_vendor_list.py が読む）の
  contacted/replied の相手に当たるメールについて、NG/OK らしさの判定案を出す。
  --write-drafts で判定・返信下書きの MD を作る。メールは送らない（送信は本人承認後に別の手順）。
  --apply かつ --dry-run なしのときだけ、NG と判定したものを台帳で skip にし、sync（--apply）を呼ぶ。
  画面は使わない（Gmail API と YAML だけ。Selenium・ブラウザ・ロック解除は不要＝headless で動く）。
  既定の Python が ~/selenium_env の venv なのは Mac の共通 venv を使い回しているだけ。

方針（2026-08-27）:
  - 初回事前確認（定型）: 送信前確認不要（S9）
  - 2回目以降の返信メール: 下書きを出し、本人承認後のみ送信（対外確認）
  - 空室対象にするか（vacancy_listing_ok）は人手確定 → YAML → Supabase sync

呼び出し元: scripts/jarvis_morning_mac_refresh.py（--days 7 --dry-run・朝の Mac 更新）。手でも動かす:
  python3 scripts/jarvis_grok_mgmt_reply_apply.py --days 14 --dry-run        # 判定案を表示だけ
  python3 scripts/jarvis_grok_mgmt_reply_apply.py --days 14 --write-drafts   # 下書き MD も作る
  # 判定確定後:
  python3 scripts/jarvis_kurashift_mgmt_vendor_list.py \\
    --mark ID --status replied --vacancy-listing-ok true
  python3 scripts/jarvis_kurashift_mgmt_vendor_sync.py --apply

読むもの:
  - Gmail トークン: 215_kamiooya/C1_cursor/1b_Cursorマニュアル/token_estate.json
    （JARVIS_MGMT_REPLY_TOKEN で差し替え可。期限切れなら更新して同じ所へ書き戻す）
  - 管理会社台帳（上記 YAML）
  - 個人の値（--write-drafts のときだけ。どれか欠けたら始める前に止める・終了コード 2）:
      OWNER_NAME（呼び名・「〇〇です」）／PERSONAL_NAME（署名の氏名）／GMAIL_ESTATE_EMAIL（送信元・署名）
      … 環境変数 → .env.jarvis_private（jarvis_personal_config.personal_value）。見本は config/personal.example.env
      携帯番号 … config/owner_contact.private.json（jarvis_private_config.owner_mobile）
書くもの:
  - 状態: .jarvis_state/mgmt_precheck_reply.json（JARVIS_MGMT_REPLY_STATE で差し替え可。--dry-run でも提案を残す）
  - 下書き: .jarvis_state/mgmt_reply_drafts/（JARVIS_MGMT_REPLY_DRAFT_DIR で差し替え可）
  - --apply 時だけ: 管理会社台帳の更新と sync の呼び出し（Supabase へ反映）
設定（環境変数・省略時は従来どおり）:
  JARVIS_PYTHON  sync を呼ぶ Python（既定 ~/selenium_env/venv/bin/python、無ければ今の Python）

テスト: scripts/tests/test_grok_mgmt_reply_apply.py（Gmail・台帳・sync は偽物）
使用アカウント: estate / Gmail API
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"


def _env_path(name: str, default: Path) -> Path:
    raw = (os.environ.get(name) or "").strip()
    return Path(os.path.expanduser(raw)) if raw else default


STATE_PATH = _env_path("JARVIS_MGMT_REPLY_STATE", REPO / ".jarvis_state" / "mgmt_precheck_reply.json")
DRAFT_DIR = _env_path("JARVIS_MGMT_REPLY_DRAFT_DIR", REPO / ".jarvis_state" / "mgmt_reply_drafts")
TOKEN_PATH = _env_path("JARVIS_MGMT_REPLY_TOKEN", MANUAL / "token_estate.json")
# Mac の共通 venv（ホーム基準）。無い環境ではいま動いている Python で sync を呼ぶ
_MAC_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"


def resolve_python() -> Path:
    """sync 用の Python: JARVIS_PYTHON → ~/selenium_env の venv → 今の Python。"""
    explicit = (os.environ.get("JARVIS_PYTHON") or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    return _MAC_PY if _MAC_PY.exists() else Path(sys.executable)


PY = resolve_python()
LIST_SCRIPT = REPO / "scripts" / "jarvis_kurashift_mgmt_vendor_list.py"
SYNC_SCRIPT = REPO / "scripts" / "jarvis_kurashift_mgmt_vendor_sync.py"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]

sys.path.insert(0, str(REPO / "scripts"))
import jarvis_private_config as private_config  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_kurashift_mgmt_vendor_list import (  # noqa: E402
    ensure_precheck_fields,
    load_list,
    mark_vendor,
)


# 下書きに入れる個人の値（公開リポに書かない）。--write-drafts のときだけ必要
SIGNATURE_KEYS = ("OWNER_NAME", "PERSONAL_NAME", "GMAIL_ESTATE_EMAIL")


def signature_values() -> dict[str, str]:
    """下書きの呼び名・署名・送信元。1つでも欠けたら PrivateConfigError（値は出さない）。"""
    vals = {k: (personal_value(k) or "").strip() for k in SIGNATURE_KEYS}
    missing = [k for k, v in vals.items() if not v]
    if missing:
        raise private_config.PrivateConfigError(
            f"{'/'.join(missing)} が未設定です（環境変数か .env.jarvis_private。見本 config/personal.example.env）"
        )
    vals["mobile"] = private_config.owner_mobile()
    return vals


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_jst() -> str:
    # rough; enough for filenames
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m-%d")


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {"processed_ids": [], "last_run_at": None, "proposals": []}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"processed_ids": [], "last_run_at": None, "proposals": []}
        data.setdefault("processed_ids", [])
        data.setdefault("proposals", [])
        return data
    except Exception:
        return {"processed_ids": [], "last_run_at": None, "proposals": []}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = now_iso()
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def gmail_service():
    # Google のライブラリはここでだけ読む（判定・下書きのテストを入れずに走らせるため）
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    path = TOKEN_PATH
    if not path.is_file():
        raise FileNotFoundError(f"token not found: {path}")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        from jarvis_google_token_save import save_creds_keep_scopes
        save_creds_keep_scopes(path, creds)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def body_text(payload: dict[str, Any]) -> str:
    def walk(p: dict[str, Any]) -> str:
        if (p.get("mimeType") or "").startswith("multipart/"):
            for c in p.get("parts") or []:
                t = walk(c)
                if t:
                    return t
        if p.get("mimeType") in ("text/plain", "text/html"):
            data = (p.get("body") or {}).get("data")
            if data:
                raw = base64.urlsafe_b64decode(data.encode()).decode("utf-8", "replace")
                raw = re.sub(r"<[^>]+>", " ", raw)
                return raw
        return ""

    return walk(payload or {})


def header_map(headers: list[dict[str, str]]) -> dict[str, str]:
    return {h.get("name", "").lower(): h.get("value", "") for h in headers}


def domain_from_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        host = (urlparse(u).hostname or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def guess_intent(text: str) -> str:
    t = text or ""
    if any(
        x in t
        for x in (
            "ご協力できず",
            "お断り",
            "対応しておりません",
            "お受けでき",
            "仲介業を行ってい",
            "お力になれ",
        )
    ):
        return "ng"
    if any(
        x in t
        for x in (
            "よろしくお願い",
            "ご連絡ありがとうございます",
            "お電話",
            "詳細",
            "可能です",
            "大丈夫です",
            "協力",
            "お受けできます",
            "募集",
            "管理",
        )
    ):
        return "ok_or_unclear"
    return "unclear"


def suggest_vacancy(intent: str) -> str:
    if intent == "ng":
        return "false"
    if intent == "ok_or_unclear":
        return "review"  # 人手で true/false
    return "review"


def match_vendors(
    from_hdr: str, subject: str, body: str, vendors: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    blob = f"{from_hdr} {subject} {body}".lower()
    hits: list[dict[str, Any]] = []
    for v in vendors:
        ensure_precheck_fields(v)
        st = str(v.get("status") or "")
        if st not in ("contacted", "replied", "pending"):
            continue
        name = str(v.get("name") or "").strip()
        email = str(v.get("contact_email") or "").strip().lower()
        url_dom = domain_from_url(str(v.get("url") or v.get("contact_url") or ""))
        score = 0
        if email and email in from_hdr.lower():
            score += 5
        if email and "@" in email:
            dom = email.split("@", 1)[1]
            if dom and dom in from_hdr.lower():
                score += 2
        if url_dom and url_dom in from_hdr.lower():
            score += 4
        if name and len(name) >= 4 and name.lower() in blob:
            score += 3
        if score >= 3:
            hits.append({**v, "_match_score": score})
    hits.sort(key=lambda x: -int(x.get("_match_score") or 0))
    return hits


def draft_reply_body(
    *, vendor_name: str, intent: str, their_snippet: str, sig: dict[str, str] | None = None
) -> str:
    """2回目以降用の返信下書き（送信は本人承認後）。sig は signature_values() の値。"""
    sig = sig or signature_values()
    greet = f"お世話になります。{sig['OWNER_NAME']}です。\n\n"
    footer = f"{sig['PERSONAL_NAME']}\n{sig['GMAIL_ESTATE_EMAIL']}\n{sig['mobile']}\n"
    if intent == "ng":
        return (
            f"{vendor_name} 御中\n\n"
            + greet
            + "ご丁寧なご返信ありがとうございます。\n"
            "ご事情承知いたしました。また機会がございましたらよろしくお願いいたします。\n\n"
            + footer
        )
    # ok / unclear — 空室対象可否の確認を深掘りしつつ礼
    return (
        f"{vendor_name} 御中\n\n"
        + greet
        + "ご返信ありがとうございます。\n"
        "今後空室が出た際のご紹介・募集のご協力について、引き続きお願いできれば幸いです。\n"
        "戸別管理についても、差し支えなければ可否だけお知らせください。\n\n"
        "資料フォルダは初回メールの Drive リンクをご覧ください。\n"
        "追加で必要な情報があればお申し付けください。\n\n"
        + footer
        + "\n"
        "---\n"
        f"（相手文面抜粋）{their_snippet[:200]}\n"
    )


def write_draft(prop: dict[str, Any], sig: dict[str, str] | None = None) -> Path:
    DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    vid = str(prop.get("vendor_id") or "unknown")
    safe = re.sub(r"[^\w\-一-龥]+", "_", vid)[:80]
    path = DRAFT_DIR / f"{today_jst()}_{safe}.md"
    intent = str(prop.get("intent_guess") or "unclear")
    vac = suggest_vacancy(intent)
    mark_ok = (
        f'--mark {vid} --status replied --vacancy-listing-ok true '
        f'--note "precheck_reply:ok"'
    )
    mark_ng = (
        f'--mark {vid} --status skip --vacancy-listing-ok false '
        f'--note "precheck_reply:ng"'
    )
    sig = sig or signature_values()
    owner = sig["OWNER_NAME"]
    body = draft_reply_body(
        vendor_name=str(prop.get("vendor_name") or ""),
        intent=intent,
        their_snippet=str(prop.get("snippet") or ""),
        sig=sig,
    )
    text = (
        f"# 管理会社返信 — 判定・返信下書き\n\n"
        f"- 日時: {now_iso()}\n"
        f"- vendor: `{vid}` / {prop.get('vendor_name')}\n"
        f"- From: {prop.get('from')}\n"
        f"- Subject: {prop.get('subject')}\n"
        f"- intent_guess: **{intent}**\n"
        f"- vacancy_listing 提案: **{vac}**（review=人手確定）\n"
        f"- gmail_id: `{prop.get('message_id')}`\n\n"
        f"## 判定（{owner}へ）\n\n"
        f"空室対策メールの対象に含めますか？\n\n"
        f"- OK なら:\n```\n{mark_ok}\n```\n"
        f"- NG なら:\n```\n{mark_ng}\n```\n"
        f"確定後: `jarvis_kurashift_mgmt_vendor_sync.py --apply`\n\n"
        f"## 返信メール下書き（2回目以降 · **承認後のみ送信**）\n\n"
        f"From: {sig['GMAIL_ESTATE_EMAIL']}\n"
        f"To: （相手 From）\n"
        f"Subject: Re: {prop.get('subject')}\n\n"
        f"```\n{body}```\n\n"
        f"## 送信ルール\n\n"
        f"- 初回事前確認（定型）: 確認不要\n"
        f"- 本下書き（2回目以降）: **{owner}承認後**に Jarvis が送信\n"
    )
    path.write_text(text, encoding="utf-8")
    return path


def run(
    *,
    days: int,
    apply: bool,
    dry_run: bool,
    write_drafts: bool,
    sig: dict[str, str] | None = None,
) -> dict[str, Any]:
    print("使用アカウント: estate / Gmail API（管理会社・事前確認返信）")
    state = load_state()
    processed = set(str(x) for x in (state.get("processed_ids") or []))
    data = load_list()
    vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
    contacted = [
        v
        for v in vendors
        if str(v.get("status") or "") in ("contacted", "replied")
    ]

    svc = gmail_service()
    q = f"newer_than:{max(1, days)}d -from:me -subject:[Grok"
    res = svc.users().messages().list(userId="me", q=q, maxResults=50).execute()
    msgs = res.get("messages") or []
    proposals: list[dict[str, Any]] = []
    draft_paths: list[str] = []
    applied = 0

    for m in msgs:
        mid = m["id"]
        if mid in processed:
            continue
        full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
        hm = header_map(full.get("payload", {}).get("headers") or [])
        subject = hm.get("subject") or ""
        frm = hm.get("from") or ""
        body = body_text(full.get("payload") or {})[:4000]
        if any(
            x in frm.lower()
            for x in ("kenbiya", "noreply", "newsletter", "westudy", "emailme", "cowcamo")
        ):
            continue
        hits = match_vendors(frm, subject, body, contacted or vendors)
        if not hits:
            continue
        intent = guess_intent(body + "\n" + subject)
        top = hits[0]
        prop = {
            "message_id": mid,
            "subject": subject[:120],
            "from": frm[:160],
            "vendor_id": top.get("id"),
            "vendor_name": top.get("name"),
            "match_score": top.get("_match_score"),
            "intent_guess": intent,
            "vacancy_suggest": suggest_vacancy(intent),
            "snippet": (body or "")[:240].replace("\n", " "),
            "send_policy": "followup_needs_approval",
        }
        proposals.append(prop)
        if write_drafts:
            p = write_draft(prop, sig)
            draft_paths.append(str(p))
            prop["draft_path"] = str(p)

        if apply and not dry_run and intent == "ng":
            mark_vendor(
                str(top["id"]),
                status="skip",
                note="precheck_reply:ng",
                vacancy_listing_ok="false",
                dry_run=False,
            )
            applied += 1
            processed.add(mid)

    if apply and not dry_run:
        state["processed_ids"] = sorted(processed)[-500:]
        if applied and SYNC_SCRIPT.is_file():
            subprocess.run(
                [str(PY), str(SYNC_SCRIPT), "--apply"],
                cwd=str(REPO),
                check=False,
            )

    state["proposals"] = proposals[-30:]
    save_state(state)

    out = {
        "ok": True,
        "days": days,
        "proposals": proposals,
        "draft_paths": draft_paths,
        "contacted_vendors": len(contacted),
        "auto_applied_ng": applied,
        "dry_run": dry_run or not apply,
        "note": (
            "OK確定は人手。下書き送信は承認後。"
            "初回定型のみ確認不要。"
        ),
    }
    print("📎 管理会社・事前確認返信")
    print(f"- 提案: {len(proposals)} 件 · contacted/replied台帳 {len(contacted)}")
    print(f"- 下書き: {len(draft_paths)} 件")
    print(f"- 自動NG適用: {applied}")
    for d in draft_paths:
        print(f"  draft: {d}")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(
        "MGMT_REPLY_APPLY:"
        + json.dumps({k: out[k] for k in out if k != "proposals"}, ensure_ascii=False)
    )
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--apply", action="store_true", help="NGのみ自動 skip+sync")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--write-drafts",
        action="store_true",
        help="判定・返信下書き MD を .jarvis_state/mgmt_reply_drafts/ へ",
    )
    args = ap.parse_args()
    dry = args.dry_run or not args.apply
    sig = None
    if args.write_drafts:
        try:
            sig = signature_values()  # 途中で止まらないよう、始める前に確かめる
        except private_config.PrivateConfigError as e:
            print(f"# {e}", file=sys.stderr)
            return private_config.EXIT_CODE
    run(
        days=args.days,
        apply=bool(args.apply),
        dry_run=dry,
        write_drafts=bool(args.write_drafts),
        sig=sig,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
