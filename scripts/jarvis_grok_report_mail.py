#!/usr/bin/env python3
"""Grok 調査レポート → 松野エステイト Gmail へ送信（承認不要・内部パイプライン）。

何をする物か:
  Grok の物件調査レポート（Markdown）を、Gmail API で estate の受信箱へ 1 通送る。
  受け取ったメールは jarvis_kurashift_property_mail_match.py --grok-only が取り込む。
  本文に「source: grok_bot」が無ければ、取込の目印になる見出しを先頭に足す。
  件名は [Grok調査] で始める（--subject を省くと本文の「- 所在: …」から作る）。AI は呼ばない。

使い方（リポの checkout で。Google API の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_report_mail.py --check                    # 設定と token の確認
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_report_mail.py --file report.md --preview # 送らず中身を見る
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_report_mail.py --file report.md --send    # ★実送信
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_report_mail.py --text "$(pbpaste)" --subject '[Grok調査] 岡崎 〇〇' --send

  --file／--text     本文。両方あれば --file を使う
  --to               宛先をその回だけ変える（省略時は下の設定）
  --from-account     送信元の token。m19m（既定）か estate
  --check            設定と token のファイルだけを見る（送らない・Gmail へつながない・何も書かない）
  --preview／--dry-run  送らずに宛先・件名・本文の先頭を出す（Gmail へつながない）。どれも付けない時も同じ
  組み合わせ: --dry-run は --send より強い（送らない）。--preview と --send を両方付けると送る。
  松野エステイト宛は対外ではないため --i-confirm-send は不要。

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  GMAIL_ESTATE_EMAIL  既定の宛先。環境変数 → .env.jarvis_private の順に読む（読み方は jarvis_personal_config.py）。
                      未設定で --to も無ければ、Gmail へつなぐ前に終了コード 2 で止まる（別の宛先へは送らない）
  控えの BCC は、estate から送る時だけ共通の決まり（jarvis_mail_archive.py）で付く。

秘密の読み方:
  Gmail の token は 215 のマニュアルフォルダの token_m19m.json（無ければ token.json）／token_estate.json。
  公開リポに入れない。期限切れなら送信時に更新して書き戻す。token の中身は表示しない。
  標準出力には宛先・件名・本文の先頭が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Gmail API だけなので、launchd・SSH・画面ロック中でも動く（selenium_env は共用の Python 環境の名前で、
  Selenium は使わず、--headless の指定も要らない）。token の再認可だけは本人の画面での同意が要り、
  このスクリプトはしない（案内: jarvis_gmail_token_health.py）。

終了コード:
  0 送信・プレビュー・確認ができた／1 本文が無い・token が無い・送信の失敗・--check で不足あり／
  2 宛先が未設定・引数の誤り
  送信・プレビューの結果は、標準出力の「GROK_MAIL_RESULT:」の行に JSON で出る。

呼び出し元: jarvis_kurashift_grok_e2e_runner.py・jarvis_kurashift_rosenka_hazard_markdown.py（どちらも --send）。
テスト: scripts/tests/test_jarvis_grok_report_mail.py（ネット・画面・本物の token なし）
レポートの形式の正本: config/grok_property_report_format.md

使用アカウント: m19m または estate / Gmail API
"""
from __future__ import annotations

from jarvis_mail_archive import apply_archive_bcc
from jarvis_personal_config import personal_value

import argparse
import base64
import json
import os
import re
import sys
from datetime import datetime, timezone
from email.mime.text import MIMEText
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
TO_ENV = "GMAIL_ESTATE_EMAIL"
GROK_PREFIX = "[Grok調査]"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def estate_to() -> str:
    """Grok パイプラインの正本は松野エステイト Gmail（PERSONAL_EMAIL とは別）。"""
    return personal_value(TO_ENV).strip()


def token_path(from_account: str) -> Path:
    token = "token_estate.json" if from_account == "estate" else "token_m19m.json"
    path = MANUAL / token
    if not path.is_file() and from_account == "m19m":
        path = MANUAL / "token.json"
    return path


