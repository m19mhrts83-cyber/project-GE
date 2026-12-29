#!/usr/bin/env python3
"""KURASHIFT の申告まわり: 個人の弥生 CSV の下書き、証憑（PDF など）の取り込み、申告結果 KPI の登録。

何をする物か（1回に1つ選ぶ）
------------
  --build-csv               個人。Zaim の年間サマリー CSV → 弥生取り込み用 CSV の下書き（弥生への本登録はしない）
  --ingest-mail             法人。税理士から届いたメールの添付を Gmail から保存し、証憑として登録（--scope corporate が要る）
  --ingest-manual-dir       個人。evidence/inbox に置いた PDF・画像を証憑として登録（inbox から移す）
  --ingest-filed-returns    KPI カタログの source_pdf（と、同じ場所の収支内訳書）を証憑として登録
  --export-evidence         証憑1件（--evidence-id）を、その証憑の区分・年度の export/ へ写す
  --sync-storage            登録済みの証憑を、画面のプレビュー用 Storage へ上げる
  --import-metrics-catalog  KPI カタログ（YAML）を一括登録
  --upsert-metrics          KPI を1年分だけ登録（--metrics-json はフラグより優先。書かなかった項目は消さない）
  --check-config            設定だけ見る（ネット・DB なし。秘密と宛先は有無だけ）

使い方（~/selenium_env/venv/bin/python で動かす。pyyaml、DB を使う時は supabase、
メールの時は google-api-python-client も要る）
------
  python scripts/jarvis_kurashift_tax.py --check-config
  python scripts/jarvis_kurashift_tax.py --build-csv --year 2026 --dry-run
  python scripts/jarvis_kurashift_tax.py --ingest-mail --scope corporate --year 2026 --dry-run
どれも先に --dry-run で試せる（ファイル・DB・Storage に書かない。--sync-storage だけは DB を読む）。
ふだんは KURASHIFT の画面 /tax → job → jarvis_kurashift_job_worker.py が呼ぶ。
年の省略時: 個人は 4〜12月=当年・1〜3月=前年。法人は 1〜8月=当年5月期・9〜12月=翌年5月期（5月決算が前提。画面側も同じ）。

出力: 標準出力に JSON と、worker が読む KURASHIFT_RESULT:{JSON}。終了コード 0=成功／1=設定・入力の誤り
ファイル: <個人の置き場>/<年>/（yayoi_personal_<年>.csv・evidence・export）、<法人の置き場>/<年>/（同）
DB: kurashift_tax_cases・kurashift_tax_evidence・kurashift_tax_year_metrics、Storage: kurashift-tax

設定（見本は config/jarvis_kurashift_tax.example.env。値は .env.jarvis_private に書き、リポには書かない）
- JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY   DB と Storage。--build-csv だけは無くても CSV を作る
- KURASHIFT_TAX_ACCOUNTANT_FROM   --ingest-mail で必須。税理士の差出人（メールかドメイン。カンマ区切り）
任意
- KURASHIFT_LIFEPLAN_TAX_DIR   税フォルダ（jarvis_kurashift_lifeplan.py と共用）。無ければ
      JARVIS_ONEDRIVE_ROOT（無ければ $HOME の OneDrive）/215_神・大家さん倶楽部/50_税金,確定申告
- KURASHIFT_TAX_PERSONAL_DIR   個人の置き場。無ければ OneDrive の従来の場所
- KURASHIFT_TAX_CORPORATE_DIR  法人の置き場。無ければ税フォルダの直下で kurashift/ を持つフォルダ（1つだけの時）
- KURASHIFT_TAX_GMAIL_TOKEN    Gmail のトークン。無ければ GMAIL_ADMIN_TOKEN_PATH、
      それも無ければマニュアルフォルダの token_livingsupport.json → token.json
- KURASHIFT_TAX_GMAIL_CREDENTIALS   OAuth の credentials.json。無ければマニュアルフォルダの物
- KURASHIFT_TAX_ACCOUNT_MAP    Zaim のカテゴリ → 弥生の勘定の表。無ければ config/kurashift_tax_account_map.yaml
- KURASHIFT_TAX_CATALOG        KPI カタログ（--catalog が優先）。無ければ非公開リポの同名ファイル（詳細は docs/Trade_Desk.md）
                               （書き方の見本は config/kurashift_tax_year_metrics.example.yaml）
環境変数 → JARVIS_ENV_FILE のファイル → リポ直下の .env.jarvis_private → ~/git-repos/.env.jarvis_private の順に探す
（jarvis_personal_config）。先に source しなくても動く。

画面: ブラウザは使わない。ロック中や SSH でも動く（Gmail のトークンが切れた時の再同意だけは人が画面で行う）。

テスト: python -m unittest scripts/tests/test_jarvis_kurashift_tax.py（ネット・本物の設定・DB なし）
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import mimetypes
import re
import shutil
import sys
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from jarvis_personal_config import personal_value  # noqa: E402

MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
# OneDrive の根からの場所（個人の値ではなく、フォルダ構成の約束）
TAX_DIR_REL = Path("215_神・大家さん倶楽部") / "50_税金,確定申告"
PERSONAL_DIR_REL = Path("215_神・大家さん倶楽部") / "C2_ルーティン作業" / "27_確定申告_個人" / "kurashift"
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
# メールアドレスかドメインだけ。空白や括弧で Gmail の検索式を変えられないようにする
SENDER_RE = re.compile(r"[A-Za-z0-9._%+-]+(@[A-Za-z0-9.-]+)?")
STORAGE_BUCKET = "kurashift-tax"


def setting(key: str) -> str:
    try:
        return personal_value(key).strip()
    except ValueError:
        raise SystemExit(f"{key} を読めません（引用符の閉じ忘れなど）") from None


def path_setting(key: str) -> Path | None:
    raw = setting(key)
    return Path(raw).expanduser() if raw else None


def onedrive_root() -> Path:
    return path_setting("JARVIS_ONEDRIVE_ROOT") or (
        Path.home() / "Library" / "CloudStorage" / "OneDrive-個人用"
    )


def tax_dir() -> Path:
    return path_setting("KURASHIFT_LIFEPLAN_TAX_DIR") or onedrive_root() / TAX_DIR_REL


def personal_dir() -> Path:
    return path_setting("KURASHIFT_TAX_PERSONAL_DIR") or onedrive_root() / PERSONAL_DIR_REL


def corporate_dir() -> Path:
    explicit = path_setting("KURASHIFT_TAX_CORPORATE_DIR")
    if explicit:
        return explicit
    hits = sorted(p for p in tax_dir().glob("*/kurashift") if p.is_dir())
    if len(hits) != 1:
        raise SystemExit(
            f"法人の置き場を決められません（税フォルダの直下で kurashift/ を持つフォルダが {len(hits)} 件）。"
            "KURASHIFT_TAX_CORPORATE_DIR を設定してください"
        )
    return hits[0]


def accountant_senders() -> list[str]:
    senders = [x.strip() for x in setting("KURASHIFT_TAX_ACCOUNTANT_FROM").split(",") if x.strip()]
    if not senders:
        raise SystemExit(
            "KURASHIFT_TAX_ACCOUNTANT_FROM（税理士の差出人）が未設定です。見本: config/jarvis_kurashift_tax.example.env"
        )
    if not all(SENDER_RE.fullmatch(x) for x in senders):
        raise SystemExit("KURASHIFT_TAX_ACCOUNTANT_FROM はメールアドレスかドメインをカンマ区切りで書いてください")
    return senders


def check_config() -> dict:
    """設定の確認。秘密と宛先は有無だけを出す。"""
    paths: dict[str, Any] = {
        "tax_dir": tax_dir(),
        "personal_dir": personal_dir(),
        "gmail_credentials": gmail_paths()[0],
        "gmail_token": gmail_paths()[1],
        "account_map": account_map_path(),
        "catalog": catalog_path(""),
    }
    problems: list[str] = []
    for name, fn in (("corporate_dir", corporate_dir), ("accountant_from", accountant_senders)):
        try:
            value = fn()
            if name == "corporate_dir":
                paths[name] = value
        except SystemExit as e:
            problems.append(str(e))
    out = {
        "action": "check_config",
        **{k: "設定あり" if setting(k) else "未設定" for k in (*SUPABASE_KEYS, "KURASHIFT_TAX_ACCOUNTANT_FROM")},
        "paths": {k: {"path": str(p), "exists": p.exists()} for k, p in paths.items()},
        "problems": problems,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def emit_result(obj: dict) -> None:
    print("KURASHIFT_RESULT:" + json.dumps(obj, ensure_ascii=False))


def guess_mime(name: str) -> str:
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def storage_key(scope: str, year: int, evidence_id: str, filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if not re.match(r"^\.[a-z0-9]{1,8}$", ext or ""):
        ext = ""
    return f"{scope}/{year}/{evidence_id}{ext}"


def upload_evidence_bytes(sb: Any, key: str, data: bytes, mime: str) -> str | None:
    try:
        sb.storage.from_(STORAGE_BUCKET).upload(
            key,
            data,
            file_options={"content-type": mime, "upsert": "true"},
        )
        return key
    except Exception as e:  # noqa: BLE001
        print(f"# storage upload skip {key}: {e}", flush=True)
        return None


def insert_evidence_row(sb: Any, row: dict, file_path: Path | None, blob: bytes | None) -> str | None:
    """DB 行を作り、可能なら Storage にも上げてプレビューできるようにする。"""
    ins = sb.table("kurashift_tax_evidence").insert(row).execute()
    eid = ((ins.data or [{}])[0] or {}).get("id")
    if not eid:
        return None
    data = blob
    if data is None and file_path and file_path.exists():
        data = file_path.read_bytes()
    name = row.get("original_filename") or (file_path.name if file_path else "file")
    if data is not None:
        key = storage_key(str(row.get("scope") or "personal"), int(row["fiscal_year"]), eid, str(name))
        uploaded = upload_evidence_bytes(sb, key, data, guess_mime(str(name)))
        if uploaded:
            sb.table("kurashift_tax_evidence").update({"storage_path": uploaded}).eq("id", eid).execute()
    return eid


def sync_storage(dry_run: bool) -> dict:
    """既存の stored_path を Storage に上げてプレビュー可能にする。"""
    sb = sb_client()
    if not sb:
        raise SystemExit("JARVIS_SUPABASE_* required")
    rows = (
        sb.table("kurashift_tax_evidence")
        .select("id, fiscal_year, scope, stored_path, original_filename, storage_path")
        .execute()
        .data
        or []
    )
    out: dict[str, Any] = {"action": "sync_storage", "checked": len(rows), "uploaded": 0, "skipped": 0, "failed": 0, "missing": []}
    for row in rows:
        if row.get("storage_path"):
            out["skipped"] += 1
            continue
        src = Path(row.get("stored_path") or "")
        if not src.is_file():  # stored_path が空だと Path(".") になるので exists では足りない
            out["missing"].append(row.get("stored_path") or f"(stored_path なし) {row['id']}")
            continue
        if dry_run:
            out["uploaded"] += 1
            continue
        key = storage_key(
            str(row.get("scope") or "personal"),
            int(row["fiscal_year"]),
            str(row["id"]),
            str(row.get("original_filename") or src.name),
        )
        uploaded = upload_evidence_bytes(sb, key, src.read_bytes(), guess_mime(src.name))
        if uploaded:
            sb.table("kurashift_tax_evidence").update({"storage_path": uploaded}).eq("id", row["id"]).execute()
            out["uploaded"] += 1
        else:
            out["failed"] += 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def year_dir(year: int, scope: str = "personal") -> Path:
    if scope == "corporate":
        return corporate_dir() / str(year)
    return personal_dir() / str(year)


def default_year(scope: str = "personal") -> int:
    today = date.today()
    if scope == "corporate":
        return today.year if today.month <= 8 else today.year + 1
    return today.year - 1 if today.month <= 3 else today.year


def sb_client() -> Any | None:
    url, key = (setting(k) for k in SUPABASE_KEYS)
    if not url or not key:
        return None
    from supabase import create_client

    return create_client(url, key)


def account_map_path() -> Path:
    return path_setting("KURASHIFT_TAX_ACCOUNT_MAP") or REPO / "config" / "kurashift_tax_account_map.yaml"


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as e:
        raise SystemExit(f"PyYAML が必要です: {e}") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise SystemExit(f"YAML を読めません: {path}（{type(e).__name__}）") from None
    if not isinstance(data, dict):
        raise SystemExit(f"YAML の一番外側は「項目: 値」の形で書いてください: {path}")
    return data


def load_account_map() -> dict[str, Any]:
    path = account_map_path()
    data = load_yaml(path)
    accounts = data.get("accounts")
    if not isinstance(accounts, dict) or not accounts:
        raise SystemExit(f"accounts（カテゴリ: 勘定）がありません: {path}")
    return {
        "accounts": {str(k): str(v) for k, v in accounts.items()},
        "exclude_prefixes": tuple(str(x) for x in data.get("exclude_prefixes") or []),
        "exclude_contains": tuple(str(x) for x in data.get("exclude_contains") or []),
    }


def account_for(cat: str, amap: dict[str, Any]) -> str | None:
    """カテゴリ → 弥生の勘定。除外・該当なしは None。表の名前で始まるカテゴリも拾う（長い名前が優先）。"""
    if cat.startswith(amap["exclude_prefixes"]) or any(x in cat for x in amap["exclude_contains"]):
        return None
    hits = [k for k in amap["accounts"] if cat.startswith(k)]
    return amap["accounts"][max(hits, key=len)] if hits else None


def parse_yen_cell(raw: str) -> int:
    s = (raw or "").strip().replace(",", "").replace("円", "")
    if not s:
        return 0
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


def find_zaim_summary(year: int) -> Path | None:
    year_dir_path = tax_dir() / f"{year}年度"
    exact = year_dir_path / f"Zaim_ライフプラン_サマリー_{year}年度.csv"
    if exact.is_file():
        return exact
    if year_dir_path.is_dir():
        for p in sorted(year_dir_path.glob("Zaim*サマリー*.csv")):
            return p
    return None


def build_csv(year: int, dry_run: bool) -> dict:
    d = year_dir(year)
    path = d / f"yayoi_personal_{year}.csv"
    amap = load_account_map()
    summary = find_zaim_summary(year)
    rows: list[list[str]] = [
        ["日付", "借方勘定科目", "借方金額", "貸方勘定科目", "貸方金額", "摘要", "スコープ"],
    ]
    mapped = 0
    skipped: list[str] = []

    if summary and summary.is_file():
        with summary.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                cat = (r.get("カテゴリ") or "").strip()
                if not cat or cat.startswith("合計"):
                    continue
                expense = parse_yen_cell(r.get("支出（円）") or r.get("支出") or "0")
                if expense <= 0:
                    continue
                account = account_for(cat, amap)
                if not account:
                    skipped.append(cat)
                    continue
                rows.append(
                    [
                        f"{year}-12-31",
                        account,
                        str(expense),
                        "事業主借",
                        str(expense),
                        f"Zaim年間 {cat}",
                        "personal",
                    ]
                )
                mapped += 1
    else:
        rows.append(
            [
                f"{year}-01-01",
                "普通預金",
                "0",
                "事業主借",
                "0",
                "Zaimサマリー未検出 — 手動で差し替え",
                "personal",
            ]
        )

    out: dict[str, Any] = {
        "action": "build_csv",
        "fiscal_year": year,
        "path": str(path),
        "scope": "personal",
        "source": str(summary) if summary else None,
        "mapped_rows": mapped,
        "skipped_categories": skipped[:30],
        "note": (
            "個人のみ。19不動産・会社費用は除外。"
            "勘定マップは検証で直すドラフト。弥生本登録は承認後。"
        ),
        "register": False,
    }
    keep_existing = mapped == 0 and path.exists()
    if keep_existing:
        out["note"] = "Zaim サマリーから1行も作れないため、既存の CSV と案件の状態はそのまま残す。"
    if dry_run or keep_existing:
        out["dry_run"] = dry_run
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    d.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    out["artifacts"] = [{"kind": "yayoi_csv", "path": str(path)}]

    sb = sb_client()
    if sb:
        title = f"個人申告 {year}"
        existing = (
            sb.table("kurashift_tax_cases")
            .select("id, status")
            .eq("fiscal_year", year)
            .eq("title", title)
            .limit(1)
            .execute()
            .data
        )
        row = {
            "fiscal_year": year,
            "title": title,
            "status": "csv_ready" if mapped else "draft",
            "scope": "personal",
            "csv_path": str(path),
            "notes": f"mapped={mapped} from Zaim summary; register=false",
            "updated_at": now_iso(),
        }
        if existing:
            if existing[0].get("status") in ("registered", "closed"):
                del row["status"]  # 登録済み・完了を、CSV の作り直しで戻さない
            sb.table("kurashift_tax_cases").update(row).eq("id", existing[0]["id"]).execute()
        else:
            sb.table("kurashift_tax_cases").insert(row).execute()
        out["tax_case_upserted"] = True

    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def gmail_paths() -> tuple[Path, Path]:
    cred = path_setting("KURASHIFT_TAX_GMAIL_CREDENTIALS") or MANUAL / "credentials.json"
    tok = path_setting("KURASHIFT_TAX_GMAIL_TOKEN") or path_setting("GMAIL_ADMIN_TOKEN_PATH")
    if not tok:
        tok = MANUAL / "token_livingsupport.json"
        if not tok.is_file():
            tok = MANUAL / "token.json"
    return cred, tok


def resolve_gmail_paths() -> tuple[Path, Path]:
    cred, tok = gmail_paths()
    if not cred.is_file() or not tok.is_file():
        raise SystemExit(f"Gmail credentials/token がありません: {cred} / {tok}")
    return cred, tok


def gmail_service():
    sys.path.insert(0, str(MANUAL))
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    from gmail_api_scopes import GMAIL_SCOPES_215 as SCOPES

    cred_path, token_path = resolve_gmail_paths()
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            from jarvis_google_token_save import save_creds_keep_scopes
            save_creds_keep_scopes(token_path, creds)
        else:
            raise SystemExit(f"token 無効・再同意が必要: {token_path}")
    return build("gmail", "v1", credentials=creds), token_path


def header_map(headers: list[dict]) -> dict[str, str]:
    return {h.get("name", "").lower(): h.get("value", "") for h in headers or []}


def collect_attachment_parts(payload: dict) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []

    def walk(p: dict) -> None:
        filename = (p.get("filename") or "").strip()
        body = p.get("body") or {}
        if filename and body.get("attachmentId"):
            found.append({"filename": filename, "attachmentId": body["attachmentId"]})
        for child in p.get("parts") or []:
            walk(child)

    walk(payload or {})
    return found


def sanitize_filename(name: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip() or "attachment.bin"
    return name[:180]


def ensure_tax_case(sb: Any, year: int, scope: str = "personal") -> str | None:
    title = f"個人確定申告 {year}" if scope == "personal" else f"法人確定申告 {year}年5月期"
    rows = (
        sb.table("kurashift_tax_cases")
        .select("id")
        .eq("fiscal_year", year)
        .eq("scope", scope)
        .eq("title", title)
        .limit(1)
        .execute()
        .data
    )
    if rows:
        return rows[0]["id"]
    res = (
        sb.table("kurashift_tax_cases")
        .insert(
            {
                "fiscal_year": year,
                "title": title,
                "status": "draft",
                "scope": scope,
                "notes": "auto from tax mail ingest",
                "updated_at": now_iso(),
            }
        )
        .execute()
    )
    return (res.data or [{}])[0].get("id")


def mail_query(year: int, senders: list[str]) -> str:
    """year = N年5月期。決算報告メールは概ね同年5〜12月に届く（10月で切ると遅延便を落とす）。"""
    who = " OR ".join(f"from:{x}" for x in senders)
    return (
        f"({who}) "
        "(filename:pdf OR subject:決算 OR subject:申告書 OR subject:法人税) "
        f"after:{year}/5/1 before:{year + 1}/1/1"
    )


def ingest_mail(year: int, dry_run: bool, limit: int, scope: str = "personal") -> dict:
    """法人のみ。税理士から届いた添付を Gmail から取り込む。個人は対象外。"""
    if scope != "corporate":
        out = {
            "ok": False,
            "action": "ingest_mail",
            "fiscal_year": year,
            "scope": scope,
            "error": "個人の税理士メール取込は廃止。法人（corporate）のみ。",
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out
    query = mail_query(year, accountant_senders())
    store = year_dir(year, scope) / "evidence"
    out: dict[str, Any] = {
        "action": "ingest_mail",
        "fiscal_year": year,
        "scope": scope,
        "gmail_query": mail_query(year, ["（設定の差出人）"]),
        "store_dir": str(store),
    }

    if dry_run:
        out["dry_run"] = True
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    service, token_path = gmail_service()
    out["token"] = token_path.name
    store.mkdir(parents=True, exist_ok=True)

    listed = (
        service.users()
        .messages()
        .list(userId="me", q=query, maxResults=limit)
        .execute()
    )
    messages = listed.get("messages") or []
    sb = sb_client()
    case_id = ensure_tax_case(sb, year, scope) if sb else None
    saved: list[dict[str, Any]] = []

    for m in messages:
        mid = m["id"]
        full = (
            service.users()
            .messages()
            .get(userId="me", id=mid, format="full")
            .execute()
        )
        headers = header_map((full.get("payload") or {}).get("headers") or [])
        subject = headers.get("subject") or ""
        date_hdr = headers.get("date") or ""
        received_at = None
        try:
            received_at = parsedate_to_datetime(date_hdr).isoformat()
        except Exception:  # noqa: BLE001
            received_at = None

        # 登録済みの添付は飛ばす。途中で止まったメールは、残りの添付だけ取り直す
        done: set[str] = set()
        if sb:
            done = {
                x.get("original_filename") or ""
                for x in sb.table("kurashift_tax_evidence")
                .select("original_filename")
                .eq("gmail_message_id", mid)
                .execute()
                .data
                or []
            }

        parts = collect_attachment_parts(full.get("payload") or {})
        if all(p["filename"] in done for p in parts):
            continue

        files: list[str] = []
        for i, part in enumerate(parts):
            if part["filename"] in done:
                continue
            att = (
                service.users()
                .messages()
                .attachments()
                .get(userId="me", messageId=mid, id=part["attachmentId"])
                .execute()
            )
            data = base64.urlsafe_b64decode(att.get("data") or "")
            safe = sanitize_filename(part["filename"])
            if len(parts) > 1:
                dest = store / f"{mid}_{i+1:02d}_{safe}"
            else:
                dest = store / f"{mid}_{safe}"
            dest.write_bytes(data)
            files.append(str(dest))
            if sb:
                insert_evidence_row(
                    sb,
                    {
                        "tax_case_id": case_id,
                        "fiscal_year": year,
                        "scope": scope,
                        "source": "gmail",
                        "doc_kind": "attachment",
                        "subject": subject,
                        "gmail_message_id": mid,
                        "stored_path": str(dest),
                        "original_filename": part["filename"],
                        "received_at": received_at,
                        "metadata": {"has_attachment": True},
                    },
                    dest,
                    data,
                )
        saved.append({"message_id": mid, "subject": subject, "files": files})

    out["messages_scanned"] = len(messages)
    out["saved"] = len(saved)
    out["items"] = saved
    out["artifacts"] = [{"kind": "evidence_dir", "path": str(store)}]
    if not messages:
        out["hint"] = (
            f"0件です。法人は year=N年5月期（例: 2026）。"
            f"決算報告メールは {year}/5〜{year}/12 想定。"
            "前年窓で探すと届いていないことが多い。"
        )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def export_evidence(year: int, evidence_id: str, dry_run: bool) -> dict:
    out: dict[str, Any] = {
        "action": "export_evidence",
        "fiscal_year": year,
        "evidence_id": evidence_id,
    }
    if dry_run or not evidence_id:
        out["dry_run"] = True
        out["note"] = "evidence_id と DB 行が揃ったらコピーする"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    sb = sb_client()
    if not sb:
        raise SystemExit("JARVIS_SUPABASE_* required")
    rows = (
        sb.table("kurashift_tax_evidence")
        .select("*")
        .eq("id", evidence_id)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise SystemExit(f"evidence not found: {evidence_id}")
    row = rows[0]
    src = Path(row["stored_path"])
    if not src.is_file():
        raise SystemExit(f"file missing: {src}")
    # 法人の証憑を個人の置き場へ混ぜないよう、区分と年度は証憑の行に合わせる
    year = int(row.get("fiscal_year") or year)
    export_dir = year_dir(year, str(row.get("scope") or "personal")) / "export"
    out.update(fiscal_year=year, export_dir=str(export_dir))
    export_dir.mkdir(parents=True, exist_ok=True)
    dest = export_dir / sanitize_filename(row.get("original_filename") or src.name)
    if dest.exists() and dest.read_bytes() != src.read_bytes():
        dest = dest.with_name(f"{evidence_id[:8]}_{dest.name}")  # 同名の別の証憑を上書きしない
    shutil.copy2(src, dest)
    out["exported_to"] = str(dest)
    out["artifacts"] = [{"kind": "evidence_export", "path": str(dest)}]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def ingest_manual_dir(year: int, dry_run: bool) -> dict:
    """OneDrive kurashift/{year}/evidence/inbox の PDF 等を証憑として取り込む。"""
    inbox = year_dir(year) / "evidence" / "inbox"
    store = year_dir(year) / "evidence"
    out: dict[str, Any] = {
        "action": "ingest_manual_dir",
        "fiscal_year": year,
        "inbox": str(inbox),
        "saved": 0,
        "items": [],
    }
    if not inbox.is_dir():
        if dry_run:
            out["note"] = "inbox がありません（--dry-run なしで実行すると作ります）。"
        else:
            inbox.mkdir(parents=True, exist_ok=True)
            out["note"] = "inbox を作成しました。PDF を置いて再実行してください。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    files = sorted(
        p
        for p in inbox.iterdir()
        if p.is_file() and p.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".heic"}
    )
    if dry_run:
        out["candidates"] = [p.name for p in files]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    sb = sb_client()
    if files and not sb:
        # 登録できないまま inbox から移すと、次の実行で拾えなくなる
        raise SystemExit("JARVIS_SUPABASE_* required")
    for src in files:
        dest = store / src.name
        n = 1
        while dest.exists():
            suffix = "" if n == 1 else f"-{n}"
            dest = store / f"{date.today().isoformat()}{suffix}_{src.name}"
            n += 1
        shutil.move(str(src), str(dest))
        item = {
            "filename": dest.name,
            "path": str(dest),
        }
        try:
            insert_evidence_row(
                sb,
                {
                    "fiscal_year": year,
                    "scope": "personal",
                    "source": "upload",
                    "doc_kind": "manual_inbox",
                    "subject": f"手動取込: {dest.name}",
                    "original_filename": src.name,
                    "stored_path": str(dest),
                    "received_at": date.today().isoformat(),
                },
                dest,
                None,
            )
        except Exception:
            if not src.exists():
                shutil.move(str(dest), str(src))  # 登録できなければ inbox へ戻し、次の実行で拾えるようにする
            raise
        out["items"].append(item)
        out["saved"] += 1

    out["artifacts"] = [{"kind": "evidence_dir", "path": str(store)}]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def upsert_metrics(args: argparse.Namespace) -> dict:
    """申告結果KPIを kurashift_tax_year_metrics へ upsert。"""
    year = args.year if args.year is not None else default_year(args.scope)
    row: dict[str, Any] = {
        "scope": args.scope,
        "fiscal_year": int(year),
        "filing_status": args.filing_status or "filed",
        "source": "jarvis",
        "updated_at": now_iso(),
    }
    # 空のまま送ると、登録済みの日付・メモを消してしまう
    for key in ("filed_on", "note"):
        if (getattr(args, key) or "").strip():
            row[key] = getattr(args, key).strip()
    if args.scope == "personal":
        if args.taxable_income is not None:
            row["taxable_income_jpy"] = args.taxable_income
        if args.income_tax is not None:
            row["income_tax_jpy"] = args.income_tax
        if args.refund_or_pay:
            row["refund_or_pay"] = args.refund_or_pay
    else:
        if args.revenue is not None:
            row["revenue_jpy"] = args.revenue
        if args.ordinary_income is not None:
            row["ordinary_income_jpy"] = args.ordinary_income
        if args.corporate_tax is not None:
            row["corporate_tax_jpy"] = args.corporate_tax
        if args.tax_payable is not None:
            row["tax_payable_jpy"] = args.tax_payable

    if (args.metrics_json or "").strip():
        extra = json.loads(args.metrics_json)
        if not isinstance(extra, dict):
            raise SystemExit("--metrics-json はオブジェクトである必要があります")
        row.update(extra)
        row["scope"] = args.scope
        row["fiscal_year"] = int(year)

    out = {"ok": True, "dry_run": bool(args.dry_run), "row": row}
    if args.dry_run:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return out

    sb = sb_client()
    if sb is None:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb.table("kurashift_tax_year_metrics").upsert(
        row, on_conflict="scope,fiscal_year"
    ).execute()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def catalog_path(raw: str) -> Path:
    if (raw or "").strip():
        return Path(raw.strip()).expanduser()
    configured = path_setting("KURASHIFT_TAX_CATALOG")
    if configured:
        return configured
    candidates = (
        Path.home() / "git-repos-private/project-GE-private/config/kurashift_tax_year_metrics.yaml",
        REPO / "config/kurashift_tax_year_metrics.yaml",  # private-data restore 済みの環境
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    print("警告: 非公開の申告カタログがありません。架空の見本を読みます（保存はしません）。", file=sys.stderr)
    return REPO / "config/kurashift_tax_year_metrics.example.yaml"


def require_private_catalog_for_write(path: Path, args: argparse.Namespace) -> None:
    if path.resolve() == (REPO / "config/kurashift_tax_year_metrics.example.yaml").resolve() and not args.dry_run:
        raise SystemExit("見本カタログは保存できません。KURASHIFT_TAX_CATALOG を指定するか --dry-run で確認してください")


def _find_re_statement(pdf: Path) -> Path | None:
    """同ディレクトリの収支内訳書（不動産）を1件探す。"""
    parent = pdf.parent
    if not parent.is_dir():
        return None
    hits = sorted(
        p
        for p in parent.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".pdf"
        and "収支内訳" in p.name
        and ("不動産" in p.name or "不動産所得" in p.name)
    )
    if hits:
        return hits[0]
    # ゆるめ: 収支内訳書のみ
    hits2 = sorted(
        p
        for p in parent.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf" and "収支内訳" in p.name
    )
    return hits2[0] if hits2 else None


def _evidence_already(sb: Any, *, scope: str, year: int, stored_path: str, filename: str) -> bool:
    by_path = (
        sb.table("kurashift_tax_evidence")
        .select("id")
        .eq("stored_path", stored_path)
        .limit(1)
        .execute()
        .data
    )
    if by_path:
        return True
    by_name = (
        sb.table("kurashift_tax_evidence")
        .select("id")
        .eq("scope", scope)
        .eq("fiscal_year", year)
        .eq("original_filename", filename)
        .limit(1)
        .execute()
        .data
    )
    return bool(by_name)


def ingest_filed_returns(args: argparse.Namespace) -> dict:
    """KPIカタログの source_pdf（＋収支内訳書）を証憑化し Storage へ上げる。"""
    path = catalog_path(args.catalog)
    require_private_catalog_for_write(path, args)
    data = load_yaml(path)
    year_filter = args.year
    want_scopes = ("personal", "corporate")
    root = tax_dir()

    candidates: list[dict[str, Any]] = []
    for scope in want_scopes:
        for item in data.get(scope) or []:
            if not isinstance(item, dict):
                continue
            year = int(item["fiscal_year"])
            if year_filter is not None and year != int(year_filter):
                continue
            payload = item.get("payload") or {}
            rel = (payload.get("source_pdf") or "").strip()
            if not rel:
                continue
            pdf = (root / rel).resolve()
            label = f"{year}年分 確定申告書" if scope == "personal" else f"{year}年5月期 申告書"
            candidates.append(
                {
                    "scope": scope,
                    "fiscal_year": year,
                    "doc_kind": "filed_return",
                    "subject": label,
                    "path": pdf,
                    "rel": rel,
                }
            )
            if scope == "personal":
                re_pdf = _find_re_statement(pdf)
                if re_pdf is not None:
                    try:
                        rel_re = str(re_pdf.relative_to(root.resolve()))
                    except ValueError:
                        rel_re = re_pdf.name
                    candidates.append(
                        {
                            "scope": scope,
                            "fiscal_year": year,
                            "doc_kind": "re_statement",
                            "subject": f"{year}年分 収支内訳書（不動産）",
                            "path": re_pdf,
                            "rel": rel_re,
                        }
                    )

    out: dict[str, Any] = {
        "action": "ingest_filed_returns",
        "catalog": str(path),
        "dry_run": bool(args.dry_run),
        "candidates": len(candidates),
        "inserted": 0,
        "skipped": 0,
        "missing": [],
        "items": [],
    }

    if args.dry_run:
        for c in candidates:
            exists = c["path"].is_file()
            out["items"].append(
                {
                    "scope": c["scope"],
                    "year": c["fiscal_year"],
                    "doc_kind": c["doc_kind"],
                    "path": str(c["path"]),
                    "exists": exists,
                }
            )
            if not exists:
                out["missing"].append(str(c["path"]))
        print(json.dumps(out, ensure_ascii=False, indent=2))
        emit_result(out)
        return out

    sb = sb_client()
    if sb is None:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")

    for c in candidates:
        pdf: Path = c["path"]
        if not pdf.is_file():
            out["missing"].append(str(pdf))
            continue
        if _evidence_already(
            sb,
            scope=c["scope"],
            year=c["fiscal_year"],
            stored_path=str(pdf),
            filename=pdf.name,
        ):
            out["skipped"] += 1
            out["items"].append(
                {
                    "scope": c["scope"],
                    "year": c["fiscal_year"],
                    "doc_kind": c["doc_kind"],
                    "status": "skipped_dup",
                    "file": pdf.name,
                }
            )
            continue
        eid = insert_evidence_row(
            sb,
            {
                "fiscal_year": c["fiscal_year"],
                "scope": c["scope"],
                "source": "upload",
                "doc_kind": c["doc_kind"],
                "subject": c["subject"],
                "original_filename": pdf.name,
                "stored_path": str(pdf),
                "received_at": date.today().isoformat(),
                "metadata": {
                    "catalog_rel": c["rel"],
                    "ingest": "filed_returns",
                },
            },
            pdf,
            None,
        )
        out["inserted"] += 1
        out["items"].append(
            {
                "scope": c["scope"],
                "year": c["fiscal_year"],
                "doc_kind": c["doc_kind"],
                "status": "inserted",
                "id": eid,
                "file": pdf.name,
            }
        )

    print(json.dumps(out, ensure_ascii=False, indent=2))
    emit_result(out)
    return out


def import_metrics_catalog(args: argparse.Namespace) -> dict:
    """KPI カタログ（YAML）から一括 upsert。"""
    path = catalog_path(args.catalog)
    require_private_catalog_for_write(path, args)
    data = load_yaml(path)
    rows_out: list[dict[str, Any]] = []
    for scope in ("personal", "corporate"):
        for item in data.get(scope) or []:
            if not isinstance(item, dict):
                continue
            year = int(item["fiscal_year"])
            row: dict[str, Any] = {
                "scope": scope,
                "fiscal_year": year,
                "filing_status": item.get("filing_status") or "filed",
                "filed_on": item.get("filed_on") or None,
                "note": item.get("note") or None,
                "source": "import",
                "payload": item.get("payload") or {},
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if scope == "personal":
                row["taxable_income_jpy"] = item.get("taxable_income_jpy")
                row["income_tax_jpy"] = item.get("income_tax_jpy")
                row["refund_or_pay"] = item.get("refund_or_pay")
            else:
                row["revenue_jpy"] = item.get("revenue_jpy")
                row["ordinary_income_jpy"] = item.get("ordinary_income_jpy")
                row["corporate_tax_jpy"] = item.get("corporate_tax_jpy")
                row["tax_payable_jpy"] = item.get("tax_payable_jpy")
            rows_out.append(row)

    out = {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "catalog": str(path),
        "count": len(rows_out),
        "rows": rows_out,
    }
    if args.dry_run:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return out

    sb = sb_client()
    if sb is None:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    for row in rows_out:
        sb.table("kurashift_tax_year_metrics").upsert(
            row, on_conflict="scope,fiscal_year"
        ).execute()
    print(json.dumps({k: out[k] for k in ("ok", "dry_run", "catalog", "count")}, ensure_ascii=False, indent=2))
    for row in rows_out:
        print(
            f"  {row['scope']} {row['fiscal_year']}: "
            f"taxable/ord={row.get('taxable_income_jpy') if row.get('taxable_income_jpy') is not None else row.get('ordinary_income_jpy')} "
            f"re={((row.get('payload') or {}).get('re_income_jpy'))}"
        )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="KURASHIFT の申告まわり（使い方はファイル先頭）")
    ap.add_argument("--check-config", action="store_true", help="設定だけ見る（ネット・DB なし）")
    ap.add_argument("--scope", choices=["personal", "corporate"], default="personal")
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--build-csv", action="store_true")
    ap.add_argument("--ingest-mail", action="store_true")
    ap.add_argument("--ingest-manual-dir", action="store_true")
    ap.add_argument(
        "--ingest-filed-returns",
        action="store_true",
        help="KPIカタログの提出PDF（＋収支内訳書）を証憑化しプレビュー用Storageへ",
    )
    ap.add_argument("--export-evidence", action="store_true")
    ap.add_argument("--sync-storage", action="store_true", help="既存証憑をプレビュー用 Storage へ上げる")
    ap.add_argument("--upsert-metrics", action="store_true", help="申告結果KPIを kurashift_tax_year_metrics へ登録")
    ap.add_argument(
        "--import-metrics-catalog",
        action="store_true",
        help="KPI カタログ（YAML）から一括登録",
    )
    ap.add_argument("--catalog", default="", help="metrics/filed カタログYAMLパス")
    ap.add_argument("--taxable-income", type=float, default=None)
    ap.add_argument("--income-tax", type=float, default=None)
    ap.add_argument("--refund-or-pay", choices=["refund", "pay", "zero"], default=None)
    ap.add_argument("--revenue", type=float, default=None)
    ap.add_argument("--ordinary-income", type=float, default=None)
    ap.add_argument("--corporate-tax", type=float, default=None)
    ap.add_argument("--tax-payable", type=float, default=None)
    ap.add_argument("--filing-status", choices=["draft", "filed", "amended", "unknown"], default="filed")
    ap.add_argument("--filed-on", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--metrics-json", default="", help="KPIをJSONで渡す（フラグより優先）")
    ap.add_argument("--evidence-id", default="")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    year = args.year if args.year is not None else default_year(args.scope)

    if args.check_config:
        check_config()
    elif args.build_csv:
        if args.scope == "corporate":
            raise SystemExit("法人は弥生CSV対象外。--ingest-mail --scope corporate を使う")
        build_csv(year, args.dry_run)
    elif args.ingest_mail:
        ingest_mail(year, args.dry_run, args.limit, args.scope)
    elif args.ingest_manual_dir:
        ingest_manual_dir(year, args.dry_run)
    elif args.ingest_filed_returns:
        ingest_filed_returns(args)
    elif args.export_evidence:
        export_evidence(year, args.evidence_id, args.dry_run)
    elif args.sync_storage:
        sync_storage(args.dry_run)
    elif args.import_metrics_catalog:
        import_metrics_catalog(args)
    elif args.upsert_metrics:
        upsert_metrics(args)
    else:
        raise SystemExit(
            "specify --check-config | --build-csv | --ingest-mail | --ingest-manual-dir | "
            "--ingest-filed-returns | --export-evidence | --sync-storage | "
            "--upsert-metrics | --import-metrics-catalog"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
