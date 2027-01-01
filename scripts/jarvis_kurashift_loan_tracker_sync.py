#!/usr/bin/env python3
"""借入残高トラッカー → KURASHIFT 投影（トラッカー側は読むだけ・書かない）。

何をする:
  1. 借入残高トラッカーの書き出し JSON（loans.json）を探す。無い時だけ Google Drive
     （見える領域と appDataFolder）を名前で探す（読むだけ）。
  2. 版ごとに形の違う JSON から借入の一覧を拾い、KURASHIFT の行の形にそろえる。
  3. --apply の時だけ jarvis-dashboard の Supabase（kurashift_loan_tracker_loans）に upsert する。

引数:
  --discover  どこにデータがあるかを調べて表示するだけ（書かない）
  --dry-run   読んで件数と先頭数件を表示するだけ（書かない）。引数なしもこれ
  --apply     Supabase に書く（--dry-run と同時には付けられない）
  --source    同期元。json（既定・今まで）か imazan（イマザンの元データをファイルIDで読む下見。
              書かない。--apply は同期元の切替の承認が出るまで付けられない）。
              imazan の設定は scripts/jarvis_imazan_source.py の冒頭

出力:
  標準出力に discover の結果（JSON）と件数。失敗・成功の行は "KURASHIFT_RESULT:{...}"。
  終了コード 0=成功 / 2=データが見つからない・読めない。

必要な設定（環境変数。値はログに出さない。型は config/personal.example.env）:
  LOAN_TRACKER_JSON_PATH          loans.json の場所（第一候補）。無ければ
      JARVIS_ONEDRIVE_ROOT（無ければ $HOME/Library/CloudStorage/OneDrive-個人用）
      /240_融資/loan_tracker_export/loans.json（あれば使う）
  LOAN_TRACKER_DRIVE_TOKEN_PATH   Drive を読む OAuth トークンの場所（任意・カンマ区切り可）
  LOAN_TRACKER_DRIVE_TOKEN_NAMES  トークン置き場の中のファイル名（任意・カンマ区切り）。
      置き場は LOAN_TRACKER_DRIVE_TOKEN_DIR（無ければリポ内のマニュアルフォルダ）。
      どちらも無ければ Drive は探さない（JSON だけ）
  LOAN_TRACKER_APP_URL            トラッカーの画面の URL（表示だけ。任意）
  LOAN_TRACKER_GOOGLE_ACCOUNT     トラッカーにログインする Google の呼び名（表示だけ。任意）
  LOAN_TRACKER_SHEET_ID / LOAN_TRACKER_DRIVE_FOLDER_ID   表示だけ（任意）
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY  --apply の時だけ必須

画面: ブラウザも Selenium も使わない（ファイル読み・Drive API・Supabase API だけ）。
  画面のない Mac・SSH でもそのまま動く。Drive を使う時だけ google-api-python-client が要る。

実行例:
  cd <リポの根> && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --discover
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --dry-run
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --apply

テスト: scripts/tests/test_kurashift_loan_tracker_sync.py（通信・画面なし、一時フォルダの架空 JSON だけ）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
DISCOVER = REPO / "docs" / "KURASHIFT_loan_tracker_Discover.md"
JSON_PATH_ENV = "LOAN_TRACKER_JSON_PATH"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
TOKEN_PATH_ENV = "LOAN_TRACKER_DRIVE_TOKEN_PATH"
TOKEN_NAMES_ENV = "LOAN_TRACKER_DRIVE_TOKEN_NAMES"
TOKEN_DIR_ENV = "LOAN_TRACKER_DRIVE_TOKEN_DIR"
APP_URL_ENV = "LOAN_TRACKER_APP_URL"
ACCOUNT_ENV = "LOAN_TRACKER_GOOGLE_ACCOUNT"
ONEDRIVE_REL_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
LOANS_JSON_REL = Path("240_融資/loan_tracker_export/loans.json")
# 値をログに出さない環境変数（例外の文言に混ざっても伏せる）
SECRET_ENVS = ("JARVIS_SUPABASE_SERVICE_ROLE_KEY", "JARVIS_SUPABASE_URL")
DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.appdata",
]
# 同期元。既定は今まで（json）。imazan への切替は別承認（アイテム862）
SOURCES = ("json", "imazan")
DEFAULT_SOURCE = "json"
NAME_HINTS = (
    "loan-tracker",
    "loan_tracker",
    "借入残高",
    "loans.json",
    "loan-tracker-data",
)


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _get(env: Mapping[str, str] | None, key: str) -> str:
    return (_env(env).get(key) or "").strip()


def _split(raw: str) -> list[str]:
    return [x.strip() for x in raw.split(",") if x.strip()]


def redact(text: str, env: Mapping[str, str] | None = None) -> str:
    """秘密の環境変数の値が文言に混ざっていたら伏せる。"""
    out = str(text)
    for key in SECRET_ENVS:
        val = _get(env, key)
        if len(val) >= 6:
            out = out.replace(val, f"<{key}>")
    return out


def app_url(env: Mapping[str, str] | None = None) -> str | None:
    return _get(env, APP_URL_ENV) or None


def account_label(env: Mapping[str, str] | None = None) -> str:
    return _get(env, ACCOUNT_ENV) or "トラッカーにログインする Google"


def default_json_path(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """書き出し JSON の既定: JARVIS_ONEDRIVE_ROOT（無ければ $HOME の OneDrive）/240_融資/…/loans.json。"""
    root = _get(env, ONEDRIVE_ROOT_ENV)
    base = Path(root).expanduser() if root else (home or Path.home()) / ONEDRIVE_REL_DEFAULT
    return base / LOANS_JSON_REL


def resolve_json_path(env: Mapping[str, str] | None = None, home: Path | None = None) -> str | None:
    """LOAN_TRACKER_JSON_PATH → 既定の場所（ファイルがある時だけ）→ None。環境変数は書き換えない。"""
    raw = _get(env, JSON_PATH_ENV)
    if raw:
        return raw
    p = default_json_path(env, home)
    return str(p) if p.is_file() else None


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def token_paths(env: Mapping[str, str] | None = None) -> list[Path]:
    """Drive のトークン: LOAN_TRACKER_DRIVE_TOKEN_PATH → 置き場 + LOAN_TRACKER_DRIVE_TOKEN_NAMES。

    どちらも無ければ空（Drive は探さない）。アカウント名入りのファイル名は設定へ出した。
    """
    names: list[str] = list(_split(_get(env, TOKEN_PATH_ENV)))
    tdir_raw = _get(env, TOKEN_DIR_ENV)
    tdir = Path(tdir_raw).expanduser() if tdir_raw else MANUAL
    names += [str(tdir / n) for n in _split(_get(env, TOKEN_NAMES_ENV))]
    out: list[Path] = []
    seen: set[str] = set()
    for n in names:
        p = Path(n).expanduser()
        if str(p) in seen:
            continue
        seen.add(str(p))
        out.append(p)
    return out


def load_drive_service(path: Path) -> Any | None:
    if not path.is_file():
        return None
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(path))
    scopes = set(creds.scopes or [])
    if not any("drive" in s for s in scopes):
        print(f"# skip {path.name}: Drive scope なし")
        return None
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def drive_search(svc: Any, *, space: str) -> list[dict[str, Any]]:
    q = " or ".join(f"name contains '{h}'" for h in ("loan", "借入", "tracker"))
    kwargs: dict[str, Any] = {
        "q": f"({q}) and trashed=false",
        "pageSize": 50,
        "fields": "files(id,name,mimeType,modifiedTime,size,parents,spaces)",
        "supportsAllDrives": True,
        "includeItemsFromAllDrives": True,
    }
    if space == "appDataFolder":
        kwargs["spaces"] = "appDataFolder"
        kwargs["q"] = "trashed=false"
    resp = svc.files().list(**kwargs).execute()
    # appDataFolder はアプリ専用領域なので名前で絞らず全部返す（従来どおり）
    return resp.get("files") or []


def download_file(svc: Any, file_id: str) -> bytes:
    from googleapiclient.http import MediaIoBaseDownload
    import io

    buf = io.BytesIO()
    req = svc.files().get_media(fileId=file_id)
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()


def normalize_loans(payload: Any) -> list[dict[str, Any]]:
    """loan-tracker の JSON 形が版で違っても、一覧配列を拾う。"""
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for key in ("loans", "items", "borrowings", "data", "records"):
            if isinstance(payload.get(key), list):
                rows = payload[key]
                break
        else:
            rows = [payload]
    else:
        return []

    out: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()
    for i, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        lid = str(raw.get("id") or raw.get("loanId") or f"row-{i}")
        name = raw.get("name") or raw.get("title") or raw.get("label") or lid
        lender = raw.get("lender") or raw.get("bank") or raw.get("institution")
        tags = raw.get("tags") or raw.get("categories") or []
        if isinstance(tags, str):
            tags = [tags]
        major = raw.get("categoryMajor") or raw.get("major") or raw.get("group")
        if not major and tags:
            for t in tags:
                if t in ("不動産", "プライベート", "#不動産", "#住宅"):
                    major = t.lstrip("#")
                    break
        def num(*keys: str) -> float | None:
            for k in keys:
                v = raw.get(k)
                if v is None or v == "":
                    continue
                try:
                    return float(v)
                except (TypeError, ValueError):
                    continue
            return None

        out.append(
            {
                "id": lid[:120],
                "name": str(name)[:200],
                "lender": (str(lender)[:120] if lender else None),
                "category_major": (str(major)[:80] if major else None),
                "tags": [str(t) for t in tags][:20],
                "principal_jpy": num("principal", "principalJpy", "amount", "originalAmount"),
                "balance_jpy": num("balance", "balanceJpy", "remaining", "currentBalance"),
                "monthly_payment_jpy": num("monthlyPayment", "monthly", "paymentMonthly"),
                "annual_payment_jpy": num("annualPayment", "yearlyPayment"),
                "rate_pct": num("rate", "interestRate", "ratePct"),
                "rate_type": raw.get("rateType") or raw.get("interestType"),
                "start_date": raw.get("startDate") or raw.get("contractStart"),
                "payoff_date": raw.get("payoffDate") or raw.get("endDate"),
                "payload": raw,
                "synced_at": now,
            }
        )
    return out


def discover(env: Mapping[str, str] | None = None, home: Path | None = None) -> dict[str, Any]:
    json_env = resolve_json_path(env, home)
    account = account_label(env)

    result: dict[str, Any] = {
        "app_url": app_url(env),
        "google_account": account,
        "where_data_lives": (
            "第一候補: LOAN_TRACKER_JSON_PATH（トラッカーからの JSON/CSV 書き出し）。"
            "無い場合のみ Drive / appDataFolder / GET /api/data を試す。"
        ),
        "fields_doc": str(DISCOVER),
        "inventory_doc": str(REPO / "docs" / "KURASHIFT_loan_inventory.md"),
        "visible_drive_search": [],
        "appdata_search": [],
        "json_path": json_env or None,
        "sheet_id": _get(env, "LOAN_TRACKER_SHEET_ID") or None,
        "folder_id": _get(env, "LOAN_TRACKER_DRIVE_FOLDER_ID") or None,
        "blocker": None,
    }
    json_path = result["json_path"]
    if json_path and Path(json_path).expanduser().is_file():
        result["blocker"] = None
        result["ready"] = "json_path"
        try:
            payload = json.loads(Path(json_path).expanduser().read_text(encoding="utf-8"))
            result["loan_count"] = len(normalize_loans(payload))
        except Exception as e:  # noqa: BLE001
            result["blocker"] = f"JSON 読取失敗: {type(e).__name__}: {redact(str(e), env)}"
            result.pop("ready", None)
        return result

    tokens = token_paths(env)
    any_drive = False
    for path in tokens:
        try:
            svc = load_drive_service(path)
        except Exception as e:  # noqa: BLE001
            print(f"# token {path.name}: {type(e).__name__}: {redact(str(e), env)}")
            continue
        if not svc:
            continue
        any_drive = True
        try:
            vis = drive_search(svc, space="drive")
            result["visible_drive_search"].append(
                {"token": path.name, "count": len(vis), "files": vis[:15]}
            )
        except Exception as e:  # noqa: BLE001
            result["visible_drive_search"].append(
                {"token": path.name, "error": f"{type(e).__name__}: {redact(str(e), env)}"}
            )
        try:
            hid = drive_search(svc, space="appDataFolder")
            result["appdata_search"].append(
                {"token": path.name, "count": len(hid), "files": hid[:15]}
            )
        except Exception as e:  # noqa: BLE001
            result["appdata_search"].append(
                {"token": path.name, "error": f"{type(e).__name__}: {redact(str(e), env)}"}
            )

    hits = []
    for block in result["visible_drive_search"] + result["appdata_search"]:
        hits.extend(block.get("files") or [])
    if hits:
        result["ready"] = "drive_files"
        result["picked"] = hits[0]
        return result
    if json_path:
        result["blocker"] = f"{JSON_PATH_ENV} のファイルが無い。トラッカーから書き出し直す。"
    elif not tokens:
        result["blocker"] = (
            f"JSON が無く、Drive のトークンも未設定。{JSON_PATH_ENV} に書き出し JSON を置くか、"
            f"{TOKEN_PATH_ENV} / {TOKEN_NAMES_ENV} を設定する（config/personal.example.env）。"
        )
    elif not any_drive:
        result["blocker"] = (
            f"トークンに Drive 権限がない。{account}で Drive 読取 OAuth するか、"
            f"アプリから JSON を書き出して {JSON_PATH_ENV} を渡す。"
        )
    else:
        result["blocker"] = (
            "Drive は読めたが loan-tracker のファイルが見つからない。"
            "アプリ専用領域は loan-tracker 自身の OAuth クライアントしか見えないことがある。"
            "その場合はアプリ画面から JSON/CSV 書き出し、またはログイン済み /api/data が必要。"
        )
    return result


def load_payload_from_discover(disc: dict[str, Any], env: Mapping[str, str] | None = None) -> Any:
    json_path = disc.get("json_path")
    if json_path and disc.get("ready") == "json_path":
        try:
            return json.loads(Path(json_path).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    picked = disc.get("picked")
    if not picked:
        return None
    file_id = picked.get("id")
    for path in token_paths(env):
        svc = load_drive_service(path)
        if not svc:
            continue
        try:
            raw = download_file(svc, file_id)
            return json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            continue
    return None


def run_imazan_preview(env: Mapping[str, str] | None = None) -> int:
    """イマザンを同期元にした時の行を出すだけ（書かない）。写し・sha256・形の確認は jarvis_imazan_source が行う。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import jarvis_imazan_source as imazan

    ns = argparse.Namespace(snapshot=None)
    result, payload, code = imazan.load_payload(ns, env)
    if code != 0 or payload is None:
        if result.get("message"):
            print(result["message"], file=sys.stderr)
        print("KURASHIFT_RESULT:" + json.dumps({"ok": False, "source": "imazan", **result}, ensure_ascii=False))
        return code or 2
    map_raw = (_env(env).get(imazan.ID_MAP_ENV) or "").strip()
    id_map = imazan.load_id_map(Path(map_raw).expanduser()) if map_raw else []
    rows = imazan.to_table_rows(payload, id_map)
    print(f"# source=imazan（下見・書かない） loans={len(rows)} sha256={str(result.get('sha256'))[:12]}")
    for row in rows[:12]:
        mark = "（対応表に無い）" if row["payload"].get("_imazan_unmapped") else ""
        print(f"  - {row['id']} {row['name']}{mark}")
    print("KURASHIFT_RESULT:" + json.dumps({"ok": True, "source": "imazan", "preview": len(rows)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="借入残高トラッカー → KURASHIFT 投影（読むだけ・--apply で Supabase に書く）")
    ap.add_argument("--discover", action="store_true", help="データの在りかを調べるだけ（書かない）")
    ap.add_argument("--dry-run", action="store_true", help="読んで件数を出すだけ（書かない・既定）")
    ap.add_argument("--apply", action="store_true", help="Supabase に upsert する")
    ap.add_argument(
        "--source",
        choices=SOURCES,
        default=DEFAULT_SOURCE,
        help="同期元。json=今まで（loans.json→Drive の名前検索）・既定。"
        "imazan=イマザンの元データを Drive のファイルIDで読む（下見だけ。--apply は別承認まで不可）",
    )
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        ap.error("--dry-run と --apply は同時に付けられない")
    if args.source == "imazan":
        if args.apply:
            ap.error("--source imazan の --apply は、同期元の切替の承認が出るまで使えない（下見は --dry-run）")
        return run_imazan_preview()
    if not args.apply and not args.discover:
        args.dry_run = True

    print(f"使用アカウント: {account_label()} / 借入残高トラッカー投影（JSON 第一候補）")
    disc = discover()
    shown = {k: v for k, v in disc.items() if k != "picked" or v}
    print(redact(json.dumps(shown, ensure_ascii=False, indent=2))[:8000])

    if args.discover and not args.apply and not args.dry_run:
        print(f"📎 loan_tracker: discover 完了。詳細 {DISCOVER}")
        return 0 if not disc.get("blocker") else 2

    if disc.get("blocker") and not disc.get("ready"):
        print("KURASHIFT_RESULT:" + json.dumps({"ok": False, "blocker": disc["blocker"]}, ensure_ascii=False))
        print(f"取得失敗: {disc['blocker']}", file=sys.stderr)
        return 2

    payload = load_payload_from_discover(disc)
    if payload is None:
        msg = "ファイルは見つかったが中身を読めない／JSON パス未設定"
        print("KURASHIFT_RESULT:" + json.dumps({"ok": False, "blocker": msg}, ensure_ascii=False))
        print(f"取得失敗: {msg}", file=sys.stderr)
        return 2

    loans = normalize_loans(payload)
    print(f"# normalized loans={len(loans)}")
    for row in loans[:8]:
        print(f"  - {row.get('category_major') or '-'} {row.get('lender') or '-'} {row['name']} 残高={row.get('balance_jpy')}")

    if args.dry_run and not args.apply:
        print("📎 loan_tracker: dry-run（--apply で投影）")
        return 0

    sb = sb_client()
    upserted = 0
    for row in loans:
        sb.table("kurashift_loan_tracker_loans").upsert(row).execute()
        upserted += 1
    print(f"📎 loan_tracker: upserted={upserted}")
    print("KURASHIFT_RESULT:" + json.dumps({"ok": True, "upserted": upserted}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
