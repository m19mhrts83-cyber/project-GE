#!/usr/bin/env python3
"""
admin Google Drive（readonly）専用 OAuth。token を発行・更新し、ダッシュボード「聞く」Phase3 用の
GDRIVE_* を出す（または .env に書く）。

何をする:
  1. credentials.json（OAuth クライアント）と token_drive_admin.json を読み、期限切れなら refresh して保存。
  2. token が無い・使えない時だけ Google の同意画面を出して新しい token を作る（人の操作が要る）。
  3. Drive API で NotebookLM 用フォルダ（既定 200_NoteBookLM）の ID を探す（--folder-url があればそこから取る）。
  4. --print-env で GDRIVE_* を標準出力へ、--write-env で秘密の .env へ書く。どちらも無ければ何も出さない。
  - Gmail / Calendar の token に Drive スコープを混ぜない（token ファイルを分ける）
  - 呼び出し元: 手動だけ（launchd・GHA からは呼ばない）。案内は docs/運用コマンド一覧.md・
    docs/Jarvis_Cloud_Agent.md・.env.jarvis_private.example・apps/jarvis-dashboard

画面・ログイン:
  Selenium は使わない。初回・再同意の時だけ Google の同意画面で人がログイン・同意する（自動化しない）。
  token が生きていれば refresh だけで済み、画面なし・ロック中でも動く。
  画面の無い所（SSH 越しなど）では --auth-console: ブラウザを自動で開かず、認証 URL を表示するだけ。
  その URL を同じ Mac のブラウザ（または ssh -L <port>:127.0.0.1:<port> で転送した手元のブラウザ）で開いて同意する。
  （旧 run_console の「コード貼り付け」は google-auth-oauthlib 1.x で無くなったため、この形に置き換えた）

要る物: Python 3 と google-auth / google-auth-oauthlib / google-api-python-client
  （Mac では共通 venv ~/selenium_env/venv に入っている）、OAuth クライアントの credentials.json。

設定（環境変数。どれも省略時は従来どおりの場所）:
  JARVIS_GDRIVE_ADMIN_CREDENTIALS  credentials.json の場所
                                   （既定 <リポ>/215_kamiooya/C1_cursor/1b_Cursorマニュアル/credentials.json）
  JARVIS_GDRIVE_ADMIN_TOKEN        token の保存先（既定 同じフォルダの token_drive_admin.json）
  JARVIS_GDRIVE_ADMIN_LOGIN_HINT   同意画面で選ぶアカウントのメール（login_hint）。無ければ
                                   NOTEBOOKLM_EMAIL（同じ admin。.env の既存項目）、それも無ければ指定なし
                                   （Google のアカウント選択が出る）。--login-hint で上書き
  JARVIS_GDRIVE_NOTEBOOKLM_FOLDER_NAME  探すフォルダ名（既定 200_NoteBookLM）
  JARVIS_PRIVATE_ENV_FILE          秘密の .env（既定 <リポ>/.env.jarvis_private、無ければ ~/git-repos/ の同名
                                   ＝別 worktree から動かす時）。--write-env の書き先でもある

秘密（.env 二層）: マスター .env.jarvis_private を読み、環境変数に無い項目だけ補う（上書きしない）。
  ログに出すのは「設定あり／なし」と伏せたメールだけ。client_secret・refresh_token は
  --print-env を付けた時だけ標準出力に出る（チャット・Slack に貼らない）。

使い方（リポの直下で。PY は ~/selenium_env/venv/bin/python など）:
  $PY scripts/jarvis_gdrive_admin_login.py --dry-run        # 設定と置き場所の確かめだけ（Google に触れない）
  $PY scripts/jarvis_gdrive_admin_login.py                  # token 作成・更新（必要ならブラウザで同意）
  $PY scripts/jarvis_gdrive_admin_login.py --auth-console   # ブラウザを開かず URL だけ出す
  $PY scripts/jarvis_gdrive_admin_login.py --print-env      # GDRIVE_* を出す（秘密注意）
  $PY scripts/jarvis_gdrive_admin_login.py --write-env      # 秘密の .env に GDRIVE_* を書く

テスト: scripts/tests/test_jarvis_gdrive_admin_login.py（ネット・ブラウザ・Google を起こさない）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
DEFAULT_FOLDER_NAME = "200_NoteBookLM"
DEFAULT_PORT = 8099
_ENV_FILE_NAME = ".env.jarvis_private"


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _path_from_env(name: str, default: Path) -> Path:
    raw = _env(name)
    return Path(os.path.expanduser(raw)) if raw else default


def credentials_path() -> Path:
    return _path_from_env("JARVIS_GDRIVE_ADMIN_CREDENTIALS", MANUAL / "credentials.json")


def token_path() -> Path:
    return _path_from_env("JARVIS_GDRIVE_ADMIN_TOKEN", MANUAL / "token_drive_admin.json")


def private_env_candidates() -> list[Path]:
    explicit = _env("JARVIS_PRIVATE_ENV_FILE")
    if explicit:
        return [Path(os.path.expanduser(explicit))]
    return [REPO / _ENV_FILE_NAME, Path.home() / "git-repos" / _ENV_FILE_NAME]


def private_env_path() -> Path:
    """秘密の .env: JARVIS_PRIVATE_ENV_FILE → <リポ> → ~/git-repos の順で、最初にある所（無ければ <リポ>）。"""
    cands = private_env_candidates()
    for p in cands:
        if p.is_file():
            return p
    return cands[0]


def folder_name() -> str:
    return _env("JARVIS_GDRIVE_NOTEBOOKLM_FOLDER_NAME") or DEFAULT_FOLDER_NAME


def default_login_hint() -> str | None:
    """JARVIS_GDRIVE_ADMIN_LOGIN_HINT → NOTEBOOKLM_EMAIL → None（アカウント選択を出す）。"""
    return _env("JARVIS_GDRIVE_ADMIN_LOGIN_HINT") or _env("NOTEBOOKLM_EMAIL") or None


def mask_email(value: str | None) -> str:
    """ログ用。ローカル部を先頭1文字だけ残して伏せる（ドメインも伏せる）。"""
    if not value:
        return "(指定なし・アカウント選択)"
    local, _, domain = value.partition("@")
    head = local[:1] or "?"
    tail = "." + domain.rsplit(".", 1)[-1] if "." in domain else ""
    return f"{head}***@***{tail}" if domain else f"{head}***"


def parse_env_text(text: str) -> dict[str, str]:
    """KEY=VALUE 行だけ読む（# コメント・export 接頭辞・前後の引用符に対応）。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, sep, val = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        out[key] = val
    return out


