#!/usr/bin/env python3
"""借入残高チェッカー（イマザン）→ KURASHIFT の借入の表へ同期（イマザン側は読むだけ・書かない）。

正本はイマザン（Drive の元データ loan-tracker-data.json）。loans.json（OneDrive の書き出し）は旧版で、
--source json を明示した時だけ使う（2027-01-02 切替・アイテム862）。

何をする（--source imazan・既定）:
  1. イマザンの元データを Drive のファイルIDで読む（scripts/jarvis_imazan_source.py。写し・sha256・形の確認）。
  2. 借入IDの対応表（IMAZAN_ID_MAP_PATH）で結んだ本番表の行だけ、イマザンが持ち主の列を差し替える
     （名前・貸し手・元本・金利・金利の種類・開始日・完済日・月額＝次に来る回の額・年額）。
     payload は丸ごと置き換えず、イマザン由来の鍵（回数・初回日・金利の履歴など）だけ差し替える。
     根拠・試算の印・使途・予算枠・区分（category_major・tags）は KURASHIFT の持ち物なので書かない。
     payload.sync に source=imazan・写しの sha256・取った時刻を入れ、synced_at を更新する。
  3. 対応表に無い行・scope=asset_side の行は触らない（消さない）。イマザンにだけある借入は知らせるだけ。
  4. 残高（balance_jpy）は、イマザンの画面と同じ計算の「今日（日本時間）までに来た最後の回の後の残高」で書く
     （実績の行があればそこから続ける）。payload.balance・payload.asOf も同じ値にし、
     payload.sync.balance に source=imazan_calc・as_of（何日時点）・last_payment_date・last_actual_date（実績の最終日）を入れる。
     計算できない借入と、止める一覧（対応表の balance_hold か --hold-balance）の借入は残高を書かず、
     「残高を書かない」として一覧に出す（payload.sync.balance.source=kurashift_kept）。

引数:
  （なし）/ --dry-run  下見。欄ごとの前→後を出すだけ（書かない）
  --apply --confirm-sha <sha256>  書く。下見で見た写しと違えば止める（終了 4）。書く前の行を
               IMAZAN_SNAPSHOT_DIR/table_backup_<時刻>.json（600）に残す
  --restore <table_backup_*.json> [--apply]  残した行に戻す（--apply を付けた時だけ書く）
  --snapshot P   Drive ではなく手元の写しを読む（下見・やり直し用）
  --as-of YYYY-MM-DD  残高を何日時点で計算するか（既定は今日・日本時間）
  --hold-balance ID   この本番表の行の残高を書かない（何度でも付けられる。対応表の balance_hold と同じ）
  --table-json P 下見で本番表の行を JSON から読む（--apply では使えない）
  --source json  旧版: loans.json → 無ければ Drive を名前で探す → --apply で upsert
  --discover     旧版 loans.json の在りかを調べるだけ（書かない）

出力:
  標準出力に前→後の一覧と件数。最後の行は "KURASHIFT_RESULT:{...}"。
  終了コード 0=成功 / 2=データ・設定が無い・読めない / 3=イマザンの形が想定と違う（止めた）/ 4=写しが下見と違う。

必要な設定（環境変数。値はログに出さない。型は config/personal.example.env）:
  imazan: IMAZAN_DRIVE_FILE_ID・IMAZAN_DRIVE_TOKEN_PATH・IMAZAN_SNAPSHOT_DIR・IMAZAN_ID_MAP_PATH
          （詳しくは scripts/jarvis_imazan_source.py の冒頭）
  json（旧版）:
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
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY  本番表を読む・書く時（imazan の下見で --table-json が無い時も SELECT に使う）

画面: ブラウザも Selenium も使わない（ファイル読み・Drive API・Supabase API だけ）。
  画面のない Mac・SSH でもそのまま動く。Drive を使う時だけ google-api-python-client が要る。
定時: 新しい定時は作らない。KURASHIFT のジョブ re_sync_loan_tracker は引数なし＝下見のまま。

実行例:
  cd <リポの根> && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py                      # 下見
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --apply --confirm-sha <下見の sha256>
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --restore ~/.jarvis_reports/imazan_snapshots/table_backup_<時刻>.json --apply
  python3 scripts/jarvis_kurashift_loan_tracker_sync.py --source json --dry-run   # 旧版

テスト: scripts/tests/test_kurashift_loan_tracker_sync.py（通信・画面なし、架空のデータだけ）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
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
# 同期元。正本はイマザン（Drive の元データ）。loans.json は旧版で --source json を明示した時だけ（2027-01-02 松野さん・アイテム862）
SOURCES = ("imazan", "json")
DEFAULT_SOURCE = "imazan"
TABLE = "kurashift_loan_tracker_loans"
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


def _imazan_module():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import jarvis_imazan_source as imazan

    return imazan


def _fmt(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return "（空）" if v is None else str(v)


def print_plan(plan: dict, *, show_payload: bool = True) -> None:
    for u in plan["updates"]:
        head = f"- {u['table_id']}"
        if not u["changes"] and not u["payload_changes"]:
            print(f"{head}: 変わらない（synced_at と同期の印だけ）")
            continue
        print(f"{head}:")
        for k, c in u["changes"].items():
            print(f"    {k}: {_fmt(c['before'])} → {_fmt(c['after'])}")
        if show_payload:
            for k, c in u["payload_changes"].items():
                print(f"    payload.{k}: {json.dumps(c['before'], ensure_ascii=False)} → {json.dumps(c['after'], ensure_ascii=False)}")
    for b in plan["balance_checks"]:
        mark = "同じ" if b["same"] else "書き替える"
        print(
            f"# 残高（{plan.get('balance_as_of')} 時点・イマザンの計算） {b['table_id']}: 本番表 {_fmt(b['table'])} → "
            f"{_fmt(b['imazan'])}（{mark}・最後の回 {b.get('last_payment_date') or 'まだ無い'}・実績の最終日 {b.get('last_actual_date') or '無い'}）"
        )
    for n in plan.get("not_computed", []):
        print(f"! 残高を書かない {n['table_id']}: {n['reason']}（本番表 {_fmt(n['table'])} のまま・計算なら {_fmt(n['computed'])}）")
    for n in plan["new_in_imazan"]:
        print(f"! イマザンにだけある借入（書かない・対応表に足すか決める）: {n['imazan_id']} {n.get('name') or ''}")
    for m in plan["missing"]:
        print(f"! 対応表にあるが{m['missing']}に無い: {m['table_id']} / {m['imazan_id']}")
    for t in plan["untouched"]:
        print(f"# 触らない: {t['table_id']}（{t['reason']}）")


def backup_rows(rows: list, sdir: Path, *, stamp: str | None = None) -> Path:
    """書く前の行をそのまま残す（600）。--restore で戻せる形。"""
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    sdir.mkdir(parents=True, exist_ok=True)
    path = sdir / f"table_backup_{stamp}.json"
    path.write_text(
        json.dumps({"table": TABLE, "taken_at": stamp, "rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def sha_matches(confirm: str | None, actual: str | None) -> bool:
    """下見で見た写しの sha256（全部か、先頭12文字以上）と、今回の写しが同じか。"""
    c = (confirm or "").strip().lower()
    return bool(actual) and len(c) >= 12 and str(actual).lower().startswith(c)


def run_restore(path: Path, *, apply: bool) -> int:
    data = json.loads(path.expanduser().read_text(encoding="utf-8"))
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        print(f"戻す行が無い: {path}", file=sys.stderr)
        return 2
    ids = [str(r.get("id")) for r in rows]
    print(f"# 戻す（{'書く' if apply else '下見・書かない'}）: {len(rows)} 行 ← {path.name}")
    for i in ids:
        print(f"  - {i}")
    if not apply:
        print("KURASHIFT_RESULT:" + json.dumps({"ok": True, "restore_preview": len(rows)}, ensure_ascii=False))
        return 0
    sb = sb_client()
    for r in rows:
        values = {k: v for k, v in r.items() if k != "id"}
        sb.table(TABLE).update(values).eq("id", r["id"]).execute()
    print("KURASHIFT_RESULT:" + json.dumps({"ok": True, "restored": len(rows)}, ensure_ascii=False))
    return 0


def run_imazan(args: argparse.Namespace, env: Mapping[str, str] | None = None) -> int:
    """イマザン（Drive の元データ）を同期元にする。下見は欄ごとの前→後、--apply は対応表で結んだ行だけ書く。"""
    imazan = _imazan_module()
    if args.apply and not args.confirm_sha:
        print("--apply には --confirm-sha <下見で見た写しの sha256> が要る", file=sys.stderr)
        return 2
    if args.apply and args.table_json:
        print("--apply では --table-json を使えない（書く前の値は本番表から読む）", file=sys.stderr)
        return 2
    as_of = None
    if getattr(args, "as_of", None):
        try:
            as_of = date.fromisoformat(args.as_of)
        except ValueError:
            print("--as-of は YYYY-MM-DD で", file=sys.stderr)
            return 2
    result, payload, code = imazan.load_payload(argparse.Namespace(snapshot=args.snapshot), env)
    if code != 0 or payload is None:
        if result.get("message"):
            print(result["message"], file=sys.stderr)
        print("KURASHIFT_RESULT:" + json.dumps({"ok": False, "source": "imazan", **result}, ensure_ascii=False))
        return code or 2
    sha = str(result.get("sha256") or "")
    if args.apply and not sha_matches(args.confirm_sha, sha):
        msg = f"写しが下見と違う（今回 {sha[:12]}・指定 {str(args.confirm_sha)[:12]}）。書かずに止めた。下見をやり直して"
        print(msg, file=sys.stderr)
        print("KURASHIFT_RESULT:" + json.dumps({"ok": False, "source": "imazan", "reason": "sha_mismatch", "sha256": sha}, ensure_ascii=False))
        return 4
    map_raw = (_env(env).get(imazan.ID_MAP_ENV) or "").strip()
    if not map_raw:
        print(f"{imazan.ID_MAP_ENV} が未設定（対応表が無いと、どの行に書くか決められない）", file=sys.stderr)
        return 2
    id_map = imazan.load_id_map(Path(map_raw).expanduser())
    try:
        table_rows = imazan.read_table_rows(Path(args.table_json).expanduser() if args.table_json else None)
    except SystemExit as e:
        print(f"本番表を読めない: {e}", file=sys.stderr)
        return 2
    plan = imazan.build_sync_plan(
        payload,
        table_rows,
        id_map,
        sha256=sha,
        fetched_at=result.get("fetched_at"),
        on=as_of,
        hold_balance=set(args.hold_balance or []),
    )
    mode = "書く" if args.apply else "下見・書かない"
    print(f"# source=imazan（{mode}） 写し sha256={sha} 取った時刻={result.get('fetched_at')}")
    print_plan(plan)
    summary = {
        "ok": True,
        "source": "imazan",
        "sha256": sha,
        "updates": len(plan["updates"]),
        "changed": sum(1 for u in plan["updates"] if u["changes"] or u["payload_changes"]),
        "new_in_imazan": len(plan["new_in_imazan"]),
        "balance_as_of": plan["balance_as_of"],
        "balance_written": sum(1 for u in plan["updates"] if "balance_jpy" in u["values"]),
        "balance_not_computed": len(plan["not_computed"]),
        "untouched": len(plan["untouched"]),
        "missing": len(plan["missing"]),
    }
    if not args.apply:
        print(f"📎 loan_tracker: 下見（書くなら --apply --confirm-sha {sha}）")
        print("KURASHIFT_RESULT:" + json.dumps(summary, ensure_ascii=False))
        return 0
    targets = {u["table_id"] for u in plan["updates"]}
    before = [r for r in table_rows if str(r.get("id")) in targets]
    backup = backup_rows(before, imazan.snapshot_dir(env))
    print(f"# 書く前の行を残した: {backup}（戻す: --restore {backup} --apply）")
    sb = sb_client()
    written = 0
    for u in plan["updates"]:
        sb.table(TABLE).update(u["values"]).eq("id", u["table_id"]).execute()
        written += 1
    print(f"📎 loan_tracker: source=imazan updated={written}")
    print("KURASHIFT_RESULT:" + json.dumps({**summary, "updated": written, "backup": str(backup)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="借入残高トラッカー → KURASHIFT 投影（読むだけ・--apply で Supabase に書く）")
    ap.add_argument("--discover", action="store_true", help="データの在りかを調べるだけ（書かない）")
    ap.add_argument("--dry-run", action="store_true", help="読んで件数を出すだけ（書かない・既定）")
    ap.add_argument("--apply", action="store_true", help="Supabase に書く（imazan は --confirm-sha が要る）")
    ap.add_argument(
        "--source",
        choices=SOURCES,
        default=DEFAULT_SOURCE,
        help="同期元。imazan=イマザンの元データを Drive のファイルIDで読む（既定・正本）。"
        "json=旧版の loans.json（明示した時だけ）",
    )
    ap.add_argument("--confirm-sha", help="imazan の --apply で必須。下見で見た写しの sha256（先頭12文字以上）")
    ap.add_argument("--snapshot", help="imazan: Drive ではなく手元の写しを読む（下見・やり直し用）")
    ap.add_argument("--as-of", help="imazan: 残高を何日時点で計算するか（YYYY-MM-DD・既定は今日の日本時間）")
    ap.add_argument("--hold-balance", action="append", help="imazan: この本番表の行の残高を書かない（何度でも）")
    ap.add_argument("--table-json", help="imazan の下見: 本番表の行を JSON から読む（--apply では使えない）")
    ap.add_argument("--restore", help="imazan の --apply の前に残した table_backup_*.json で戻す（--apply を付けた時だけ書く）")
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        ap.error("--dry-run と --apply は同時に付けられない")
    if args.restore:
        return run_restore(Path(args.restore), apply=args.apply)
    if args.source == "imazan" and not args.discover:
        return run_imazan(args)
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
        sb.table(TABLE).upsert(row).execute()
        upserted += 1
    print(f"📎 loan_tracker: upserted={upserted}")
    print("KURASHIFT_RESULT:" + json.dumps({"ok": True, "upserted": upserted}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
