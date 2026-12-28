#!/usr/bin/env python3
"""
Jarvis: Cloud Agent / CI 向け Gmail 送信（対外送信前確認必須）

理想フロー:
  1) --preview で件名・宛先・本文を出す（チャットでユーザー確認）
  2) ユーザー OK 後にだけ --i-confirm-send で実送信
  3) 失敗・未配線時は Mac の yoritoori_send.py へフォールバック

  # triage 下書きのプレビュー（Supabase）
  python scripts/jarvis_cloud_gmail_send.py --from-triage ID --preview

  # 確認後の送信
  python scripts/jarvis_cloud_gmail_send.py --from-triage ID --i-confirm-send

返信の下書き（2026-12-20・100室こんぶ用）:
  # 元メールのスレッドに返信の下書きを作る（送らない）。差出人は元メールの宛先のアカウント
  python scripts/jarvis_cloud_gmail_send.py --account estate \
      --reply-to-message <Gmail message id か Message-ID> --body-file 本文.txt --draft
  python scripts/jarvis_cloud_gmail_send.py --account m19m \
      --reply-search 'from:相手 subject:件名 newer_than:7d' --body-file 本文.txt --draft
  # 松野さんの1通ごとの了承後に、その下書きをそのまま送る（--i-confirm-send 無しは中身を出すだけ）
  python scripts/jarvis_cloud_gmail_send.py --account estate --send-draft <draft id> --i-confirm-send
  件名は Re: を自動で付け、threadId・In-Reply-To・References を付けてスレッドに入れる。
  --dry-run は Gmail に書かず、組み立てた中身だけ出す（元メールの読み取りはする）。

認証（優先順）:
  --account estate|m19m を付けた時はそのアカウントの token だけを使う（無ければ止まる）。
  GMAIL_CREDENTIALS_B64 + GMAIL_ESTATE_TOKEN_B64 または GMAIL_M19M_TOKEN_B64
  なければ 215 マニュアルの credentials.json + token_estate.json / token_m19m.json

※ 対外送信は **確認後のみ**（Vercel パートナー画面の確認モーダル、または本スクリプトの `--i-confirm-send`）。admin token では送らない（対外 From は estate/m19m）。
送信後は triage status=`sent`。OneDrive 追記は `jarvis_triage_yoritoori_catchup.py`。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr, getaddresses
from pathlib import Path
from typing import Any

from jarvis_mail_archive import apply_archive_bcc, assert_archive_bcc

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
CRED_DIR = REPO / ".credentials"
# Orca の作業ツリーには token が無いので、Mac の本体 checkout の置き場も見る
MANUAL_FALLBACK = Path.home() / "git-repos" / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"

ACCOUNTS = {
    "estate": ("GMAIL_ESTATE_TOKEN_B64", "token_estate.json"),
    "m19m": ("GMAIL_M19M_TOKEN_B64", "token_m19m.json"),
}
# admin（会社の箱）の token では送らない・下書きも作らない
ADMIN_DOMAIN = "@livingsupport-matsu.co.jp"


_BLOCKED_RECIPIENT_RE = re.compile(
    r"(^|[._+-])(no-?reply|noreplyto|do-?not-?reply)([._+@-]|$)|mailer-daemon|postmaster@|@(?:[a-z0-9-]+\.)*google\.com$",
    re.IGNORECASE,
)


def blocked_recipients(to: str) -> list[str]:
    """noreply／自動通知など送ってはいけない宛先（To 内の全アドレスを検査）。"""
    out: list[str] = []
    for part in re.split(r"[,;]", to or ""):
        m = re.search(r"<([^>]+)>", part)
        addr = (m.group(1) if m else part).strip().lower()
        if addr and _BLOCKED_RECIPIENT_RE.search(addr):
            out.append(addr)
    return out


def _b64_write(env_name: str, dest: Path) -> bool:
    raw = (os.environ.get(env_name) or "").strip()
    if not raw:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(base64.b64decode(raw))
    return True


def _manual_dirs() -> list[Path]:
    env = (os.environ.get("GMAIL_MANUAL_DIR") or "").strip()
    dirs = [Path(env)] if env else []
    dirs += [MANUAL, MANUAL_FALLBACK]
    return dirs


def materialize_account_creds(account: str) -> tuple[Path, Path]:
    """--account 指定時: そのアカウントの token だけを返す（他のアカウントへは落ちない）。"""
    env_tok, name = ACCOUNTS[account]
    cred_ci = CRED_DIR / "credentials.json"
    cred = cred_ci if _b64_write("GMAIL_CREDENTIALS_B64", cred_ci) else None
    tok_ci = CRED_DIR / name
    if cred and _b64_write(env_tok, tok_ci):
        return cred, tok_ci
    for d in _manual_dirs():
        tok = d / name
        c = cred or (d / "credentials.json")
        if tok.is_file() and c.is_file():
            return c, tok
    raise SystemExit(f"{account} の Gmail token がありません（{name}）。GMAIL_MANUAL_DIR か {env_tok} を用意してください。")


def materialize_creds() -> tuple[Path, Path]:
    """(credentials.json, token.json) を返す。"""
    cred = Path(os.environ.get("GMAIL_CREDENTIALS_PATH") or "")
    tok = Path(os.environ.get("GMAIL_SEND_TOKEN_PATH") or "")
    if cred.is_file() and tok.is_file():
        return cred, tok

    cred_ci = CRED_DIR / "credentials.json"
    # 対外 From: estate 優先、次に m19m
    for env_tok, name in (
        ("GMAIL_ESTATE_TOKEN_B64", "token_estate.json"),
        ("GMAIL_M19M_TOKEN_B64", "token_m19m.json"),
    ):
        if _b64_write("GMAIL_CREDENTIALS_B64", cred_ci) or (MANUAL / "credentials.json").is_file():
            if not cred_ci.is_file() and (MANUAL / "credentials.json").is_file():
                cred_ci = MANUAL / "credentials.json"
            tok_ci = CRED_DIR / name
            if _b64_write(env_tok, tok_ci):
                return cred_ci, tok_ci
            local = MANUAL / name
            if local.is_file():
                return (cred_ci if cred_ci.is_file() else MANUAL / "credentials.json"), local

    # ローカル既定
    for name in ("token_estate.json", "token_m19m.json", "token.json"):
        p = MANUAL / name
        if p.is_file() and (MANUAL / "credentials.json").is_file():
            return MANUAL / "credentials.json", p
    raise SystemExit(
        "Gmail 送信用 credentials/token がありません。"
        " GMAIL_CREDENTIALS_B64 + GMAIL_ESTATE_TOKEN_B64（推奨）を Secrets に、"
        "または Mac の token_estate.json を用意してください。"
    )


def build_service(cred_path: Path, token_path: Path):
    sys.path.insert(0, str(MANUAL))
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    from gmail_api_scopes import GMAIL_SCOPES_215 as SCOPES

    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            from jarvis_google_token_save import save_creds_keep_scopes
            save_creds_keep_scopes(token_path, creds)
        else:
            raise SystemExit(f"token 無効・再同意が必要: {token_path}")
    return build("gmail", "v1", credentials=creds)


def load_triage(item_id: str) -> dict[str, Any]:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    r = sb.table("triage_items").select("*").eq("id", item_id).limit(1).execute()
    rows = r.data or []
    if not rows:
        raise SystemExit(f"triage_items に id={item_id} がありません")
    return rows[0]


def check_sender(sender: str, account: str | None) -> None:
    """admin の token では送らない／指定アカウントと違う箱なら止める。"""
    addr = (sender or "").strip().lower()
    if not addr:
        raise SystemExit("送信元アカウントのアドレスが取れません（getProfile）。止めます。")
    if addr.endswith(ADMIN_DOMAIN):
        raise SystemExit("admin の token では送りません（対外 From は estate/m19m）。--account を見直してください。")
    if account == "m19m":
        want = (os.environ.get("JARVIS_M19M_ADDRESS") or "").strip().lower()
        if want and addr != want:
            raise SystemExit("--account m19m なのに token が別のアカウントです。token を見直してください。")


def _headers(msg: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (msg.get("payload") or {}).get("headers") or []:
        k = (h.get("name") or "").lower()
        if k and k not in out:
            out[k] = h.get("value") or ""
    return out


REPLY_HEADERS = ["Message-ID", "References", "In-Reply-To", "Subject", "From", "Reply-To", "To", "Cc", "Delivered-To"]


def _looks_like_rfc822_id(ref: str) -> bool:
    return "@" in ref or ref.startswith("<")


def find_reply_target(service, *, message_ref: str | None = None, search: str | None = None) -> dict[str, Any]:
    """返信先の元メール（metadata）を1件だけ返す。0件・2件以上は止める。"""
    users = service.users()
    if message_ref and not _looks_like_rfc822_id(message_ref):
        mid = message_ref.strip()
    else:
        q = f"rfc822msgid:{message_ref.strip().strip('<>')}" if message_ref else (search or "")
        res = users.messages().list(userId="me", q=q, maxResults=5, includeSpamTrash=False).execute()
        ids = [m["id"] for m in res.get("messages") or []]
        if not ids:
            raise SystemExit("返信先のメールが見つかりません（検索 0 件）。")
        if len(ids) > 1:
            raise SystemExit(f"返信先が {len(ids)} 件以上あります。1 件に絞れる検索式か message id を指定してください。")
        mid = ids[0]
    return users.messages().get(userId="me", id=mid, format="metadata", metadataHeaders=REPLY_HEADERS).execute()


def reply_subject(subject: str) -> str:
    s = (subject or "").strip()
    if re.match(r"^(re|ｒｅ)\s*[:：]", s, re.IGNORECASE):
        return s
    return f"Re: {s}" if s else "Re:"


def build_reply_fields(original: dict[str, Any], *, to_override: str = "") -> dict[str, str]:
    """元メール → 返信の to / subject / threadId / In-Reply-To / References。"""
    h = _headers(original)
    msg_id = (h.get("message-id") or "").strip()
    if not msg_id:
        raise SystemExit("元メールに Message-ID がありません。スレッドに入れられないので止めます。")
    refs = (h.get("references") or h.get("in-reply-to") or "").split()
    if msg_id not in refs:
        refs.append(msg_id)
    to = to_override or h.get("reply-to") or h.get("from") or ""
    if not to:
        raise SystemExit("元メールの差出人が取れません。--to で指定してください。")
    return {
        "to": to,
        "subject": reply_subject(h.get("subject") or ""),
        "thread_id": original.get("threadId") or "",
        "in_reply_to": msg_id,
        "references": " ".join(refs),
        "original_recipients": ", ".join(h.get(k, "") for k in ("to", "cc", "delivered-to") if h.get(k)),
    }


def addressed_to(recipients: str, sender: str) -> bool:
    addrs = {a.lower() for _, a in getaddresses([recipients or ""]) if a}
    return (sender or "").strip().lower() in addrs


def encode_addresses(to: str) -> str:
    """表示名に日本語があっても Gmail が受け取れる形に（名前だけ RFC 2047）。"""
    pairs = [(n, a) for n, a in getaddresses([to or ""]) if a]
    return ", ".join(formataddr((n, a), charset="utf-8") for n, a in pairs) if pairs else to


def build_raw(to: str, subject: str, body: str, *, in_reply_to: str = "", references: str = "", sender: str = "") -> str:
    msg = MIMEText(body, _charset="utf-8")
    msg["to"] = encode_addresses(to)
    msg["subject"] = Header(subject, "utf-8") if not subject.isascii() else subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    apply_archive_bcc(msg, sender) if next((a.lower() for _, a in getaddresses([sender]) if a), "") == "matsuno.estate@gmail.com" else False
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def draft_link(sender: str, message_id: str) -> str:
    return f"https://mail.google.com/mail/u/{sender}/#drafts?compose={message_id}"


def create_reply_draft(
    service,
    *,
    sender: str,
    to: str,
    subject: str,
    body: str,
    thread_id: str,
    in_reply_to: str,
    references: str,
    dry_run: bool,
) -> dict[str, Any]:
    blocked = blocked_recipients(to)
    if blocked:
        raise SystemExit(f"送信禁止宛先です（noreply／自動通知）。下書きも作りません: {blocked[0]}")
    raw = build_raw(to, subject, body, in_reply_to=in_reply_to, references=references, sender=sender)
    message: dict[str, Any] = {"raw": raw}
    if thread_id:
        message["threadId"] = thread_id
    if dry_run:
        return {"dry_run": True, "to": to, "subject": subject, "threadId": thread_id, "In-Reply-To": in_reply_to}
    d = service.users().drafts().create(userId="me", body={"message": message}).execute()
    m = d.get("message") or {}
    return {
        "draft_id": d.get("id"),
        "message_id": m.get("id"),
        "threadId": m.get("threadId") or thread_id,
        "to": to,
        "subject": subject,
        "open": draft_link(sender, m.get("id") or ""),
    }


def send_existing_draft(service, *, draft_id: str, sender: str, confirm: bool, dry_run: bool) -> dict[str, Any]:
    """下書きをそのまま送る。confirm が無ければ中身を出すだけ。"""
    d = service.users().drafts().get(userId="me", id=draft_id, format="full").execute()
    m = d.get("message") or {}
    h = _headers(m)
    to = h.get("to") or ""
    if not to:
        raise SystemExit("下書きに宛先がありません。")
    blocked = blocked_recipients(", ".join(x for x in (to, h.get("cc", ""), h.get("bcc", "")) if x))
    if blocked:
        raise SystemExit(f"送信禁止宛先です（noreply／自動通知）: {blocked[0]}")
    from email.message import Message
    headers = Message()
    for name in ("to", "cc", "bcc"):
        if h.get(name):
            headers[name] = h[name]
    try:
        assert_archive_bcc(headers, sender) if next((a.lower() for _, a in getaddresses([sender]) if a), "") == "matsuno.estate@gmail.com" else None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    info = {"draft_id": draft_id, "to": to, "subject": h.get("subject") or "", "threadId": m.get("threadId") or ""}
    print(
        "===== 下書きの送信プレビュー（まだ送っていません）=====\n"
        f"From: {sender}\nTo: {to}\nSubject: {info['subject']}\nthreadId: {info['threadId'] or '（新規）'}\n"
        f"Cc: {h.get('cc', '')}\n"
        f"Bcc: {h.get('bcc', '')}\n"
        f"snippet: {m.get('snippet') or ''}\n"
        f"開く: {draft_link(sender, m.get('id') or '')}\n"
        "===== ここまで =====\n"
    )
    if not confirm or dry_run:
        print("# mode: preview（未送信）。松野さんの了承後に --i-confirm-send を付けて再実行。", file=sys.stderr)
        return {"sent": False, **info}
    sent = service.users().drafts().send(userId="me", body={"id": draft_id}).execute()
    return {"sent": True, "id": sent.get("id"), **info, "threadId": sent.get("threadId") or info["threadId"]}


def preview_block(to: str, subject: str, body: str, *, sender: str, thread: str) -> str:
    from email import message_from_bytes
    bcc = message_from_bytes(base64.urlsafe_b64decode(build_raw(to, subject, body, sender=sender))).get("Bcc", "")
    return (
        "===== 送信プレビュー（まだ送っていません）=====\n"
        f"From: {sender}\n"
        f"To: {to}\n"
        f"Bcc: {bcc}\n"
        f"Subject: {subject}\n"
        f"threadId: {thread or '（新規）'}\n"
        "----- 本文 -----\n"
        f"{body}\n"
        "===== ここまで =====\n"
        "ユーザー承認後: 同じ引数に --i-confirm-send を付けて再実行。\n"
    )


def send_mail(
    service,
    *,
    to: str,
    subject: str,
    body: str,
    thread_id: str | None,
    dry_run: bool,
    sender: str = "",
) -> dict[str, Any]:
    blocked = blocked_recipients(to)
    if blocked:
        raise SystemExit(f"送信禁止宛先です（noreply／自動通知）。needs_review として人が確認してください: {blocked[0]}")
    sender = sender or service.users().getProfile(userId="me").execute().get("emailAddress", "")
    payload: dict[str, Any] = {"raw": build_raw(to, subject, body, sender=sender)}
    if thread_id:
        payload["threadId"] = thread_id
    if dry_run:
        return {"dry_run": True, "to": to, "subject": subject, "threadId": thread_id}
    sent = service.users().messages().send(userId="me", body=payload).execute()
    return {"id": sent.get("id"), "threadId": sent.get("threadId"), "to": to, "subject": subject}


def open_service(account: str | None):
    """(service, 送信元アドレス)。admin の token ならここで止める。"""
    cred_path, token_path = materialize_account_creds(account) if account else materialize_creds()
    service = build_service(cred_path, token_path)
    sender = service.users().getProfile(userId="me").execute().get("emailAddress") or ""
    check_sender(sender, account)
    return service, sender


def run_reply_draft(args) -> int:
    body = args.body_file.read_text(encoding="utf-8")
    if not body.strip():
        raise SystemExit("本文が空です。")
    service, sender = open_service(args.account)
    original = find_reply_target(service, message_ref=args.reply_to_message, search=args.reply_search)
    f = build_reply_fields(original, to_override=args.to)
    if f["original_recipients"] and not addressed_to(f["original_recipients"], sender):
        print(
            f"# 注意: 元メールの宛先に {sender} が見当たりません。差出人は元メールの宛先のアカウントにしてください。",
            file=sys.stderr,
        )
    print(preview_block(f["to"], f["subject"], body, sender=sender, thread=f["thread_id"]).replace(
        "ユーザー承認後: 同じ引数に --i-confirm-send を付けて再実行。\n",
        f"In-Reply-To: {f['in_reply_to']}\n下書きを作るだけ。送るのは松野さんの了承後に --send-draft <draft id> --i-confirm-send。\n",
    ))
    result = create_reply_draft(
        service,
        sender=sender,
        to=f["to"],
        subject=f["subject"],
        body=body,
        thread_id=f["thread_id"],
        in_reply_to=f["in_reply_to"],
        references=f["references"],
        dry_run=bool(args.dry_run),
    )
    print(json.dumps({"ok": True, "account": args.account, **result}, ensure_ascii=False))
    print("# draft only（未送信）" if not args.dry_run else "# dry-run（下書きも作っていません）", file=sys.stderr)
    return 0


def run_send_draft(args) -> int:
    service, sender = open_service(args.account)
    confirm = bool(args.i_confirm_send) and not args.preview
    result = send_existing_draft(
        service, draft_id=args.send_draft, sender=sender, confirm=confirm, dry_run=bool(args.dry_run)
    )
    print(json.dumps({"ok": True, "account": args.account, **result}, ensure_ascii=False))
    if result.get("sent"):
        print("# sent", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cloud 向け Gmail 送信（確認必須）")
    ap.add_argument("--from-triage", metavar="ID", help="triage_items.id")
    ap.add_argument("--to", default="", help="宛先（triage 以外・明示）")
    ap.add_argument("--subject", default="", help="件名（triage 以外）")
    ap.add_argument("--body-file", type=Path, help="本文ファイル（triage 以外）")
    ap.add_argument("--preview", action="store_true", help="プレビューのみ（既定動作に近い）")
    ap.add_argument(
        "--i-confirm-send",
        action="store_true",
        help="ユーザーがチャットで承認したあとの実送信",
    )
    ap.add_argument("--dry-run", action="store_true", help="API まで行かず組み立てのみ")
    ap.add_argument("--account", choices=sorted(ACCOUNTS), help="差出人アカウント（元メールの宛先のアカウント）")
    ap.add_argument("--reply-to-message", metavar="ID", help="返信先: Gmail message id か rfc822 Message-ID")
    ap.add_argument("--reply-search", metavar="Q", help="返信先: 1 件に絞れる Gmail 検索式")
    ap.add_argument("--draft", action="store_true", help="返信の下書きだけ作る（送らない）")
    ap.add_argument("--send-draft", metavar="DRAFT_ID", help="了承済みの下書きをそのまま送る（--i-confirm-send 必須）")
    args = ap.parse_args(argv)

    if args.i_confirm_send and args.preview:
        ap.error("--preview と --i-confirm-send は同時指定できません")

    is_reply = bool(args.reply_to_message or args.reply_search)
    if args.reply_to_message and args.reply_search:
        ap.error("--reply-to-message と --reply-search はどちらか一つ")
    if args.send_draft:
        if is_reply or args.draft or args.from_triage:
            ap.error("--send-draft は単独で使います（--account と --i-confirm-send だけ）")
        if not args.account:
            ap.error("--send-draft には --account が必要です")
        return run_send_draft(args)
    if is_reply or args.draft:
        if not (is_reply and args.draft):
            ap.error("返信は --draft で下書きを作り、了承後に --send-draft で送ります（--reply-* と --draft を一緒に）")
        if args.from_triage:
            ap.error("--from-triage と --reply-* は同時に使えません")
        if not args.account:
            ap.error("返信の下書きには --account estate|m19m が必要です（元メールの宛先のアカウント）")
        if not args.body_file:
            ap.error("返信の下書きには --body-file が必要です")
        if args.i_confirm_send:
            ap.error("--draft は送りません。送るのは了承後に --send-draft <id> --i-confirm-send")
        return run_reply_draft(args)

    if not args.from_triage and not (args.to and args.subject and args.body_file):
        ap.error("--from-triage か (--to + --subject + --body-file) が必要です")

    do_send = bool(args.i_confirm_send) and not args.dry_run and not args.preview

    to = args.to
    subject = args.subject
    body = ""
    thread_id = ""
    if args.from_triage:
        it = load_triage(args.from_triage)
        body = (it.get("draft_text") or "").strip()
        if not body:
            raise SystemExit("draft_text が空です。先に下書きを埋めてください。")
        subject = subject or (it.get("subject") or "")
        if subject and not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        to = to or (it.get("from_email") or "").strip()
        thread_id = (it.get("gmail_thread_id") or "").strip()
        if not to:
            raise SystemExit("宛先 from_email が空です。--to で指定してください。")
    else:
        body = args.body_file.read_text(encoding="utf-8")
        subject = subject or "（件名なし）"

    service, sender = open_service(args.account)

    print(preview_block(to, subject, body, sender=sender, thread=thread_id))
    if not do_send:
        print("# mode: preview/dry-run（未送信）", file=sys.stderr)
        if args.dry_run:
            print(json.dumps(send_mail(service, to=to, subject=subject, body=body, thread_id=thread_id or None, dry_run=True, sender=sender), ensure_ascii=False))
        return 0

    result = send_mail(
        service,
        to=to,
        subject=subject,
        body=body,
        thread_id=thread_id or None,
        dry_run=False,
        sender=sender,
    )
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    print("# sent", file=sys.stderr)
    if args.from_triage:
        try:
            from supabase import create_client

            url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
            key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
            if url and key:
                sb = create_client(url, key)
                it = load_triage(args.from_triage)
                payload = dict(it.get("payload") or {}) if isinstance(it.get("payload"), dict) else {}
                from datetime import datetime, timezone

                payload["sent_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
                payload["gmail_sent_id"] = result.get("id")
                payload["yoritoori_appended"] = False
                sb.table("triage_items").update(
                    {
                        "status": "sent",
                        "draft_text": body,
                        "payload": payload,
                        "updated_at": payload["sent_at"],
                    }
                ).eq("id", args.from_triage).execute()
                print("# triage status=sent", file=sys.stderr)
        except Exception as e:
            print(f"# triage status update skipped: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
