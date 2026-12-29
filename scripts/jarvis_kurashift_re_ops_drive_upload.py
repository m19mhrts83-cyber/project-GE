#!/usr/bin/env python3
"""神大家割当 Drive へ物件フォルダを作り、資料をアップロードする。

何をする物か:
  KURASHIFT の案件（Supabase の kurashift_re_deals）1件について、手元に保存済みの資料（問合せ証憑・添付）を、
  運営が割り当てた Google Drive の物件フォルダへ上げる。運営相談フォームの「資料格納場所」はここ
  （自分用の証憑 Drive ではない）。AI は呼ばない。

使い方（資料と token のあるリポの checkout で。Google API・supabase・PyYAML の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_ops_drive_upload.py --check             # 設定の確認だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_ops_drive_upload.py --deal-id <uuid>    # 予定を見るだけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_ops_drive_upload.py --deal-id <uuid> --apply                # ★本当に上げる
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_ops_drive_upload.py --deal-id <uuid> --apply --update-deal  # ★下書きの欄も更新

書き込みの有無:
  --check        通信も書き込みもしない（--deal-id は要らない）
  --deal-id だけ 案件と Drive を読んで、入れ先と予定ファイルを出す（token が期限切れなら更新して保存する）
  --apply        物件フォルダが無ければ作り、同じ名前のファイルが無い物だけ上げる。消す・上書きはしない。
                 結果は .jarvis_state/kamiooya_ops_drive.json に残す（フォーム下書き・買い進めの引き継ぎが読む）
  --update-deal  --apply と一緒の時だけ効く。案件の下書きの drive_folder / property_name を書き換える
  ★入れ先は、前回の記録 → 案件名の語（先頭の3語まで）を名前に含む既存フォルダ → 新規、の順で決まる。市の名前だけが
    同じ別の物件のフォルダに当たることがあるので、--apply の前に、予定のフォルダ名を必ず見る

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY
      環境変数だけを見る（上の source で入る）。--check 以外で必須
  次は環境変数 → .env.jarvis_private の順に読む（どれも任意。jarvis_personal_config.py）:
  KAMIOOYA_OPS_DRIVE_ROOT_FOLDER_ID  上げ先の親フォルダの ID。ほかの人が使う時は必ず入れる
      （無ければ config/kurashift_re_purchase_pipeline.yaml の kamiooya_ops_drive.root_folder_id）
  KURASHIFT_MAIL_TOKEN_DIR           Google の token の置き場（既定 このリポの 215 のマニュアルフォルダ）
  KURASHIFT_INQUIRY_EVIDENCE_ROOT    問合せ証憑の置き場（jarvis_kurashift_s1_evidence_to_drive.py と同じ名前）。
      無ければ GMAIL_ADMIN_EMAIL の Google Drive、それも無ければ $HOME/Library/CloudStorage/GoogleDrive-* を全部探す
  資料は「証憑の置き場/<案件の id>/」→「.jarvis_state/kurashift_re_deal_attachments/<案件の id>/」の順に探す。

秘密の読み方:
  token のファイル名は上の YAML の token_name。公開リポに入れない。鍵・token の値は表示しない。
  標準出力には物件のフォルダ名・URL・ファイル名が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Drive API と Supabase だけなので、画面なしで動く（selenium_env は共用の Python 環境の名前で、Selenium は
  使わず、headless の切り替えも要らない）。token の再認可だけは本人の画面での同意が要り、このスクリプトはしない。

終了コード:
  0 最後まで動いた／1 設定・token・資料・案件が無い、通信の失敗、--check で不足あり／2 引数の誤り

テスト: scripts/tests/test_jarvis_kurashift_re_ops_drive_upload.py（ネット・本物の token なし。アップロードしない）

使用アカウント: estate / Google Drive API
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
PIPELINE_YAML = REPO / "config" / "kurashift_re_purchase_pipeline.yaml"
STATE_PATH = REPO / ".jarvis_state" / "kamiooya_ops_drive.json"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
ATTACH_ROOT = REPO / ".jarvis_state" / "kurashift_re_deal_attachments"
DEFAULT_TOKEN = "token_google_workspace_estate.json"
SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
ROOT_FOLDER_ENV = "KAMIOOYA_OPS_DRIVE_ROOT_FOLDER_ID"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
EVIDENCE_ROOT_ENV = "KURASHIFT_INQUIRY_EVIDENCE_ROOT"
GDRIVE_ACCOUNT_ENV = "GMAIL_ADMIN_EMAIL"
EVIDENCE_REL = Path("マイドライブ/230_物件調査/KURASHIFT_問合せ証憑")


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def token_dir() -> Path:
    raw = setting(TOKEN_DIR_ENV)
    return Path(raw).expanduser() if raw else MANUAL


def evidence_roots() -> list[Path]:
    """問合せ証憑の置き場の候補。設定 → 決まったアカウントの Drive → GoogleDrive-* 全部。"""
    raw = setting(EVIDENCE_ROOT_ENV)
    if raw:
        return [Path(raw).expanduser()]
    cloud = Path.home() / "Library" / "CloudStorage"
    account = setting(GDRIVE_ACCOUNT_ENV)
    if account:
        return [cloud / f"GoogleDrive-{account}" / EVIDENCE_REL]
    return [d / EVIDENCE_REL for d in sorted(cloud.glob("GoogleDrive-*"))]


def drive_config() -> dict[str, Any]:
    """上げ先の設定。親フォルダの ID を設定で変えた時は、YAML の名前・URL・アカウントを引き継がない。"""
    cfg = dict(load_pipeline().get("kamiooya_ops_drive") or {})
    cfg["token_name"] = str(cfg.get("token_name") or DEFAULT_TOKEN)
    root_id = setting(ROOT_FOLDER_ENV)
    if root_id and root_id != str(cfg.get("root_folder_id") or ""):
        cfg.update(
            root_folder_id=root_id,
            root_url=f"https://drive.google.com/drive/folders/{root_id}",
            root_folder_name=None,
            login_hint=None,
        )
    return cfg


def missing_supabase_message() -> str:
    """足りない設定の名前だけを知らせる文（値は出さない）。そろっていれば空。"""
    missing = [name for name in SUPABASE_ENVS if not os.environ.get(name)]
    if not missing:
        return ""
    return (
        f"設定が足りません: {'・'.join(missing)}（.env.jarvis_private に書き、"
        "set -a && source .env.jarvis_private && set +a をしてから動かしてください）"
    )


def sb_client() -> Any:
    problem = missing_supabase_message()
    if problem:
        raise SystemExit(problem)
    from supabase import create_client

    return create_client(*(os.environ[name] for name in SUPABASE_ENVS))


def load_pipeline() -> dict[str, Any]:
    return yaml.safe_load(PIPELINE_YAML.read_text(encoding="utf-8")) or {}


def load_state() -> dict[str, Any]:
    if STATE_PATH.is_file():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(data: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def drive_service(token_name: str) -> Any:
    token_path = token_dir() / token_name
    if not token_path.is_file():
        raise SystemExit(f"token がありません: {token_name}（置き場は {TOKEN_DIR_ENV} で変えられる）")
    creds = Credentials.from_authorized_user_file(str(token_path))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        from jarvis_google_token_save import save_creds_keep_scopes
        save_creds_keep_scopes(token_path, creds)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_child_folders(svc: Any, parent_id: str) -> list[dict[str, str]]:
    kw = dict(supportsAllDrives=True, includeItemsFromAllDrives=True)
    out: list[dict[str, str]] = []
    page = None
    q = (
        f"'{parent_id}' in parents and trashed=false "
        "and mimeType='application/vnd.google-apps.folder'"
    )
    while True:
        resp = (
            svc.files()
            .list(
                q=q,
                fields="nextPageToken,files(id,name)",
                pageSize=100,
                pageToken=page,
                **kw,
            )
            .execute()
        )
        for f in resp.get("files") or []:
            out.append({"id": str(f["id"]), "name": str(f["name"])})
        page = resp.get("nextPageToken")
        if not page:
            break
    return out


def next_folder_number(folders: list[dict[str, str]]) -> int:
    nums: list[float] = []
    for f in folders:
        m = re.match(r"^(\d+(?:\.\d+)?)_", f["name"])
        if m:
            nums.append(float(m.group(1)))
    return int(max(nums)) + 1 if nums else 1


def strip_grok_prefix(title: str) -> str:
    t = str(title or "").strip()
    t = re.sub(r"^\[Grok調査\]\s*", "", t)
    t = re.sub(r"^【Grok調査】\s*", "", t)
    return t.strip() or t


def suggest_folder_name(deal: dict[str, Any], next_n: int) -> str:
    title = strip_grok_prefix(str(deal.get("title") or ""))
    # スペース短縮
    short = re.sub(r"\s+", "", title)[:40] or "物件"
    price = deal.get("price_man")
    area = str(deal.get("area") or "").strip()
    pref_city = area or "所在未定"
    if price is not None:
        return f"{next_n}_{short}_{price}万({pref_city})"
    return f"{next_n}_{short}({pref_city})"


def source_dir(deal_id: str) -> Path:
    for root in (*evidence_roots(), ATTACH_ROOT):
        folder = root / deal_id
        if folder.is_dir() and any(folder.iterdir()):
            return folder
    raise SystemExit(
        f"資料がありません: 案件 {deal_id}（問合せ証憑と .jarvis_state の添付を探しました。"
        f"証憑の置き場は {EVIDENCE_ROOT_ENV} で変えられる）"
    )


def upload_folder(
    *,
    deal: dict[str, Any],
    dry_run: bool,
) -> dict[str, Any]:
    cfg = drive_config()
    root_id = str(cfg.get("root_folder_id") or "")
    token_name = cfg["token_name"]
    if not root_id:
        raise SystemExit(f"上げ先の親フォルダがありません（{ROOT_FOLDER_ENV} か pipeline YAML の root_folder_id）")

    deal_id = str(deal.get("id") or "")
    state = load_state()
    deals_state = dict(state.get("deals") or {})
    cached = deals_state.get(deal_id) if isinstance(deals_state.get(deal_id), dict) else None

    svc = drive_service(token_name)
    children = list_child_folders(svc, root_id)
    # 既存ヒット（タイトルキーワード）
    title = strip_grok_prefix(str(deal.get("title") or ""))
    keys = [k for k in re.split(r"[\s　_/]+", title) if len(k) >= 2][:3]
    hit = None
    if cached and cached.get("folder_id"):
        hit = {"id": cached["folder_id"], "name": cached.get("folder_name") or ""}
    if not hit:
        for f in children:
            if any(k in f["name"] for k in keys if k):
                hit = f
                break

    nxt = next_folder_number(children)
    folder_name = suggest_folder_name(deal, nxt)
    src = source_dir(deal_id)
    pdfs = sorted(
        p for p in src.iterdir() if p.is_file() and not p.name.startswith(".")
    )

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "folder_name": hit["name"] if hit else folder_name,
            "folder_id": hit["id"] if hit else None,
            "files": [p.name for p in pdfs],
            "root_url": cfg.get("root_url"),
        }

    if hit:
        dest_id = str(hit["id"])
        dest_name = str(hit["name"] or folder_name)
    else:
        meta = (
            svc.files()
            .create(
                body={
                    "name": folder_name,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [root_id],
                },
                fields="id,name,webViewLink",
                supportsAllDrives=True,
            )
            .execute()
        )
        dest_id = str(meta["id"])
        dest_name = str(meta["name"])

    # 既存ファイル名
    exist: set[str] = set()
    page = None
    kw = dict(supportsAllDrives=True, includeItemsFromAllDrives=True)
    while True:
        resp = (
            svc.files()
            .list(
                q=f"'{dest_id}' in parents and trashed=false",
                fields="nextPageToken,files(name)",
                pageSize=100,
                pageToken=page,
                **kw,
            )
            .execute()
        )
        for f in resp.get("files") or []:
            exist.add(str(f.get("name") or ""))
        page = resp.get("nextPageToken")
        if not page:
            break

    uploaded: list[str] = []
    skipped: list[str] = []
    for p in pdfs:
        if p.name in exist:
            skipped.append(p.name)
            continue
        mime = mimetypes.guess_type(p.name)[0] or "application/pdf"
        media = MediaFileUpload(str(p), mimetype=mime, resumable=True)
        svc.files().create(
            body={"name": p.name, "parents": [dest_id]},
            media_body=media,
            fields="id,name",
            supportsAllDrives=True,
        ).execute()
        uploaded.append(p.name)

    url = f"https://drive.google.com/drive/u/1/folders/{dest_id}"
    deals_state[deal_id] = {
        "folder_id": dest_id,
        "folder_name": dest_name,
        "url": url,
        "files": len(exist) + len(uploaded),
    }
    state.update(
        {
            "root_folder_id": root_id,
            "root_folder_name": cfg.get("root_folder_name"),
            "root_url": cfg.get("root_url"),
            "login_hint": cfg.get("login_hint"),
            "token_name": token_name,
            "deals": deals_state,
        }
    )
    save_state(state)
    return {
        "ok": True,
        "folder_id": dest_id,
        "folder_name": dest_name,
        "url": url,
        "uploaded": uploaded,
        "skipped": skipped,
    }


def update_deal_overrides(deal_id: str, url: str, folder_name: str) -> None:
    sb = sb_client()
    r = (
        sb.table("kurashift_re_deals")
        .select("summary_json")
        .eq("id", deal_id)
        .single()
        .execute()
    )
    sj = r.data.get("summary_json") if r.data else {}
    if not isinstance(sj, dict):
        sj = {}
    ov = dict(sj.get("ops_form_overrides") or {})
    ov["drive_folder"] = url
    ov["property_name"] = folder_name
    sj["ops_form_overrides"] = ov
    draft = sj.get("ops_form_draft") if isinstance(sj.get("ops_form_draft"), dict) else {}
    for item in draft.get("filled") or []:
        if not isinstance(item, dict):
            continue
        if item.get("id") == "drive_folder":
            item["value"] = url
            item["source"] = "override"
        if item.get("id") == "property_name":
            item["value"] = folder_name
            item["source"] = "override"
    if draft:
        sj["ops_form_draft"] = draft
    sb.table("kurashift_re_deals").update({"summary_json": sj}).eq("id", deal_id).execute()


def _token_problem(name: str) -> str:
    try:
        data = json.loads((token_dir() / name).read_text(encoding="utf-8"))
        # Credentials.from_authorized_user_file が求める項目
        lacking = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
    except FileNotFoundError:
        return f"が無い（置き場は {TOKEN_DIR_ENV} で変えられる）"
    except (OSError, ValueError, AttributeError):
        return "を読めない"
    return f"に {'・'.join(lacking)} が無い（再認可が要る）" if lacking else ""


def check() -> int:
    """設定・token・資料の置き場だけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True
    cfg = drive_config()

    problem = missing_supabase_message()
    print(f"NG Supabase: {problem}" if problem else "OK Supabase: 設定あり（つながるかは実行時に分かる）")
    ok = ok and not problem

    if cfg.get("root_folder_id"):
        print("OK 上げ先の親フォルダ: 設定あり")
    else:
        ok = False
        print(f"NG 上げ先の親フォルダ: 無い（{ROOT_FOLDER_ENV} で入れる）")

    problem = _token_problem(cfg["token_name"])
    print(f"NG token: {cfg['token_name']} {problem}" if problem
          else f"OK token: {cfg['token_name']}（有効かどうかは実行時に分かる）")
    ok = ok and not problem

    if any(root.is_dir() for root in evidence_roots()):
        print("OK 問合せ証憑の置き場: あり")
    elif ATTACH_ROOT.is_dir():
        print("-- 問合せ証憑の置き場: 無い（.jarvis_state の添付だけを使う）")
    else:
        ok = False
        print(f"NG 資料の置き場: 問合せ証憑も .jarvis_state の添付も無い（証憑は {EVIDENCE_ROOT_ENV} で変えられる）")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="神大家割当 Drive へ物件資料アップロード（詳しい使い方はファイル先頭の説明）"
    )
    ap.add_argument("--check", action="store_true", help="設定・token の確認だけ（通信・書き込みなし）")
    ap.add_argument("--deal-id", default="", help="案件の id（--check 以外で必須）")
    ap.add_argument("--apply", action="store_true", help="実際に作成・アップロード")
    ap.add_argument(
        "--update-deal",
        action="store_true",
        help="ops_form_overrides の drive_folder / property_name を更新（--apply と一緒の時だけ）",
    )
    ap.add_argument("--json", action="store_true", help="結果を JSON で出す")
    args = ap.parse_args()
    if args.check:
        return check()
    if not args.deal_id:
        ap.error("--deal-id が必要です")

    sb = sb_client()
    r = (
        sb.table("kurashift_re_deals")
        .select("id,title,area,price_man,summary_json")
        .eq("id", args.deal_id)
        .single()
        .execute()
    )
    deal = r.data
    if not deal:
        raise SystemExit("deal が見つかりません")

    result = upload_folder(deal=deal, dry_run=not args.apply)
    if args.apply and args.update_deal and result.get("url"):
        update_deal_overrides(
            args.deal_id,
            str(result["url"]),
            str(result.get("folder_name") or ""),
        )
        result["deal_updated"] = True

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("📎 神大家割当 Drive（運営相談・資料格納）")
        print(f"- フォルダ: {result.get('folder_name')}")
        print(f"- URL: {result.get('url') or '(dry-run)'}")
        if result.get("uploaded") is not None:
            print(f"- 追加: {len(result.get('uploaded') or [])} / 既存スキップ: {len(result.get('skipped') or [])}")
        if result.get("dry_run"):
            print("- 入れ先: " + ("既存のフォルダ（別の物件でないか名前を確かめる）" if result.get("folder_id") else "新規に作る"))
            print(f"- 予定ファイル: {len(result.get('files') or [])}件（--apply で実行）")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
