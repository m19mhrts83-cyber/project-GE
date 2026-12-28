#!/usr/bin/env python3
"""
地場業者（Bot2 問合せ済）からの estate 返信 → Jarvis Dashboard general トリアージ。

- ブロックしない（milestone 成功系）
- kind=mail（要確認）で general レーンに載せ、DraftWorkbench で下書き・送信
- 物件紹介メールは property_mail_match と併走（KURASHIFT deals 側）

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_reply_triage.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_reply_triage.py --push
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_reply_triage.py --push --mark-inbound-replied

正本: config/kurashift_re_vendor_reply_template.yaml
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import sys
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
TEMPLATE_PATH = REPO / "config" / "kurashift_re_vendor_reply_template.yaml"

sys.path.insert(0, str(REPO / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402

from jarvis_kurashift_vendor_match import (  # noqa: E402
    build_match_index,
    match_vendor,
)
from jarvis_night_triage_general import (  # noqa: E402
    NOISE_FROM_RE,
    NOISE_SUBJECT_RE,
    is_kurashift_property_mail,
    is_partner_address,
    load_partner_filters,
    resolve_contact_yaml,
)

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def load_template() -> dict[str, Any]:
    if not TEMPLATE_PATH.is_file():
        return {"templates": {}, "settings": {}}
    return yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8")) or {}


def render_draft(vendor_name: str, body: str, subject: str) -> str:
    tpl_data = load_template()
    settings = tpl_data.get("settings") or {}
    templates = tpl_data.get("templates") or {}
    # 送信元のメールは設定から（config/personal.example.env の GMAIL_ESTATE_EMAIL）。未設定なら下書きを作らない
    from_email = str(settings.get("from_email") or "").strip() or personal_value("GMAIL_ESTATE_EMAIL").strip()
    if not from_email:
        print("# 下書きなし: 送信元メールが未設定（GMAIL_ESTATE_EMAIL）", file=sys.stderr)
        return ""
    from_name = str(settings.get("from_name") or "").strip()
    sig = str(settings.get("signature") or f"{from_name}\n{{from_email}}").strip()
    blob = f"{subject}\n{body[:1200]}"
    if is_kurashift_property_mail(subject, body):
        key = "property_thanks"
    elif re.search(r"(ご質問|確認|教えて|いくら|予算|エリア|可能|でしょうか|\?)", blob):
        key = "question_ack"
    else:
        key = "generic"
    raw = str(templates.get(key) or templates.get("generic") or "")
    return (
        raw.replace("{vendor_name}", vendor_name or "ご担当者")
        .replace("{signature}", sig)
        .replace("{from_email}", from_email)
        .replace("{inquiry_summary}", body[:200].replace("\n", " "))
        .strip()
    )


def gmail_service():
    path = MANUAL / "token_estate.json"
    if not path.is_file():
        raise SystemExit(f"token_estate.json がありません: {path}")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    prof = svc.users().getProfile(userId="me").execute()
    my_email = (prof.get("emailAddress") or personal_value("GMAIL_ESTATE_EMAIL")).lower()
    return svc, my_email


def header_map(headers: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in headers or []:
        out[(h.get("name") or "").lower()] = h.get("value") or ""
    return out


def decode_body(payload: dict) -> str:
    parts = [payload]
    texts: list[str] = []
    while parts:
        p = parts.pop()
        body = p.get("body") or {}
        data = body.get("data")
        mime = (p.get("mimeType") or "").lower()
        if data and ("text/plain" in mime or not p.get("parts")):
            try:
                texts.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
            except Exception:
                pass
        for ch in p.get("parts") or []:
            parts.append(ch)
    return "\n".join(texts)[:8000]


def is_unsafe_vendor_reply_sender(from_email: str, from_raw: str = "") -> bool:
    """返信先にできない自動通知・noreply差出人か。"""
    return bool(NOISE_FROM_RE.search(from_email or "") or NOISE_FROM_RE.search(from_raw or ""))


# 業者の一斉配信（メルマガ・読み物）。個別の返信ではないので返信候補にしない。
# 2026-11-21 松野さん: 中央不動産の「不動産購入に関する消費税」は「メルマガ。リアクション不要」。
# 物件紹介の一斉配信は KURASHIFT 側（property_mail_match）が別に拾うので、ここで落としてよい。
NEWSLETTER_RE = re.compile(
    r"(メルマガ|メールマガジン|配信停止|配信解除|配信を停止|バックナンバー|unsubscribe|"
    r"毎号|今回の記事は|本メールでは.{0,60}お届け)",
    re.I | re.S,
)


def is_vendor_newsletter(subject: str, body: str) -> bool:
    """業者からの一斉配信（メルマガ）か。本文は HTML 混じりでもよい。"""
    return bool(NEWSLETTER_RE.search(f"{subject or ''}\n{body or ''}"))


def parse_internal_dt(ms: str) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=JST)
    except (TypeError, ValueError):
        return None


def find_vendor_replies(
    *,
    lookback_days: int = 21,
    max_threads: int = 50,
) -> list[dict[str, Any]]:
    svc, my_email = gmail_service()
    partner_emails, partner_domains = load_partner_filters(resolve_contact_yaml())
    vindex = build_match_index()
    if not vindex:
        print("# vendor index empty (contacted/replied なし)", file=sys.stderr)
        return []

    q = f"in:inbox newer_than:{max(1, lookback_days)}d -category:promotions"
    threads: list[dict] = []
    page_token = None
    while len(threads) < max_threads:
        kwargs: dict[str, Any] = {
            "userId": "me",
            "q": q,
            "maxResults": min(50, max_threads - len(threads)),
        }
        if page_token:
            kwargs["pageToken"] = page_token
        resp = svc.users().threads().list(**kwargs).execute()
        threads.extend(resp.get("threads") or [])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    out: list[dict[str, Any]] = []
    for th in threads[:max_threads]:
        tid = th.get("id")
        if not tid:
            continue
        full = svc.users().threads().get(userId="me", id=tid, format="full").execute()
        msgs = sorted(full.get("messages") or [], key=lambda m: int(m.get("internalDate") or 0))
        if not msgs:
            continue
        last = msgs[-1]
        payload = last.get("payload") or {}
        headers = header_map(payload.get("headers") or [])
        from_raw = headers.get("from", "")
        _, from_email = parseaddr(from_raw)
        from_email = (from_email or "").lower()
        if not from_email or from_email == my_email:
            continue
        # 自動通知・noreply は業者名が本文に含まれても返信候補にしない。
        # 2026-10-29: Google通知を丸喜不動産の返信と誤認した事故の再発防止。
        if is_unsafe_vendor_reply_sender(from_email, from_raw):
            continue
        if is_partner_address(from_email, partner_emails, partner_domains):
            continue

        subject = headers.get("subject") or "(件名なし)"
        if NOISE_SUBJECT_RE.search(subject):
            continue
        body = decode_body(payload)
        display = from_raw.split("<")[0].strip().strip('"') or from_email
        vendor = match_vendor(
            from_email, from_display=display, subject=subject, index=vindex
        )
        if not vendor:
            continue
        if is_vendor_newsletter(subject, body):
            print(f"# skip newsletter: {vendor.get('name')} / {subject[:40]}", file=sys.stderr)
            continue

        dt = parse_internal_dt(str(last.get("internalDate") or "0"))
        received_at = dt.strftime("%Y/%m/%d %H:%M") if dt else ""
        mid = last.get("id") or ""
        eid = hashlib.sha1(f"re-vendor|{mid}".encode()).hexdigest()[:16]
        draft = render_draft(str(vendor.get("name") or ""), body, subject)
        has_property = is_kurashift_property_mail(subject, body)

        out.append(
            {
                "id": f"re-vendor-{eid}",
                "lane": "general",
                "kind": "mail",
                "status": "pending",
                "partner": vendor.get("name"),
                "folder": None,
                "subject": subject,
                "received_at": received_at,
                "summary": f"【業者返信】{vendor.get('name')} — {(body or subject)[:120].replace(chr(10), ' ')}",
                "draft_text": draft,
                "original_body": body or None,
                "priority": "high",
                "channel": "業者返信（estate）",
                "account": "estate",
                "gmail_thread_id": tid,
                "gmail_message_id": mid,
                "from_email": from_email,
                "payload": {
                    "source": "vendor_reply_triage",
                    "re_vendor_reply": True,
                    "vendor_id": vendor.get("id"),
                    "vendor_name": vendor.get("name"),
                    "vendor_status": vendor.get("status"),
                    "has_property_signal": has_property,
                    "message_id_header": headers.get("message-id") or "",
                    "ingest_kind": "mail",
                },
                "updated_at": now_iso(),
            }
        )
    out.sort(key=lambda x: x.get("received_at") or "", reverse=True)
    return out


def merge_posted_marks(row: dict[str, Any], remote_payload: dict[str, Any] | None) -> None:
    """再取込の upsert で Slack 投稿済み印（slack_*）を消さない。

    消えると jarvis_vendor_reply_slack_post.py --from-triage が同じ件を何度も
    #consult に出す（2026-11-04 山村不動産が 05:04／05:06／05:08 に3回）。
    """
    if not isinstance(remote_payload, dict):
        return
    pl = row.setdefault("payload", {})
    for k, v in remote_payload.items():
        if k.startswith("slack_") and k not in pl:
            pl[k] = v


def push_rows(rows: list[dict[str, Any]]) -> int:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    protected = {"sent", "skipped", "snoozed", "done"}
    remote: dict[str, str] = {}
    remote_payload: dict[str, dict[str, Any]] = {}
    ids = [r["id"] for r in rows]
    for i in range(0, len(ids), 80):
        chunk = ids[i : i + 80]
        r = sb.table("triage_items").select("id,status,draft_text,payload").in_("id", chunk).execute()
        for x in r.data or []:
            remote[str(x["id"])] = str(x.get("status") or "")
            if isinstance(x.get("payload"), dict):
                remote_payload[str(x["id"])] = x["payload"]
    n = 0
    for row in rows:
        rid = row["id"]
        if rid in remote and remote[rid] in protected:
            row["status"] = remote[rid]
            continue
        merge_posted_marks(row, remote_payload.get(rid))
        sb.table("triage_items").upsert(row, on_conflict="id").execute()
        n += 1
    return n


def mark_vendors_inbound_replied(rows: list[dict[str, Any]], *, dry_run: bool) -> int:
    """YAML: 返信受信を replied_at 記録（送信前の inbound milestone）。"""
    from jarvis_kurashift_vendor_list import load_list, save_list, vendor_index

    data = load_list()
    idx = vendor_index(data)
    touched = 0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for row in rows:
        pl = row.get("payload") or {}
        vid = str(pl.get("vendor_id") or "").strip()
        if not vid or vid not in idx:
            continue
        v = idx[vid]
        if (v.get("replied_at") or "").strip():
            continue
        print(f"# mark inbound replied {vid} {v.get('name')}")
        if dry_run:
            touched += 1
            continue
        v["status"] = "replied"
        v["replied_at"] = today
        note = f"estate返信受信 {today}"
        prev = (v.get("notes") or "").strip()
        v["notes"] = f"{prev} | {note}".strip(" |") if prev else note
        touched += 1
    if touched and not dry_run:
        save_list(data)
    return touched


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Vendor reply → Jarvis Dashboard triage")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--lookback-days", type=int, default=21)
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument(
        "--mark-inbound-replied",
        action="store_true",
        help="取込時に YAML status=replied（受信 milestone）",
    )
    ap.add_argument(
        "--slack",
        action="store_true",
        help="push 後、pending を Slack #consult に草案＋操作ボタン投稿",
    )
    ap.add_argument("--slack-limit", type=int, default=5)
    ap.add_argument(
        "--no-thread-folder",
        action="store_true",
        help="push 後の「やり取りフォルダ」同期（jarvis_vendor_thread_folder.py）をしない",
    )
    args = ap.parse_args(argv)

    print("使用アカウント: estate / Gmail API（業者返信 triage）")
    rows = find_vendor_replies(
        lookback_days=args.lookback_days, max_threads=args.limit
    )
    print(f"# vendor_reply_candidates={len(rows)}")
    for r in rows:
        pl = r.get("payload") or {}
        prop = "物件シグナル" if pl.get("has_property_signal") else "質問/その他"
        print(
            f"  - {r['id']} {pl.get('vendor_id')} {r.get('partner')} "
            f"[{prop}] {r.get('subject', '')[:50]}"
        )

    if args.mark_inbound_replied and rows:
        n = mark_vendors_inbound_replied(rows, dry_run=args.dry_run or not args.push)
        print(f"# yaml inbound replied marked={n}")

    if not args.push:
        if not args.dry_run:
            print("# --push で Supabase upsert")
        return 0
    if args.dry_run:
        print("# dry-run: push skipped")
        if args.slack:
            print("# dry-run: --slack もスキップ（実 push 後に投稿）")
        return 0
    n = push_rows(rows)
    print(f"# pushed={n}")
    if not args.no_thread_folder:
        # 2026-12-04: 松野さんの返信が しきい値（既定3）回 になった業者は OneDrive にやり取りフォルダ。
        # Slack 投稿より先に回し、カードに「返信 N 回・フォルダ」を出せるようにする。失敗しても本線は止めない。
        try:
            import jarvis_vendor_thread_folder as vtf

            st = vtf.run(
                dry_run=False,
                threshold=vtf.min_replies_setting(),
                days=90,
                rows=rows,
            )
            print(f"# thread folder: {st}")
        except Exception as e:
            print(f"# thread folder soft-fail: {e}", file=sys.stderr)
    if args.slack:
        import subprocess

        cmd = [
            sys.executable,
            str(REPO / "scripts" / "jarvis_vendor_reply_slack_post.py"),
            "--from-triage",
            "--limit",
            str(max(1, args.slack_limit)),
        ]
        r = subprocess.run(cmd, cwd=str(REPO), env=os.environ.copy())
        print(f"# slack post rc={r.returncode}")
        if r.returncode != 0:
            return r.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
