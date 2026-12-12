#!/usr/bin/env python3
"""
Jarvis: GHA / クラウド向け Gmail（admin）差分トリアージ → Supabase triage_items

Mac の OneDrive 取込に依存せず、admin INBOX の未返信候補を upsert する。
パートナー MD 全文・CHRLINE は対象外（Mac 残）。

  # ローカル dry-run
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python scripts/jarvis_gha_gmail_triage.py --dry-run --limit 5

  # 本番 push
  python scripts/jarvis_gha_gmail_triage.py --push --limit 20

GHA では GMAIL_CREDENTIALS_B64 / GMAIL_ADMIN_TOKEN_B64 をファイルに展開してから実行。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
CONTACT = (
    Path.home()
    / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    / "C2_ルーティン作業/26_パートナー社への相談/000_共通/連絡先一覧.yaml"
)
# CI: checkout 内の連絡先コピーがあれば使う
CONTACT_CI = (
    REPO
    / "215_kamiooya/C1_cursor/1b_Cursorマニュアル/連絡先一覧.snapshot.yaml"
)


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def resolve_contact() -> Path:
    if CONTACT.is_file():
        return CONTACT
    if CONTACT_CI.is_file():
        return CONTACT_CI
    # 最小フォールバック（パートナー除外なしで動くが推奨しない）
    return CONTACT


def maybe_gemini_draft(subject: str, body: str, from_email: str) -> str | None:
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        return None
    try:
        import urllib.request

        model = os.environ.get("GEMINI_MODEL") or "gemini-flash-latest"
        prompt = (
            "あなたは秘書です。次のメールに対する短い日本語の返信下書きを1通だけ書いてください。"
            "挨拶と要点、次のアクション提案まで。署名は不要。\n\n"
            f"From: {from_email}\nSubject: {subject}\n\n{body[:2500]}"
        )
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={key}"
        )
        payload = json.dumps(
            {"contents": [{"parts": [{"text": prompt}]}]}
        ).encode()
        req = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        parts = (
            data.get("candidates")
            or [{}]
        )[0].get("content", {}).get("parts") or []
        text = "".join(p.get("text") or "" for p in parts).strip()
        return text or None
    except Exception as e:
        print(f"# gemini draft skipped: {e}", file=sys.stderr)
        return None


def _mail_payload(
    c: dict[str, Any],
    body_full: str,
    kind: str,
    *,
    allow_gemini: bool = False,
) -> dict[str, Any]:
    pl: dict[str, Any] = {
        "source": "gha_gmail_triage",
        "message_id_header": c.get("message_id_header"),
        "ingest_kind": kind,
        "list_unsubscribe": bool(c.get("list_unsubscribe")),
    }
    # 判断デスクで「自分が送った1つ前のメール」を見せる
    from jarvis_thread_context import compact_context

    ctx = compact_context(c.get("context"), body_full)
    if ctx:
        pl["thread_context"] = ctx
    # 英語和訳は Gemini 課金のため既定オフ（課金削減 2026-09）
    if not allow_gemini:
        return pl
    from jarvis_mail_language import looks_english, translate_mail_en

    subj = c.get("subject") or ""
    if looks_english(body_full) or looks_english(subj):
        tr = translate_mail_en(subject=subj, body=body_full)
        if tr.get("body_ja"):
            pl["body_ja"] = tr["body_ja"]
        if tr.get("subject_ja"):
            pl["subject_ja"] = tr["subject_ja"]
        if tr:
            pl["body_ja_at"] = now_iso()
    return pl


def _with_must_see(pl: dict[str, Any], kind: str, subject: str) -> dict[str, Any]:
    """見逃し防止（支払い未確認・期限つき周知・漏えい）で mail に上がった行に印を付ける。

    支払い・漏えいの通知は要注意（needs_review の印＋注意文）。送信元が本物かは人が確かめる。
    """
    if kind != "mail":
        return pl
    from jarvis_night_triage_general import MUST_SEE_CAUTION, must_see_reason

    why = must_see_reason(subject)
    if why:
        pl["must_see"] = why
        if why in MUST_SEE_CAUTION:
            pl["needs_review"] = True
            pl["caution"] = MUST_SEE_CAUTION[why]
    return pl


def candidates_to_rows(
    cands: list[dict[str, Any]],
    *,
    allow_gemini: bool = False,
) -> list[dict[str, Any]]:
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_kurashift_re_inquiry_channel import is_self_email
    from jarvis_night_triage_general import classify_general_kind

    rows = []
    for c in cands:
        if is_self_email(c.get("from_email") or ""):
            continue
        # 下書きは既定オフ（課金削減）。明示 --allow-gemini 時のみ。
        draft = None
        if allow_gemini:
            draft = maybe_gemini_draft(
                c.get("subject") or "",
                c.get("body") or "",
                c.get("from_email") or "",
            )
        # カード上の「要約」にはしない。全文は original_body。短いメモのみ。
        body_full = c.get("body") or ""
        summary = f"（本文 {len(body_full)} 文字・全文はカード内）" if body_full else ""
        kind = c.get("kind") or classify_general_kind(
            c.get("subject") or "",
            body_full,
            c.get("from_email") or "",
            list_unsubscribe=bool(c.get("list_unsubscribe")),
            replied_before=c.get("replied_before", True) is not False,
        )
        # 宛先が m19m（admin へ転送で届いた物）は account=m19m。人の連絡（学校・塾・家族）は mail に上げる
        from jarvis_mail_account import row_fields

        account, kind, mailbox = row_fields(
            str(c.get("to_account") or "admin"), kind, c.get("from_email") or "", c.get("subject") or ""
        )
        priority = "high" if kind == "mail" else "low"
        if c.get("priority") in ("high", "med", "low"):
            # candidate 側の明示を優先（mail=high / skim=low）
            if kind == "mail":
                priority = "high"
            elif kind == "skim":
                priority = "low"
        rows.append(
            {
                "id": f"gha-{c['id']}",
                "lane": "general",
                "kind": kind,
                "status": "pending",
                "partner": c.get("partner") or c.get("partner_name"),
                "folder": c.get("folder") or None,
                "subject": c.get("subject"),
                "received_at": c.get("received_at"),
                "summary": summary or None,
                "draft_text": draft if kind == "mail" else None,
                "original_body": (c.get("body") or "")[:8000] or None,
                "priority": priority,
                "channel": c.get("channel") or "gmail",
                "account": account,
                "gmail_thread_id": c.get("gmail_thread_id"),
                "gmail_message_id": c.get("gmail_message_id"),
                "from_email": c.get("from_email"),
                "payload": _with_must_see(
                    {**_mail_payload(c, body_full, kind, allow_gemini=allow_gemini), "mailbox_account": mailbox},
                    kind,
                    c.get("subject") or "",
                ),
                "updated_at": now_iso(),
            }
        )
    return rows


def protected_status_by_id(sb, ids: list[str], protected: set[str], chunk: int = 80) -> dict[str, str]:
    """id → status（閉じた状態のものだけ）。id で引くので行数上限（既定 1000）に掛からない。"""
    out: dict[str, str] = {}
    uniq = sorted({i for i in ids if i})
    for i in range(0, len(uniq), chunk):
        r = (
            sb.table("triage_items")
            .select("id,status")
            .in_("id", uniq[i : i + chunk])
            .in_("status", sorted(protected))
            .execute()
        )
        for row in r.data or []:
            out[str(row.get("id"))] = str(row.get("status"))
    return out


def existing_keys(sb, rows: list[dict[str, Any]], chunk: int = 80) -> tuple[set[str], set[str]]:
    """もう triage_items にある id と gmail_message_id（日中便の「新着だけ」判定用）。

    Mac の night triage は gha- の付かない id で同じメールを入れるので、message_id でも見る。
    """
    ids = sorted({str(r.get("id") or "") for r in rows if r.get("id")})
    gids = sorted({str(r.get("gmail_message_id") or "") for r in rows if r.get("gmail_message_id")})
    have_ids: set[str] = set()
    have_gids: set[str] = set()
    for i in range(0, len(ids), chunk):
        r = sb.table("triage_items").select("id").in_("id", ids[i : i + chunk]).execute()
        have_ids.update(str(x.get("id")) for x in (r.data or []))
    for i in range(0, len(gids), chunk):
        r = (
            sb.table("triage_items")
            .select("gmail_message_id")
            .in_("gmail_message_id", gids[i : i + chunk])
            .execute()
        )
        have_gids.update(str(x.get("gmail_message_id")) for x in (r.data or []))
    return have_ids, have_gids


def only_new_rows(rows: list[dict[str, Any]], have_ids: set[str], have_gids: set[str]) -> list[dict[str, Any]]:
    """まだ入っていない行だけ。既存行を上書きすると payload（Slack 投稿済みの印など）が消えるため。"""
    out = []
    for r in rows:
        if str(r.get("id") or "") in have_ids:
            continue
        gid = str(r.get("gmail_message_id") or "")
        if gid and gid in have_gids:
            continue
        out.append(r)
    return out


def push_rows(rows: list[dict[str, Any]]) -> int:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    # Web で閉じた行は pending に戻さない
    PROTECTED = {"sent", "skipped", "snoozed", "done", "todoist"}
    remote_map: dict[str, str] = {}
    try:
        # 送る id だけ引く（status で全件引くと 1000 行で切れ、閉じた行が pending に戻る）
        remote_map = protected_status_by_id(sb, [str(x.get("id") or "") for x in rows], PROTECTED)
    except Exception as e:
        print(f"# protected merge skipped: {e}", file=sys.stderr)
    for row in rows:
        rid = row["id"]
        if rid in remote_map and row.get("status") == "pending":
            row["status"] = remote_map[rid]
    n = 0
    for i in range(0, len(rows), 40):
        chunk = rows[i : i + 40]
        sb.table("triage_items").upsert(chunk, on_conflict="id").execute()
        n += len(chunk)
    meta = now_iso()
    sb.table("sync_meta").upsert(
        [
            {"key": "gha_triage_pushed_at", "value": meta, "updated_at": meta},
            {"key": "triage_source", "value": "gha", "updated_at": meta},
        ],
        on_conflict="key",
    ).execute()
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--lookback-days", type=int, default=7)
    ap.add_argument(
        "--allow-gemini",
        action="store_true",
        help="下書き・英語和訳に Gemini を使う（非推奨・課金）",
    )
    # 317 日中便（2026-11-15）: 05:00 本便のあとに届いたメールを昼・夜の 116 カードへ載せる
    ap.add_argument(
        "--new-only",
        action="store_true",
        help="まだ triage_items に無い行だけ入れる（既存行・閉じた行には触らない）。日中便用",
    )
    ap.add_argument(
        "--no-mark-read",
        action="store_true",
        help="取込時に Gmail を既読にしない（日中便。既読は 116 のカード投稿時）",
    )
    ap.add_argument(
        "--no-digest",
        action="store_true",
        help="その他メールのダイジェスト再作成をしない（日中便。05:00 本便で作る）",
    )
    args = ap.parse_args(argv)
    allow_gemini = bool(args.allow_gemini) and not (
        (os.environ.get("JARVIS_TRIAGE_NO_GEMINI") or "1").strip().lower()
        in ("1", "true", "yes", "on")
    )

    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_night_triage_general import find_general_unreplied

    contact = resolve_contact()
    print(
        f"# contact={contact} exists={contact.is_file()} "
        f"gemini={'on' if allow_gemini else 'off'}",
        file=sys.stderr,
    )
    cands = find_general_unreplied(
        contact_yaml=contact,
        lookback_days=args.lookback_days,
        max_threads=args.limit,
    )
    print(f"# candidates={len(cands)}", file=sys.stderr)
    rows = candidates_to_rows(cands[: args.limit], allow_gemini=allow_gemini)
    for r in rows[:5]:
        print(
            f"  - {r['received_at']} {r.get('from_email')} | {r.get('subject')}",
            file=sys.stderr,
        )
    if args.new_only and rows:
        from supabase import create_client

        sb_new = create_client(
            (os.environ.get("JARVIS_SUPABASE_URL") or "").strip(),
            (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip(),
        )
        have_ids, have_gids = existing_keys(sb_new, rows)
        before = len(rows)
        rows = only_new_rows(rows, have_ids, have_gids)
        print(f"# new-only: {before} → {len(rows)}（既存 {before - len(rows)} 件は触らない）", file=sys.stderr)
    if args.dry_run or not args.push:
        print(json.dumps({"count": len(rows), "dry_run": True, "new_only": bool(args.new_only)}, ensure_ascii=False))
        return 0
    if args.new_only and not rows:
        print(json.dumps({"upserted": 0, "source": "gha", "new_only": True}, ensure_ascii=False))
        return 0
    n = push_rows(rows)
    # 取込時点で既読（Dashboard で閉じるまで未読のままにしない）。日中便は付けない
    try:
        if args.no_mark_read:
            raise RuntimeError("--no-mark-read")
        from jarvis_night_triage_general import mark_gmail_read_for_items

        mr = mark_gmail_read_for_items(rows, dry_run=False)
        print(
            f"# gmail read-on-ingest: ok={mr.get('ok')} fail={mr.get('fail')} skip={mr.get('skip')}",
            file=sys.stderr,
        )
    except Exception as e:
        print(f"# gmail read-on-ingest skipped: {e}", file=sys.stderr)
    # 既存 pending の物件紹介を KURASHIFT 担当として除外（要確認から外す）
    try:
        from supabase import create_client
        from jarvis_night_triage_general import skip_pending_kurashift_property_triage

        url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
        key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if url and key:
            # Dashboard から外すだけ。既読は KURASHIFT 取込時（ここでは付けない）
            cleaned = skip_pending_kurashift_property_triage(
                create_client(url, key),
                mark_gmail_read=False,
                dry_run=False,
            )
            print(
                f"# cleanup_re_pending matched={cleaned.get('matched')} "
                f"read_ok={cleaned.get('gmail_read_ok')}",
                file=sys.stderr,
            )
    except Exception as e:
        print(f"# cleanup_re_pending skipped: {e}", file=sys.stderr)
    # ダイジェスト更新（LLM 既定オフ・課金削減）。日中便は作らない
    try:
        if args.no_digest:
            raise RuntimeError("--no-digest")
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_other_mail_digest import build_and_maybe_push

        build_and_maybe_push(do_push=True, use_llm=allow_gemini, reclassify=True)
    except Exception as e:
        print(f"# other_mail_digest skipped: {e}", file=sys.stderr)
    print(json.dumps({"upserted": n, "source": "gha", "gemini": allow_gemini}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
