#!/usr/bin/env python3
"""
Jarvis トリアージ閉じた件の Gmail 既読キャッチアップ（Mac）。

ダッシュボードでスキップ／送信済み／対応済みにしたあと、
Vercel に GMAIL_ADMIN_TOKEN_B64 が無い場合などの取りこぼしを埋める。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_triage_gmail_read_catchup.py
  ~/selenium_env/venv/bin/python scripts/jarvis_triage_gmail_read_catchup.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_triage_gmail_read_catchup.py --cleanup-re-pending
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"

TOKEN_BY_ACCOUNT = {
    "admin": "token_livingsupport.json",
    "mail_admin": "token_livingsupport.json",
    "estate": "token_estate.json",
    "mail_estate": "token_estate.json",
    "m19m": "token_m19m.json",
    "mail_m19m": "token_m19m.json",
}


def mailbox_of(row: dict) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from jarvis_mail_account import mailbox_of as _m

    return _m(row)


def sb_client() -> Any:
    from supabase import create_client
    import os

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def gmail_service(token_name: str) -> Any:
    sys.path.insert(0, str(MANUAL))
    import json

    from gmail_api_scopes import GMAIL_SCOPES_READ_MODIFY  # type: ignore
    from gmail_to_yoritoori import build_service_for_token  # type: ignore

    token = MANUAL / token_name
    if not token.is_file():
        raise FileNotFoundError(f"token missing: {token}")
    # 既読化は modify が必要。非対話ではブラウザ同意を開かない。
    try:
        _ = json.loads(token.read_text(encoding="utf-8"))
    except Exception:
        pass
    service, _ = build_service_for_token(
        token, scopes=list(GMAIL_SCOPES_READ_MODIFY), open_browser=False
    )
    if not service:
        raise RuntimeError(f"failed gmail service for {token_name}")
    return service


def mark_one(svc: Any, message_id: str) -> None:
    svc.users().messages().modify(
        userId="me",
        id=message_id,
        body={"removeLabelIds": ["UNREAD"]},
    ).execute()


def _mark_rows(
    sb: Any,
    rows: list[dict[str, Any]],
    *,
    dry_run: bool,
    label: str,
) -> dict[str, Any]:
    ok = 0
    skip = 0
    fail = 0
    services: dict[str, Any] = {}

    for row in rows:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if payload.get("gmail_read_at"):
            skip += 1
            continue
        gid = (row.get("gmail_message_id") or "").strip()
        if not gid:
            skip += 1
            continue
        # m19m 宛でもメールがあるのは admin 受信箱（payload.mailbox_account）
        account = mailbox_of(row).lower()
        token_name = TOKEN_BY_ACCOUNT.get(account, "token_livingsupport.json")
        if dry_run:
            print(
                f"# dry-run mark-read [{label}] id={row.get('id')} "
                f"gmail={gid} account={account}"
            )
            ok += 1
            continue
        try:
            if token_name not in services:
                services[token_name] = gmail_service(token_name)
            mark_one(services[token_name], gid)
            payload = {
                **payload,
                "gmail_read_at": datetime.now(timezone.utc).isoformat(),
            }
            if not payload.get("gmail_read_on"):
                payload["gmail_read_on"] = label
            payload.pop("gmail_read_pending", None)
            payload.pop("gmail_read_error", None)
            sb.table("triage_items").update(
                {
                    "payload": payload,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", row["id"]).execute()
            ok += 1
            print(
                f"📎 triage_gmail_read [{label}]: id={row['id']} "
                f"gmail={gid} account={account}"
            )
        except Exception as e:
            fail += 1
            payload = {
                **payload,
                "gmail_read_pending": True,
                "gmail_read_error": str(e)[:200],
            }
            try:
                sb.table("triage_items").update({"payload": payload}).eq(
                    "id", row["id"]
                ).execute()
            except Exception:
                pass
            print(f"# fail id={row.get('id')}: {e}", file=sys.stderr)

    return {"ok": ok, "skipped_already": skip, "fail": fail, "dry_run": dry_run}


def catchup_closed(*, dry_run: bool = False, limit: int = 80) -> dict[str, Any]:
    """スキップ／送信済／対応済で未既読の取りこぼし。"""
    sb = sb_client()
    resp = (
        sb.table("triage_items")
        .select("id,status,gmail_message_id,account,payload,updated_at")
        .in_("status", ["skipped", "sent", "done"])
        .not_.is_("gmail_message_id", "null")
        .order("updated_at", desc=True)
        .limit(limit)
        .execute()
    )
    return _mark_rows(sb, resp.data or [], dry_run=dry_run, label="catchup_closed")


def catchup_slack_ma_digest(*, dry_run: bool = False, limit: int = 40) -> dict[str, Any]:
    """Slack メール要対応に出したのに Gmail 未既読の取りこぼし（昼GHA等）。"""
    sb = sb_client()
    resp = (
        sb.table("triage_items")
        .select("id,status,gmail_message_id,account,payload,updated_at")
        .eq("status", "pending")
        .not_.is_("gmail_message_id", "null")
        .order("updated_at", desc=True)
        .limit(max(limit * 3, 60))
        .execute()
    )
    rows: list[dict[str, Any]] = []
    for row in resp.data or []:
        pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if not pl.get("slack_ma_posted_at"):
            continue
        if pl.get("gmail_read_at") and not pl.get("gmail_read_pending"):
            continue
        rows.append(row)
        if len(rows) >= limit:
            break
    return _mark_rows(sb, rows, dry_run=dry_run, label="slack_ma_digest")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=80)
    ap.add_argument(
        "--cleanup-re-pending",
        action="store_true",
        help="pending の物件紹介メールを skipped＋既読（KURASHIFT 担当分・パートナー除外）",
    )
    ap.add_argument(
        "--rescue-partner",
        action="store_true",
        help="general に紛れたパートナー差出を lane=partner へ戻す",
    )
    args = ap.parse_args(argv)

    out: dict[str, Any] = {}
    if args.rescue_partner or args.cleanup_re_pending:
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_night_triage_general import (  # type: ignore
            rescue_partner_misfiled_in_general,
            skip_pending_kurashift_property_triage,
        )

        sb = sb_client()
        if args.rescue_partner or args.cleanup_re_pending:
            out["rescue_partner"] = rescue_partner_misfiled_in_general(
                sb, dry_run=args.dry_run
            )
            print(
                "📎 rescue_partner:",
                json.dumps(out["rescue_partner"], ensure_ascii=False),
            )
        if args.cleanup_re_pending:
            out["cleanup_re"] = skip_pending_kurashift_property_triage(
                sb,
                mark_gmail_read=False,  # 物件は KURASHIFT 取込時に既読
                dry_run=args.dry_run,
            )
            print(
                "📎 cleanup_re_pending:",
                json.dumps(out["cleanup_re"], ensure_ascii=False),
            )

    out["catchup"] = catchup_closed(dry_run=args.dry_run, limit=args.limit)
    print("📎 triage_gmail_read_catchup:", json.dumps(out["catchup"], ensure_ascii=False))
    out["slack_ma"] = catchup_slack_ma_digest(dry_run=args.dry_run, limit=min(40, args.limit))
    print(
        "📎 triage_gmail_read_slack_ma:",
        json.dumps(out["slack_ma"], ensure_ascii=False),
    )
    fails = int(out["catchup"].get("fail", 0) or 0) + int(
        out["slack_ma"].get("fail", 0) or 0
    )
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