def load_private_env(path: Path | None = None) -> bool:
    """秘密の .env から、環境変数に無い項目だけ補う。値は出さない。読めたら True。"""
    p = path or private_env_path()
    if not p.is_file():
        return False
    try:
        data = parse_env_text(p.read_text(encoding="utf-8"))
    except OSError:
        return False
    for key, val in data.items():
        if key not in os.environ:
            os.environ[key] = val
    return True


def _oauth_url_kwargs(login_hint: str | None) -> dict:
    """run_local_server / authorization_url に渡す kwargs。"""
    kw: dict = {
        "access_type": "offline",
        "prompt": "consent",
        # Drive 専用。include_granted_scopes=true だと既存 Gmail/Calendar 権限が同意画面に混ざる
    }
    if login_hint:
        kw["login_hint"] = login_hint
    return kw


def _client_bits(path: Path | None = None) -> tuple[str, str]:
    raw = json.loads((path or credentials_path()).read_text(encoding="utf-8"))
    installed = raw.get("installed") or raw.get("web") or {}
    return (
        str(installed.get("client_id") or "").strip(),
        str(installed.get("client_secret") or "").strip(),
    )


def _save_token(path: Path, creds: Any) -> None:
    from jarvis_google_token_save import save_creds_keep_scopes

    save_creds_keep_scopes(path, creds)


