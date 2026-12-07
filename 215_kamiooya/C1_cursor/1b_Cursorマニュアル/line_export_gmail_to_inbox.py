#!/usr/bin/env python3
"""
Gmail 着信の LINE 公式トーク履歴メールから .txt 添付を取り出し、
000_共通/LINE公式エクスポート/inbox/ へ保存する（Phase C 段階3）。

スマホの「トーク履歴を送信」→ 自分宛メール → 本スクリプト → inbox → line_export_inbox_to_yoritoori.py

受信箱は主アカウント（gmail.account / token_file）に加えて admin の受信箱も読む。
追加分は line_export_routes.yaml の gmail.extra_accounts で上書きできる（[] で無効）。
同じメールが両方に届いても、Message-ID と添付の中身（sha256）で1回だけ保存する。

使い方:
  python line_export_gmail_to_inbox.py
  python line_export_gmail_to_inbox.py --dry-run
  python line_export_gmail_to_inbox.py --days 30
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from gmail_to_yoritoori import (
    SCRIPT_DIR,
    build_service_for_token,
    collect_attachment_parts,
    sanitize_filename,
)
from gmail_api_scopes import resolve_read_scopes_for_token
from line_export_inbox_to_yoritoori import default_inbox_dir, default_routes_path

JST = ZoneInfo("Asia/Tokyo")
DEFAULT_STATE = Path.home() / ".cursor" / "line_export_gmail_fetched.json"
ROUTINE_MARKER = "LINE公式エクスポート Gmail取り込み（定常）"

DEFAULT_GMAIL_QUERY = (
    'has:attachment (filename:txt OR filename:zip OR filename:text) '
    '(from:line.naver.jp OR from:notify.line.me OR from:line.me OR from:linecorp.com OR '
    'subject:トーク履歴 OR subject:"Talk History" OR subject:"[LINE]" OR subject:"LINE トーク")'
)

DEFAULT_GMAIL_ACCOUNT = "matsuno.estate@gmail.com"
DEFAULT_GMAIL_TOKEN = "token_estate.json"
DEFAULT_EXTRA_ACCOUNTS = [{"token_file": "token_livingsupport.json"}]  # admin の受信箱


@dataclass
class GmailFetchStats:
    scanned: int = 0
    saved: int = 0
    skipped: int = 0
    account: str = ""
    query: str = ""
    files: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def load_gmail_config(routes_path: Path) -> dict:
    if not routes_path.is_file():
        return {}
    data = yaml.safe_load(routes_path.read_text(encoding="utf-8")) or {}
    g = data.get("gmail") if isinstance(data, dict) else None
    return g if isinstance(g, dict) else {}


def resolve_gmail_token_path(raw: str) -> Path | None:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = SCRIPT_DIR / raw
    return p if p.is_file() else None


def expected_gmail_account(cfg: dict) -> str:
    return (
        cfg.get("account")
        or os.environ.get("LINE_EXPORT_GMAIL_ACCOUNT")
        or DEFAULT_GMAIL_ACCOUNT
    ).strip()


def build_query(cfg: dict, days: int) -> str:
    base = (cfg.get("query") or os.environ.get("LINE_EXPORT_GMAIL_QUERY") or DEFAULT_GMAIL_QUERY).strip()
    extra = (cfg.get("query_extra") or "").strip()
    q = base
    if extra:
        q = f"{q} {extra}"
    if days > 0:
        q = f"{q} newer_than:{days}d"
    return q


def load_state(path: Path) -> dict:
    if not path.is_file():
        return {"messages": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("messages"), dict):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"messages": {}}


def save_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def unique_dest(dest_dir: Path, name: str) -> Path:
    dest = dest_dir / name
    if not dest.exists():
        return dest
    stem = Path(name).stem
    suffix = Path(name).suffix
    n = 2
    while True:
        candidate = dest_dir / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def message_date_jst(headers: list[dict]) -> str:
    for h in headers:
        if h.get("name", "").lower() == "date":
            try:
                dt = parsedate_to_datetime(h.get("value", ""))
                if dt.tzinfo:
                    dt = dt.astimezone(JST)
                else:
                    dt = dt.replace(tzinfo=JST)
                return dt.strftime("%Y%m%d")
            except (TypeError, ValueError, OverflowError):
                break
    return datetime.now(JST).strftime("%Y%m%d")


def subject_from_headers(headers: list[dict]) -> str:
    for h in headers:
        if h.get("name", "").lower() == "subject":
            return (h.get("value") or "").strip()
    return "LINE_export"


def is_line_export_attachment(filename: str) -> bool:
    low = filename.lower()
    return low.endswith(".txt") or low.endswith(".text")


def download_attachment(service, message_id: str, part: dict) -> bytes:
    att = (
        service.users()
        .messages()
        .attachments()
        .get(userId="me", messageId=message_id, id=part["attachmentId"])
        .execute()
    )
    data = att.get("data", "").replace("-", "+").replace("_", "/")
    return base64.b64decode(data + "=" * (-len(data) % 4))


def rfc_message_id(headers: list[dict]) -> str:
    """送信元が付ける Message-ID。受信箱が違っても同じメールなら一致する。"""
    for h in headers:
        if h.get("name", "").lower() == "message-id":
            return (h.get("value") or "").strip()
    return ""


def mail_accounts(cfg: dict) -> list[dict]:
    """読む受信箱の一覧（主アカウントが先頭）。"""
    primary = {
        "token_file": (
            cfg.get("token_file")
            or os.environ.get("LINE_EXPORT_GMAIL_TOKEN")
            or DEFAULT_GMAIL_TOKEN
        ).strip(),
        "account": expected_gmail_account(cfg),
    }
    extra = cfg.get("extra_accounts")
    if extra is None:
        extra = DEFAULT_EXTRA_ACCOUNTS
    accounts = [primary]
    seen = {primary["token_file"]}
    for item in extra:
        if not isinstance(item, dict):
            continue
        token_file = str(item.get("token_file") or "").strip()
        if not token_file or token_file in seen:
            continue
        seen.add(token_file)
        accounts.append(
            {"token_file": token_file, "account": str(item.get("account") or "").strip()}
        )
    return accounts


def connect_account(account: dict, stats: GmailFetchStats):
    """(service, email) を返す。使えなければ理由を stats に残して None。"""
    token_path = resolve_gmail_token_path(account["token_file"])
    if token_path is None:
        stats.messages.append(f"token がありません: {account['token_file']}")
        return None
    try:
        token_data = json.loads(token_path.read_text(encoding="utf-8"))
    except Exception:
        token_data = {}
    try:
        service, email_addr = build_service_for_token(
            token_path,
            scopes=resolve_read_scopes_for_token(token_data),
            open_browser=False,
        )
    except Exception as e:
        stats.messages.append(f"Gmail認証失敗 ({token_path.name}): {e}")
        return None
    expected = account.get("account") or ""
    if expected and email_addr.lower() != expected.lower():
        stats.messages.append(f"警告: 期待アカウント {expected} ≠ 実際 {email_addr}")
    return service, email_addr


def backfill_rfc_id(service, mid: str, entry: dict) -> bool:
    """Message-ID を持たない過去の記録へ補う（別の受信箱の同じメールを見分けるため）。"""
    if "rfc_id" in entry:
        return False
    try:
        msg = (
            service.users()
            .messages()
            .get(userId="me", id=mid, format="metadata", metadataHeaders=["Message-ID"])
            .execute()
        )
    except Exception:
        return False  # 次回また試す
    entry["rfc_id"] = rfc_message_id((msg.get("payload") or {}).get("headers") or [])
    return True


def seen_elsewhere(known: dict, mid: str, *, rfc_id: str = "", digest: str = "") -> bool:
    for other_mid, entry in known.items():
        if other_mid == mid:
            continue
        if rfc_id and entry.get("rfc_id") == rfc_id:
            return True
        if digest and digest in (entry.get("sha256") or []):
            return True
    return False


def fetch_from_account(
    service,
    email_addr: str,
    *,
    query: str,
    inbox: Path,
    state: dict,
    state_path: Path,
    stats: GmailFetchStats,
    dry_run: bool,
    max_messages: int,
) -> None:
    res = (
        service.users()
        .messages()
        .list(userId="me", q=query, maxResults=max_messages)
        .execute()
    )
    items = res.get("messages") or []
    if not items:
        stats.messages.append(f"該当メールなし（{email_addr}）")

    known = state.setdefault("messages", {})

    def remember(mid: str, entry: dict) -> None:
        known[mid] = {
            **entry,
            "account": email_addr,
            "ts": datetime.now().isoformat(timespec="seconds"),
        }
        if not dry_run:
            save_state(state_path, state)

    for item in items:
        mid = item.get("id")
        if not mid:
            continue
        if mid in known:
            if backfill_rfc_id(service, mid, known[mid]) and not dry_run:
                save_state(state_path, state)
            if not dry_run:
                stats.skipped += 1
                continue
        stats.scanned += 1
        msg = service.users().messages().get(userId="me", id=mid, format="full").execute()
        payload = msg.get("payload") or {}
        headers = payload.get("headers") or []
        subject = subject_from_headers(headers)
        rfc_id = rfc_message_id(headers)
        if seen_elsewhere(known, mid, rfc_id=rfc_id):
            stats.skipped += 1
            stats.messages.append(f"スキップ（別の受信箱で取得済み）: {email_addr} / {subject[:40]}")
            remember(mid, {"files": [], "subject": subject, "rfc_id": rfc_id})
            continue

        date_prefix = message_date_jst(headers)
        saved_names: list[str] = []
        digests: list[str] = []
        duplicated = False
        for part in collect_attachment_parts(payload):
            fname = part.get("filename") or "line_export.txt"
            if not is_line_export_attachment(fname):
                continue
            buf = download_attachment(service, mid, part)
            digest = hashlib.sha256(buf).hexdigest()
            if seen_elsewhere(known, mid, digest=digest):
                duplicated = True
                digests.append(digest)
                continue
            safe_subj = sanitize_filename(subject)[:60]
            dest = unique_dest(inbox, f"{safe_subj}_{date_prefix}_{sanitize_filename(fname)}")
            if not dry_run:
                inbox.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(buf)
            digests.append(digest)
            saved_names.append(dest.name)
            stats.saved += 1
            stats.files.append(dest.name)

        if saved_names:
            stats.messages.append(
                f"保存: {email_addr} / {subject[:40]} → {', '.join(saved_names)}"
            )
        else:
            stats.skipped += 1
            if duplicated:
                stats.messages.append(f"スキップ（同じ添付を取得済み）: {email_addr} / {subject[:40]}")
        if saved_names or duplicated:
            remember(
                mid,
                {"files": saved_names, "subject": subject, "rfc_id": rfc_id, "sha256": digests},
            )


def fetch_line_exports_from_gmail(
    *,
    inbox_dir: Path | None = None,
    routes_path: Path | None = None,
    state_path: Path | None = None,
    days: int | None = None,
    dry_run: bool = False,
    max_messages: int = 50,
) -> GmailFetchStats:
    inbox = (inbox_dir or default_inbox_dir()).expanduser().resolve()
    routes_p = routes_path or default_routes_path()
    cfg = load_gmail_config(routes_p)
    if cfg.get("enabled") is False:
        stats = GmailFetchStats()
        stats.messages.append("gmail.enabled=false のためスキップ")
        return stats

    day_window = int(days if days is not None else cfg.get("days") or 365)
    query = build_query(cfg, day_window)
    sp = state_path or Path(
        os.environ.get("LINE_EXPORT_GMAIL_STATE_PATH", str(DEFAULT_STATE))
    )
    state = load_state(sp)
    stats = GmailFetchStats(query=query)

    emails: list[str] = []
    for account in mail_accounts(cfg):
        connected = connect_account(account, stats)
        if connected is None:
            continue
        service, email_addr = connected
        emails.append(email_addr)
        try:
            fetch_from_account(
                service,
                email_addr,
                query=query,
                inbox=inbox,
                state=state,
                state_path=sp,
                stats=stats,
                dry_run=dry_run,
                max_messages=max_messages,
            )
        except Exception as e:  # 片方の受信箱の失敗でもう片方を止めない
            stats.messages.append(f"Gmail取得失敗 ({email_addr}): {e}")

    stats.account = " / ".join(emails)
    return stats


def render_routine_block(stats: GmailFetchStats) -> str:
    acct = stats.account or DEFAULT_GMAIL_ACCOUNT
    lines = [
        "---",
        f"📎 {ROUTINE_MARKER}",
        f"- アカウント: {acct}",
        f"- Gmail スキャン: {stats.scanned}件（inbox 保存 {stats.saved} / スキップ {stats.skipped}）",
    ]
    if stats.files:
        lines.append(f"- 保存ファイル: {', '.join(stats.files[:5])}" + (" …" if len(stats.files) > 5 else ""))
    else:
        lines.append("- 保存ファイル: なし")
    lines.append("---")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Gmail の LINE エクスポート添付 → inbox")
    parser.add_argument("--inbox-dir", type=Path, default=None)
    parser.add_argument("--routes-yaml", type=Path, default=None)
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-messages", type=int, default=50)
    args = parser.parse_args()

    stats = fetch_line_exports_from_gmail(
        inbox_dir=args.inbox_dir,
        routes_path=args.routes_yaml,
        days=args.days,
        dry_run=bool(args.dry_run),
        max_messages=max(1, args.max_messages),
    )
    for msg in stats.messages:
        print(msg, file=sys.stderr)
    print(render_routine_block(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