def check(from_account: str, to_email: str) -> int:
    """設定と token のファイルだけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True
    if (to_email or estate_to()).strip():
        print("OK 宛先: 設定あり")
    else:
        ok = False
        print(f"NG 宛先: {TO_ENV} が未設定（.env.jarvis_private に書くか --to で渡す）")
    path = token_path(from_account)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        scopes = data.get("scopes") or []
        if not data.get("refresh_token"):
            ok = False
            print(f"NG token: {path.name} に refresh_token が無い（再認可が要る）")
        elif scopes and SEND_SCOPE not in scopes:
            ok = False
            print(f"NG token: {path.name} に送信の許可が無い（再認可が要る）")
        else:
            print(f"OK token: {path.name}（有効かどうかは送信時に分かる）")
    except FileNotFoundError:
        ok = False
        print(f"NG token: {path.name} が無い")
    except (OSError, ValueError, AttributeError):
        ok = False
        print(f"NG token: {path.name} を読めない")
    return 0 if ok else 1


def gmail_service(from_account: str):
    path = token_path(from_account)
    if not path.is_file():
        raise FileNotFoundError(f"token not found: {path}")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        from jarvis_google_token_save import save_creds_keep_scopes
        save_creds_keep_scopes(path, creds)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def ensure_grok_header(body: str, report_id: str | None) -> str:
    text = body.strip()
    if "source: grok_bot" in text:
        return text
    rid = report_id or datetime.now().strftime("%Y%m%d-%H%M")
    header = (
        "---\n"
        "source: grok_bot\n"
        "bot: 物件調査\n"
        f"report_id: {rid}\n"
        "---\n\n"
    )
    return header + text


def derive_subject(body: str, subject: str | None) -> str:
    if subject and subject.strip():
        subj = subject.strip()
        if not subj.startswith(GROK_PREFIX):
            subj = f"{GROK_PREFIX} {subj}"
        return subj[:180]
    loc = ""
    for line in body.splitlines():
        m = re.match(r"^\s*[-*]\s*所在\s*[:：]\s*(.+)$", line.strip())
        if m:
            loc = m.group(1).strip()[:40]
            break
    short = loc or "物件調査"
    return f"{GROK_PREFIX} {short}"[:180]


def send_report(
    *,
    body: str,
    subject: str | None,
    from_account: str,
    to_email: str,
    preview: bool,
    dry_run: bool,
) -> dict:
    body = ensure_grok_header(body, None)
    subj = derive_subject(body, subject)
    to_email = (to_email or estate_to()).strip()
    from_acct = (from_account or "m19m").strip().lower()
    print(f"使用アカウント: {from_acct} / Gmail API → {to_email}")

    result = {
        "ok": True,
        "to": to_email,
        "subject": subj,
        "from_account": from_acct,
        "body_chars": len(body),
        "preview": preview,
        "dry_run": dry_run,
    }

    if preview or dry_run:
        print("===== Grok レポート送信プレビュー =====")
        print(f"From: {from_acct}")
        print(f"To: {to_email}")
        print(f"Subject: {subj}")
        print("--- body (先頭800字) ---")
        print(body[:800])
        if len(body) > 800:
            print("…")
        print(f"GROK_MAIL_RESULT:{json.dumps(result, ensure_ascii=False)}")
        return result

    svc = gmail_service(from_acct)
    msg = MIMEText(body, _charset="utf-8")
    msg["to"] = to_email
    msg["subject"] = subj
    if from_acct == "estate":
        apply_archive_bcc(msg, svc.users().getProfile(userId="me").execute().get("emailAddress", ""))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    sent = svc.users().messages().send(userId="me", body={"raw": raw}).execute()
    result["gmail_id"] = sent.get("id")
    result["thread_id"] = sent.get("threadId")
    print(f"📎 grok_report_mail: sent id={result.get('gmail_id')} subject={subj[:60]}")
    print(f"GROK_MAIL_RESULT:{json.dumps(result, ensure_ascii=False)}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="", help="レポート本文（Markdown）")
    ap.add_argument("--text", default="", help="本文直指定")
    ap.add_argument("--subject", default="", help="件名（省略時は所在から推定）")
    ap.add_argument("--to", default="", help=f"宛先（省略時は設定 {TO_ENV}）")
    ap.add_argument(
        "--from-account",
        choices=["m19m", "estate"],
        default="m19m",
        help="送信 From（既定 m19m。TO は estate）",
    )
    ap.add_argument("--check", action="store_true", help="設定と token の確認だけ（送信・通信なし）")
    ap.add_argument("--preview", action="store_true", help="送信せずプレビュー")
    ap.add_argument("--dry-run", action="store_true", help="API 送信なし")
    ap.add_argument(
        "--send",
        action="store_true",
        help="即送信（松野エステイト宛・承認不要）",
    )
    args = ap.parse_args()

    if args.check:
        return check(args.from_account, args.to)

    body = args.text.strip()
    if args.file:
        path = Path(args.file).expanduser()
        if not path.is_file():
            raise SystemExit(f"file not found: {path}")
        body = path.read_text(encoding="utf-8")
    if not body:
        ap.print_help()
        raise SystemExit(" --file または --text が必要です")

    if not args.preview and not args.send and not args.dry_run:
        print("# --send または --preview を指定してください（estate 宛は承認不要）")
        args.preview = True

    if not (args.to or estate_to()).strip():
        print(f"宛先が未設定です: {TO_ENV} を .env.jarvis_private に書くか --to で渡してください", file=sys.stderr)
        return 2

    r = send_report(
        body=body,
        subject=args.subject or None,
        from_account=args.from_account,
        to_email=args.to,
        preview=args.preview and not args.send,
        dry_run=args.dry_run,
    )
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