def load_credentials(
    *,
    login_hint: str | None = None,
    auth_console: bool = False,
    port: int = DEFAULT_PORT,
) -> Any:
    # Google ライブラリは使う時だけ読む（--dry-run とテストでは不要）
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    cred_path = credentials_path()
    tok_path = token_path()
    if not cred_path.is_file():
        raise FileNotFoundError(f"credentials.json がありません: {cred_path}")

    creds = None
    if tok_path.is_file():
        try:
            creds = Credentials.from_authorized_user_file(str(tok_path), SCOPES)
        except Exception:
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(tok_path, creds)
        except Exception:
            creds = None

    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), SCOPES)
        url_kw = _oauth_url_kwargs(login_hint)
        print(
            f"ローカル待ち受け: http://127.0.0.1:{port}/ "
            f"（同意後に Connection failed なら、このプロセスが生きているか確認）",
            file=sys.stderr,
        )
        print(f"使用アカウント: {mask_email(login_hint)}", file=sys.stderr)
        if auth_console:
            print(
                "ブラウザは自動で開きません。下に出る URL を同じ Mac のブラウザ"
                f"（または ssh -L {port}:127.0.0.1:{port} で転送した手元のブラウザ）で開き、admin で同意してください。",
                file=sys.stderr,
            )
        # open_browser=True で正しい redirect_uri の URL を開く（手動 open でポートずれしない）
        creds = flow.run_local_server(
            host="127.0.0.1",
            port=port,
            open_browser=not auth_console,
            bind_addr="127.0.0.1",
            **url_kw,
        )
        _save_token(tok_path, creds)
        print(f"token を保存しました: {tok_path}", file=sys.stderr)

    return creds


def resolve_notebooklm_folder_id(creds: Any, name: str | None = None) -> str | None:
    from googleapiclient.discovery import build

    svc = build("drive", "v3", credentials=creds, cache_discovery=False)
    safe = (name or folder_name()).replace("\\", "\\\\").replace("'", "\\'")
    q = (
        f"name = '{safe}' and mimeType = 'application/vnd.google-apps.folder' "
        "and trashed = false"
    )
    res = (
        svc.files()
        .list(q=q, spaces="drive", fields="files(id,name)", pageSize=10)
        .execute()
    )
    files = res.get("files") or []
    if not files:
        return None
    return str(files[0].get("id") or "") or None


def folder_id_from_url(url: str) -> str | None:
    m = re.search(r"/folders/([a-zA-Z0-9_-]+)", url or "")
    return m.group(1) if m else None


def upsert_env(path: Path, updates: dict[str, str]) -> None:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    for key, val in updates.items():
        line = f"{key}={val}"
        if re.search(rf"^{re.escape(key)}=", text, re.M):
            text = re.sub(
                rf"^{re.escape(key)}=.*$", lambda _m: line, text, count=1, flags=re.M
            )
        else:
            text = text.rstrip() + f"\n{line}\n"
    path.write_text(text, encoding="utf-8")


def print_env(creds: Any, folder_id: str | None) -> None:
    client_id, client_secret = _client_bits()
    refresh = creds.refresh_token or ""
    print("# --- paste into .env.jarvis_private / Vercel ---")
    print(f"GDRIVE_CLIENT_ID={client_id}")
    print(f"GDRIVE_CLIENT_SECRET={client_secret}")
    print(f"GDRIVE_REFRESH_TOKEN={refresh}")
    if folder_id:
        print(f"GDRIVE_NOTEBOOKLM_FOLDER_ID={folder_id}")
    else:
        print(f"# GDRIVE_NOTEBOOKLM_FOLDER_ID=  # 未解決。Drive で {folder_name()} を確認")


