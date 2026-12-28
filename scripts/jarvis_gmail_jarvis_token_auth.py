#!/usr/bin/env python3
"""Jarvis 分身 Gmail の OAuth token を発行・更新し、読めるかまで確かめる。

何をする物か:
  分身アカウント（Todoist の通知メールを受ける Gmail）の token を作る。人が手で動かす道具で、定期実行はしない。
  token があれば期限切れだけ更新し、無い時と --force の時だけ Google の同意画面へ進む。
  新しく同意した token は、設定のアカウントの物だと確かめてから保存する（違えば保存しない）。
  メールの送信・変更・削除はしない。AI は呼ばない。
  付ける許可は 215 共通（gmail.readonly・modify・send）。ここで使うのは読取だけ。

入力（引数。どれも省略可）:
  --check            画面を開かず、ファイルも書かずに、今の token で読めるかだけ確かめる（期限切れはメモリ上だけで更新）
  --auth-console     ブラウザを自動で開かず、同意の URL を表示する（下の「画面」を参照）
  --force            今の token を使わず、同意からやり直す
  --login-hint MAIL  分身のメール（無ければ設定の JARVIS_TODOIST_EMAIL）
  --port N           同意の戻りを受けるこの機械のポート（既定 0＝空いている所）
  --timeout 秒       同意を待つ時間（既定 300）

設定（環境変数 → .env.jarvis_private の順。名前の一覧は config/personal.example.env）:
  JARVIS_TODOIST_EMAIL    分身のメール（必須。--login-hint でも可）
  GMAIL_TOKEN_JARVIS      token の場所（任意。既定 215 のマニュアルフォルダの token_jarvis.json）
                          読む側（jarvis_todoist_comment_inbox.py など）は既定の場所を見るので、変える時は両方そろえる
  GMAIL_CREDENTIALS_PATH  OAuth クライアントの credentials.json の場所（任意。既定 同じフォルダ）

秘密の扱い:
  token・credentials.json の中身と、ログインしたメールは表示しない。失敗は例外の種類だけを出す。
  token は本人だけが読める権限（0600）で保存する。どちらのファイルも公開リポに入れない。
  同意の URL には分身のメールが入る。ログやチャットへ貼らない。

出力・終了コード:
  0 読めた／1 設定不足・同意や更新や読取の失敗／2 アカウント違い（引数の誤りも 2）

画面（ブラウザ）:
  Selenium は使わない（起動例の selenium_env は共用の Python 環境の名前）。
  更新と --check は画面なしで動く。初回と --force は、Google の同意を本人が画面で押す必要があり、画面なしにはできない。
  --auth-console はブラウザの無い所から始めるための物。戻り先は動かしている機械の localhost なので、
  別の機械のブラウザで開く時は --port を決めて、ssh -L N:localhost:N でつなぐ。
  （コードを貼る以前の方式は Google が廃止し、google-auth-oauthlib 1.0 以降にも無い）

起動例:
  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_gmail_jarvis_token_auth.py --check
  ~/selenium_env/venv/bin/python scripts/jarvis_gmail_jarvis_token_auth.py
  ~/selenium_env/venv/bin/python scripts/jarvis_gmail_jarvis_token_auth.py --force --auth-console --port 8765

テスト: scripts/tests/test_jarvis_gmail_jarvis_token_auth.py（ネット・画面・本物の token なし）
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
sys.path.insert(0, str(MANUAL))
sys.path.insert(0, str(REPO / "scripts"))

from gmail_api_scopes import GMAIL_SCOPES_215  # noqa: E402
from jarvis_google_token_save import save_creds_keep_scopes  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402


class AuthError(Exception):
    """利用者に見せてよい文だけを持つ失敗。"""


def config_path(key: str, default: Path) -> Path:
    raw = personal_value(key).strip()
    return Path(os.path.expandvars(raw)).expanduser() if raw else default


def token_path() -> Path:
    return config_path("GMAIL_TOKEN_JARVIS", MANUAL / "token_jarvis.json")


def credentials_path() -> Path:
    return config_path("GMAIL_CREDENTIALS_PATH", MANUAL / "credentials.json")


def load_token(path: Path) -> Any:
    from google.oauth2.credentials import Credentials

    try:
        return Credentials.from_authorized_user_file(str(path), GMAIL_SCOPES_215)
    except Exception as e:
        raise AuthError(f"{path.name} を読めません（{type(e).__name__}）。作り直すなら --force") from None


def refresh(creds: Any) -> None:
    from google.auth.transport.requests import Request

    try:
        creds.refresh(Request())
    except Exception as e:
        # RefreshError は許可の失効、TransportError は通信。応答の中身は出さない
        raise AuthError(
            f"token を更新できません（{type(e).__name__}）。通信を確かめ、続くなら --force で同意し直してください"
        ) from None


def consent(email: str, *, open_browser: bool, port: int, timeout: int) -> Any:
    """本人の同意を待って新しい creds を返す。保存はしない。"""
    path = credentials_path()
    if not path.is_file():
        raise AuthError(f"{path.name} がありません（GMAIL_CREDENTIALS_PATH か既定の場所に置く）")
    from google_auth_oauthlib.flow import InstalledAppFlow

    lead = "ブラウザが開きます。開かない時は次の URL を" if open_browser else "次の URL をブラウザで"
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(path), GMAIL_SCOPES_215)
        return flow.run_local_server(
            port=port,
            open_browser=open_browser,
            timeout_seconds=timeout,
            prompt="consent",
            login_hint=email,
            authorization_prompt_message=lead + "開き、必ず分身のアカウントを選んでください:\n{url}",
        )
    except Exception as e:
        raise AuthError(f"同意を完了できません（{type(e).__name__}）。token は書き換えていません") from None


def gmail_service(creds: Any) -> Any:
    from googleapiclient.discovery import build

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def account_matches(svc: Any, email: str) -> bool:
    try:
        me = svc.users().getProfile(userId="me").execute().get("emailAddress") or ""
    except Exception as e:
        raise AuthError(f"アカウントを確かめられません（{type(e).__name__}）") from None
    return me.strip().lower() == email.lower()


def count_todoist_mail(svc: Any) -> int:
    try:
        res = (
            svc.users()
            .messages()
            .list(userId="me", q="from:todoist.com newer_than:7d", maxResults=5)
            .execute()
        )
    except Exception as e:
        raise AuthError(f"メールを検索できません（{type(e).__name__}）") from None
    return len(res.get("messages") or [])


def run(args: argparse.Namespace) -> int:
    email = (args.login_hint or personal_value("JARVIS_TODOIST_EMAIL")).strip()
    if not email:
        raise AuthError("分身のメールが未設定です（JARVIS_TODOIST_EMAIL か --login-hint）")

    path = token_path()
    creds = load_token(path) if path.is_file() and not args.force else None
    if creds and creds.expired and creds.refresh_token:
        refresh(creds)
        if not args.check:
            save_creds_keep_scopes(path, creds)
            print(f"refreshed: {path.name}")

    is_new = not creds or not creds.valid
    if is_new:
        if args.check:
            raise AuthError(f"使える {path.name} がありません。--check を外して同意してください")
        creds = consent(email, open_browser=not args.auth_console, port=args.port, timeout=args.timeout)

    svc = gmail_service(creds)
    if not account_matches(svc, email):
        note = "token は保存していません。" if is_new else ""
        print(f"ERROR: 設定と違うアカウントです。{note}--force で分身を選び直してください", file=sys.stderr)
        return 2
    if is_new:
        save_creds_keep_scopes(path, creds)
        os.chmod(path, 0o600)
        print(f"saved: {path.name}")

    print("whoami: 設定のアカウントと一致")
    print(f"todoist mail (7d): {count_todoist_mail(svc)} hit(s)")
    print("OK: Jarvis Gmail API 連携できました")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Jarvis 分身 Gmail の token を発行・更新・確認する")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="画面を開かず、書かずに、今の token で読めるかだけ確かめる")
    mode.add_argument("--force", action="store_true", help="既存 token があっても同意からやり直す")
    ap.add_argument("--auth-console", action="store_true", help="ブラウザを自動で開かず、同意の URL を表示する")
    ap.add_argument("--login-hint", default="", help="分身のメール（無ければ JARVIS_TODOIST_EMAIL）")
    ap.add_argument("--port", type=int, default=0, help="同意の戻りを受けるポート（既定 0＝空いている所）")
    ap.add_argument("--timeout", type=int, default=300, help="同意を待つ秒数（既定 300）")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except AuthError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # パイプ越しでも、同意を待つ前に URL を出す
    raise SystemExit(main())
