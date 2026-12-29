#!/usr/bin/env python3
"""仲介パートナー共有 Drive フォルダを作り、リンク共有（リンクを知る全員が閲覧できる）にする。

何をする物か:
  管理会社・仲介へ渡す資料の置き場（親フォルダと、その下の物件ごとのフォルダ）を Google Drive に用意し、
  設定で share: true にしたフォルダだけをリンク共有にして、URL を .env.jarvis_private へ書く。
  URL は管理会社リスト（jarvis_kurashift_mgmt_vendor_list.py）の案内文が使う。AI は呼ばない。

使い方（リポの直下で。PyYAML と Google API の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_mgmt_partner_share_setup.py --check            # 設定の確認だけ
  "$PY" scripts/jarvis_mgmt_partner_share_setup.py --ensure-dirs      # Mac の Drive フォルダに置き場を作る
  "$PY" scripts/jarvis_mgmt_partner_share_setup.py --share            # 予定を見るだけ（dry-run）
  "$PY" scripts/jarvis_mgmt_partner_share_setup.py --share --apply    # ★本当に作って公開する
  "$PY" scripts/jarvis_mgmt_partner_share_setup.py --auth-console     # Google の認可だけ（URL を表示）

書き込みの有無:
  --check          通信も書き込みもしない
  --ensure-dirs    無いフォルダと README.txt を作る（消す・上書きはしない）。引数なしで動かした時も同じ
  --share          Drive を読んで、今あるフォルダと、作る・共有する予定を出す。書き込みはしない
  --share --apply  Drive に無いフォルダを作り、share: true のフォルダをリンク共有にする。
                   結果は .jarvis_state/kurashift_mgmt_share_folders.yaml（公開しない）に残し、
                   .env.jarvis_private の MGMT_SHARE_URL_* を書き換える（ファイルが無ければ書かない）
  ★親フォルダは共有しない。共有したフォルダの中身は全部見えるので、share: true の下に share: false は置けない
  ★新しいフォルダを足した時は、--ensure-dirs → Drive の同期を待つ → --share で「ある」と出てから --apply。
    同期の前に --apply すると、同じ名前のフォルダが二重にできることがある

設定（値はリポに書かない）:
  フォルダの一覧  .jarvis_state/kurashift_mgmt_share_setup.yaml（見本 config/kurashift_mgmt_share_setup.example.yaml）。
                  場所は MGMT_SHARE_SETUP_CONFIG で変えられる
  次は環境変数 → .env.jarvis_private の順に読む（名前の一覧は config/personal.example.env）:
  GMAIL_ADMIN_EMAIL         使う Google アカウント（必須）。token が別のアカウントの物なら止まる
  KURASHIFT_MAIL_TOKEN_DIR  Google の token の置き場（任意。既定 このリポの 215 のマニュアルフォルダ）
  GMAIL_CREDENTIALS_PATH    認可の時に使う OAuth の credentials.json（任意。既定 同上）
  token のファイル名は token_drive_admin_write.json（drive スコープ）。鍵・token の値は表示しない。
  標準出力にはフォルダ名と共有 URL が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Drive API だけなので画面なしで動く。token が無い・切れている時は、ブラウザを開かずに止まる。
  認可だけは本人の同意の画面が要る（--auth-console は URL を表示、--force-auth はブラウザを開く。どちらも
  この Mac の localhost で受け取るので、URL は同じ Mac のブラウザで開く）。

終了コード:
  0 最後まで動いた／1 設定・token が無い、通信の失敗、共有できないフォルダがあった、--check で不足あり／2 引数の誤り

テスト: scripts/tests/test_jarvis_mgmt_partner_share_setup.py（ネット・本物の token なし。共有しない）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
TOKEN_NAME = "token_drive_admin_write.json"
SETUP_PATH = REPO / ".jarvis_state" / "kurashift_mgmt_share_setup.yaml"
RESULT_PATH = REPO / ".jarvis_state" / "kurashift_mgmt_share_folders.yaml"
ENV_PRIVATE = REPO / ".env.jarvis_private"

SETUP_ENV = "MGMT_SHARE_SETUP_CONFIG"
ACCOUNT_ENV = "GMAIL_ADMIN_EMAIL"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
CREDENTIALS_ENV = "GMAIL_CREDENTIALS_PATH"

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"
URL_ENV_NAME = re.compile(r"MGMT_SHARE_URL_[A-Z0-9_]+")


class SetupError(Exception):
    """設定・token・Drive の状態が原因で進めない。文面に秘密の値を入れない。"""


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def token_path() -> Path:
    raw = setting(TOKEN_DIR_ENV)
    return (Path(raw).expanduser() if raw else MANUAL) / TOKEN_NAME


def credentials_path() -> Path:
    raw = setting(CREDENTIALS_ENV)
    return Path(raw).expanduser() if raw else MANUAL / "credentials.json"


def setup_path() -> Path:
    raw = setting(SETUP_ENV)
    return Path(raw).expanduser() if raw else SETUP_PATH


def load_setup() -> dict[str, Any]:
    """フォルダの一覧を読んで確かめる。親は子より先に書いてあること。"""
    path = setup_path()
    if not path.is_file():
        raise SetupError(
            f"フォルダの一覧がありません: {path.name}"
            f"（見本 config/kurashift_mgmt_share_setup.example.yaml。場所は {SETUP_ENV} で変えられる）"
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SetupError(f"フォルダの一覧を読めません: {path.name}（YAML の書き方）") from exc
    if not isinstance(raw, dict):
        raise SetupError(f"フォルダの一覧の形が違います: {path.name}")
    root_name = str(raw.get("root_folder_name") or "").strip()
    if not root_name or "/" in root_name:
        raise SetupError("root_folder_name（親フォルダの名前。/ は使えない）を書いてください")
    rows = raw.get("folders")
    if not isinstance(rows, list) or not rows:
        raise SetupError("folders を1件以上書いてください")

    folders: list[dict[str, Any]] = []
    shared: dict[str, bool] = {}
    keys: set[str] = set()
    env_names: set[str] = set()
    for i, row in enumerate(rows, 1):
        where = f"folders の {i} 件目"
        if not isinstance(row, dict):
            raise SetupError(f"{where}: 形が違います")
        rel, key = str(row.get("path") or ""), str(row.get("key") or "")
        share, url_env = row.get("share"), str(row.get("url_env") or "")
        parts = rel.split("/")
        if not key or any(p.strip() in ("", ".", "..") for p in parts):
            raise SetupError(f"{where}: path と key を書いてください（path は親フォルダからの相対）")
        if not isinstance(share, bool):
            raise SetupError(f"{where}: share は true か false で書いてください")
        if rel in shared or key in keys or (url_env and url_env in env_names):
            raise SetupError(f"{where}: path・key・url_env が前の物と重なっています")
        parent = "/".join(parts[:-1])
        if parent and parent not in shared:
            raise SetupError(f"{where}: 親のフォルダを先に書いてください")
        if parent and shared[parent] and not share:
            raise SetupError(f"{where}: 共有するフォルダの下に share: false は置けません（中身が全部見えるため）")
        if url_env and not (share and URL_ENV_NAME.fullmatch(url_env)):
            raise SetupError(f"{where}: url_env は share: true の時だけ。名前は MGMT_SHARE_URL_ で始めてください")
        shared[rel] = share
        keys.add(key)
        env_names.add(url_env)
        folders.append(
            {"path": rel, "key": key, "share": share, "url_env": url_env, "readme": str(row.get("readme") or "")}
        )
    return {"root_folder_name": root_name, "folders": folders}


def account() -> str:
    value = setting(ACCOUNT_ENV)
    if not value:
        raise SetupError(f"設定が足りません: {ACCOUNT_ENV}")
    return value


def my_drive() -> Path:
    return Path.home() / "Library" / "CloudStorage" / f"GoogleDrive-{account()}" / "マイドライブ"


def ensure_dirs(setup: dict[str, Any]) -> list[str]:
    base = my_drive()
    if not base.is_dir():  # 無い所に作ると、同期されないただのフォルダになる
        raise SetupError(f"Mac に Google Drive のフォルダが見つかりません（{ACCOUNT_ENV} と Drive アプリを確認）")
    root = base / setup["root_folder_name"]
    root.mkdir(exist_ok=True)
    created: list[str] = []
    for folder in setup["folders"]:
        path = root / folder["path"]
        if not path.is_dir():
            path.mkdir()
            created.append(folder["path"])
        readme = path / "README.txt"
        if folder["readme"] and not readme.is_file():
            readme.write_text(folder["readme"] + "\n", encoding="utf-8")
    return created


def authorize(*, open_browser: bool) -> None:
    """本人の同意をもらって token を保存する。明示した時だけ呼ぶ。"""
    from google_auth_oauthlib.flow import InstalledAppFlow
    from jarvis_google_token_save import save_creds_keep_scopes

    path = credentials_path()
    if not path.is_file():
        raise SetupError(f"credentials.json がありません（置き場は {CREDENTIALS_ENV} で変えられる）")
    flow = InstalledAppFlow.from_client_secrets_file(str(path), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=open_browser, login_hint=account())
    save_creds_keep_scopes(token_path(), creds)
    print(f"# token を保存しました: {TOKEN_NAME}", file=sys.stderr)


def load_creds() -> Any:
    """保存済みの token を使う。使えない時はブラウザを開かずに止まる。"""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_path()
    if not path.is_file():
        raise SetupError(f"token がありません: {TOKEN_NAME}（--auth-console で認可する）")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if not creds.valid and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            raise SetupError(f"token の期限が切れています: {TOKEN_NAME}（--auth-console で認可し直す）") from exc
    if not creds.valid:
        raise SetupError(f"token が使えません: {TOKEN_NAME}（--auth-console で認可し直す）")
    return creds


def drive_service() -> Any:
    from googleapiclient.discovery import build

    return build("drive", "v3", credentials=load_creds(), cache_discovery=False)


def check_account(svc: Any) -> None:
    """別のアカウントの Drive に作って公開しないための確認。"""
    user = svc.about().get(fields="user(emailAddress)").execute().get("user") or {}
    if str(user.get("emailAddress") or "").lower() != account().lower():
        raise SetupError(f"token のアカウントが {ACCOUNT_ENV} と違います")


def find_child(svc: Any, parent_id: str, name: str) -> str | None:
    """親の直下にある同じ名前のフォルダ。2つ以上ある時は、違う方を公開しないように止まる。"""
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    q = f"'{parent_id}' in parents and name = '{escaped}' and mimeType = '{FOLDER_MIME}' and trashed = false"
    files = svc.files().list(q=q, spaces="drive", fields="files(id,name)", pageSize=5).execute().get("files") or []
    if len(files) > 1:
        raise SetupError(f"同じ名前のフォルダが Drive に複数あります: {name}（1つにしてからやり直す）")
    return str(files[0]["id"]) if files else None


def create_folder(svc: Any, parent_id: str, name: str) -> str:
    body = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    return str(svc.files().create(body=body, fields="id").execute()["id"])


def folder_url(file_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{file_id}"


def error_label(exc: Exception) -> str:
    """例外の種類と HTTP の番号だけ（本文には接続先や ID が混ざる）。"""
    status = getattr(getattr(exc, "resp", None), "status", None)
    return type(exc).__name__ + (f" {status}" if status else "")


def set_anyone_reader(svc: Any, file_id: str) -> None:
    """リンクを知る全員が閲覧できるようにする。もう共有済みでも同じ結果になる。"""
    svc.permissions().create(fileId=file_id, body={"type": "anyone", "role": "reader"}, fields="id").execute()


def share_all(setup: dict[str, Any], *, apply: bool) -> dict[str, Any]:
    """作成と共有。apply でない時は Drive を読むだけ。"""
    svc = drive_service()
    check_account(svc)
    root_name = setup["root_folder_name"]
    root_id = find_child(svc, "root", root_name)
    root_state = "ある" if root_id else "作る"
    if not root_id and apply:
        root_id = create_folder(svc, "root", root_name)

    ids: dict[str, str | None] = {"": root_id}
    rows: list[dict[str, Any]] = []
    for folder in setup["folders"]:
        parent, _, name = folder["path"].rpartition("/")
        parent_id = ids[parent]
        fid = find_child(svc, parent_id, name) if parent_id else None
        row = {"path": folder["path"], "key": folder["key"], "folder": "ある" if fid else "作る", "share": "しない"}
        if not fid and apply:
            fid = create_folder(svc, str(parent_id), name)
        ids[folder["path"]] = fid
        if folder["share"]:
            row["share"] = "予定"
            if apply:
                try:
                    set_anyone_reader(svc, str(fid))
                    row["share"] = "済み"
                except Exception as exc:  # 1件の失敗で、残りの共有と記録を止めない
                    row["share"] = f"失敗（{error_label(exc)}）"
            if fid:
                row["url"] = folder_url(fid)
        rows.append(row)

    out: dict[str, Any] = {"ok": True, "apply": apply, "root": root_state, "folders": rows}
    if apply:
        done = {r["key"]: r["url"] for r in rows if r["share"] == "済み"}
        out["ok"] = not any(r["share"].startswith("失敗") for r in rows)
        result = {"folder_ids": {f["key"]: ids[f["path"]] for f in setup["folders"]}, "urls": done}
        write_private(RESULT_PATH, yaml.safe_dump(result, allow_unicode=True, sort_keys=False))
        urls = {f["url_env"]: done[f["key"]] for f in setup["folders"] if f["url_env"] and f["key"] in done}
        out["env_updated"] = patch_env_urls(urls)
    return out


def write_private(path: Path, text: str) -> None:
    """一時ファイル → 置き換え。途中で止まっても元の中身を壊さない。権限は元のまま、新しい時は 600。"""
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o600
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def patch_env_urls(urls: dict[str, str]) -> list[str]:
    """.env.jarvis_private の URL の行だけを書き換える。書いた変数の名前を返す（値は返さない）。"""
    if not urls or not ENV_PRIVATE.is_file():
        return []
    done: set[str] = set()
    out: list[str] = []
    for line in ENV_PRIVATE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*(?:#\s*)?(export\s+)?([A-Z0-9_]+)=", line)
        if m and m.group(2) in urls:
            if m.group(2) not in done:
                out.append(f"{m.group(1) or ''}{m.group(2)}={urls[m.group(2)]}")
                done.add(m.group(2))
            continue
        out.append(line)
    out += [f"{name}={url}" for name, url in urls.items() if name not in done]
    write_private(ENV_PRIVATE, "\n".join(out) + "\n")
    return sorted(urls)


def check() -> int:
    """設定の確認だけ。値・場所は出さず、名前と有無だけを出す。"""
    ok = True

    def line(good: bool, label: str, note: str = "", *, required: bool = True) -> None:
        nonlocal ok
        ok = ok and (good or not required)
        mark = "✅" if good else ("❌" if required else "➖")
        print(f"{mark} {label}" + (f": {note}" if note else ""))

    try:
        folders = load_setup()["folders"]
        line(True, "フォルダの一覧", f"{len(folders)} 件（共有する {sum(f['share'] for f in folders)} 件）")
    except SetupError as exc:
        line(False, "フォルダの一覧", str(exc))
    has_account = bool(setting(ACCOUNT_ENV))
    line(has_account, ACCOUNT_ENV, "あり" if has_account else "未設定")
    if has_account:
        found = my_drive().is_dir()
        line(found, "Mac の Google Drive フォルダ（--ensure-dirs で使う）", "あり" if found else "なし", required=False)
    try:
        token = json.loads(token_path().read_text(encoding="utf-8"))
        good = bool(token.get("refresh_token")) and SCOPES[0] in (token.get("scopes") or [])
        note = "あり（使えるかは通信するまで分からない）" if good else "refresh_token か drive スコープが足りない"
    except (OSError, ValueError, AttributeError):
        good, note = False, "なし、または読めない"
    line(good, TOKEN_NAME, note)
    for label, path in (("credentials.json（認可の時だけ使う）", credentials_path()),
                        (".env.jarvis_private（URL の書き先）", ENV_PRIVATE)):
        line(path.is_file(), label, "あり" if path.is_file() else "なし", required=False)
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="仲介パートナー共有 Drive フォルダの作成とリンク共有")
    ap.add_argument("--check", action="store_true", help="設定の確認だけ（通信も書き込みもしない）")
    ap.add_argument("--ensure-dirs", action="store_true", help="Mac の Drive フォルダに置き場を作る")
    ap.add_argument("--share", action="store_true", help="作成と共有の予定を出す（--apply が無ければ読むだけ）")
    ap.add_argument("--apply", action="store_true", help="★--share と一緒に。本当に作ってリンク共有にする")
    ap.add_argument("--auth-console", action="store_true", help="Google の認可をし直す（URL を表示）")
    ap.add_argument("--force-auth", action="store_true", help="Google の認可をし直す（ブラウザを開く）")
    args = ap.parse_args()
    if args.apply and not args.share:
        ap.error("--apply は --share と一緒に使ってください")
    if args.check:
        return check()

    try:
        auth = args.auth_console or args.force_auth
        if auth:
            authorize(open_browser=not args.auth_console)
            if not (args.ensure_dirs or args.share):
                return 0
        setup = load_setup()
        if args.ensure_dirs or not args.share:
            created = ensure_dirs(setup)
            print(json.dumps({"ok": True, "created": created}, ensure_ascii=False))
            if created and args.apply:
                raise SetupError("新しいフォルダを作りました。Drive の同期を待ってから --share --apply をやり直してください")
        if not args.share:
            return 0
        out = share_all(setup, apply=args.apply)
    except SetupError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"❌ 途中で止まりました: {error_label(exc)}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.apply and not out["env_updated"]:
        print("# .env.jarvis_private は書き換えていません（ファイルか url_env か共有できた URL が無い）", file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