def dry_run_report(login_hint: str | None, env_loaded: bool) -> list[str]:
    """Google に触れずに、使う設定を表示用の行で返す（秘密の値は含めない）。"""
    cred = credentials_path()
    tok = token_path()
    env_file = private_env_path()

    def state(p: Path) -> str:
        return "あり" if p.is_file() else "なし"

    return [
        "[gdrive-admin-login] dry-run（Google・ブラウザ・ネットに触れない）",
        f"  credentials: {cred}（{state(cred)}）",
        f"  token: {tok}（{state(tok)}）",
        f"  env_file: {env_file}（{state(env_file)}・{'読込済' if env_loaded else '未読込'}）",
        f"  login_hint: {mask_email(login_hint)}",
        f"  folder_name: {folder_name()}",
        "  GDRIVE_REFRESH_TOKEN: " + ("set" if _env("GDRIVE_REFRESH_TOKEN") else "unset"),
    ]


def main(argv: list[str] | None = None) -> int:
    env_loaded = load_private_env()
    ap = argparse.ArgumentParser(description="admin Drive readonly OAuth")
    ap.add_argument(
        "--login-hint",
        default=None,
        help="OAuth login_hint（既定: JARVIS_GDRIVE_ADMIN_LOGIN_HINT → NOTEBOOKLM_EMAIL）",
    )
    ap.add_argument(
        "--auth-console",
        action="store_true",
        help="ブラウザを自動で開かず、認証 URL を表示するだけ（画面なし・SSH 越し向け）",
    )
    ap.add_argument(
        "--print-env",
        action="store_true",
        help="GDRIVE_* 行を stdout に出す（秘密注意）",
    )
    ap.add_argument(
        "--write-env",
        action="store_true",
        help="秘密の .env（JARVIS_PRIVATE_ENV_FILE、既定 .env.jarvis_private）に GDRIVE_* を追記／更新",
    )
    ap.add_argument(
        "--folder-url",
        default="",
        help="NOTEBOOKLM_DRIVE_FOLDER_URL があれば ID 抽出に使う",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"run_local_server の固定ポート（既定 {DEFAULT_PORT}。Connection failed 対策）",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="使う設定・ファイルの有無を表示して終わる（Google に触れない）",
    )
    args = ap.parse_args(argv)

    login_hint = args.login_hint if args.login_hint is not None else default_login_hint()
    login_hint = login_hint or None

    if args.dry_run:
        for line in dry_run_report(login_hint, env_loaded):
            print(line)
        return 0

    print(f"使用アカウント: {mask_email(login_hint)}", file=sys.stderr)
    creds = load_credentials(
        login_hint=login_hint,
        auth_console=args.auth_console,
        port=args.port,
    )
    if not creds.refresh_token:
        print(
            "refresh_token がありません。token を削除して再同意してください。",
            file=sys.stderr,
        )
        return 1

    folder_id = folder_id_from_url(args.folder_url) if args.folder_url else None
    if not folder_id:
        try:
            folder_id = resolve_notebooklm_folder_id(creds)
        except Exception as e:
            print(f"フォルダ ID 解決失敗: {type(e).__name__}", file=sys.stderr)

    print(f"token: {token_path().name}", file=sys.stderr)
    print(f"folder_id: {'(解決済)' if folder_id else '(未解決)'}", file=sys.stderr)

    if args.write_env:
        env_path = private_env_path()
        client_id, client_secret = _client_bits()
        updates = {
            "GDRIVE_CLIENT_ID": client_id,
            "GDRIVE_CLIENT_SECRET": client_secret,
            "GDRIVE_REFRESH_TOKEN": creds.refresh_token or "",
        }
        if folder_id:
            updates["GDRIVE_NOTEBOOKLM_FOLDER_ID"] = folder_id
        upsert_env(env_path, updates)
        print(f"updated {env_path.name} (GDRIVE_*)", file=sys.stderr)

    if args.print_env:
        print_env(creds, folder_id)
    elif not args.write_env:
        print(
            "環境変数を出すには --print-env、書き込みは --write-env。",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
