#!/usr/bin/env python3
"""KURASHIFT: 買い進めプラン Excel を Supabase へ取込。

何をする:
  買い進めプランの置き場にある xlsx（ファイル名に YYMMDD の6桁が入ったもの）を1本ずつ読み、
  STEP3（購入・売却の予定行）／物件購入検討エリア・条件／プランニング制約／コメントのシートを
  Supabase の表へ版ごとに入れ直す（同じ version_key の明細は消してから入れる）。
  canonical の版（既定 251124）には is_canonical=true を付け、他の版の印を外す。
  Excel は読むだけ。送信・メール・ブラウザ操作はしない。

入力:
  <置き場>/*.xlsx（~$ で始まる一時ファイルと6桁の無いファイルは飛ばす）

出力:
  Supabase の表 kurashift_buy_plan_versions / _events / _criteria / _constraints / _notes
  標準出力: 版ごとに「# ok …」（--dry-run は「# dry-run …」）、最後に
  「📎 buy_plan_ingest: files=<n> events=<n>」（ジョブ worker の buy_plan_ingest がこの形を読む）。

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密。--dry-run では不要）
      環境変数に無ければ、秘密の .env（JARVIS_PRIVATE_ENV_FILE、無ければ <リポ>/.env.jarvis_private）から読む。
      環境変数に在る値は上書きしない。値は表示しない。
  KURASHIFT_BUY_PLAN_DIR（任意）Excel の置き場。無ければ
      $HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/05_【購入】買い進めプランニング
      （従来どおり）。--dir が最優先。
  KURASHIFT_BUY_PLAN_CANONICAL_KEY（任意）canonical の版の6桁。無ければ 251124（従来どおり）。
  KURASHIFT_BUY_PLAN_NOTE_SHEETS（任意）コメントとして取り込むシート名に含まれる語（カンマ区切り）。
      無ければ「さんコメント」（従来のコメントシートはこれで拾える）。

終了コード:
  0 取り込んだ（--dry-run は件数を表示しただけ）
  1 置き場が無い／対象 xlsx が無い／Supabase の URL・鍵が無い（メッセージを出して止まる）

画面:
  ブラウザ・Selenium・画面ロック解除は使わない（openpyxl と supabase だけ）。ssh や launchd からも同じに動く。

起動例:
  cd <リポ> && ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_buy_plan_ingest.py
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_buy_plan_ingest.py --dry-run          # 件数だけ（書込なし・鍵不要）
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_buy_plan_ingest.py --canonical-only   # canonical の版だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_buy_plan_ingest.py --dir /path/to/xlsx --dry-run
  （openpyxl と supabase が入っていればどの Python でもよい）

呼び出し元:
  scripts/jarvis_kurashift_job_worker.py の job「buy_plan_ingest」（引数は --canonical-only だけ）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

REPO = Path(__file__).resolve().parents[1]
DIR_ENV = "KURASHIFT_BUY_PLAN_DIR"
CANONICAL_ENV = "KURASHIFT_BUY_PLAN_CANONICAL_KEY"
NOTE_SHEETS_ENV = "KURASHIFT_BUY_PLAN_NOTE_SHEETS"
ONEDRIVE_ROOT_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
BUY_DIR_REL_DEFAULT = Path("215_神・大家さん倶楽部/05_【購入】買い進めプランニング")
CANONICAL_KEY_DEFAULT = "251124"
NOTE_SHEETS_DEFAULT = ("さんコメント",)
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
STEP3_NAME = "STEP3 夢を叶えるプランニングシート（ver3.0)"  # 現行優先名
AREA_NAME = "物件購入検討エリア・条件"
CONSTRAINT_NAME = "プランニング制約"
EXCEL_EPOCH = datetime(1899, 12, 30)


def default_buy_dir(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ONEDRIVE_ROOT_DEFAULT / BUY_DIR_REL_DEFAULT


def resolve_buy_dir(
    cli: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Path:
    """Excel の置き場: --dir → KURASHIFT_BUY_PLAN_DIR → 従来の OneDrive の場所。"""
    env = os.environ if env is None else env
    if cli and cli.strip():
        return Path(cli.strip()).expanduser()
    val = (env.get(DIR_ENV) or "").strip()
    if val:
        return Path(val).expanduser()
    return default_buy_dir(home)


def resolve_canonical_key(env: Optional[Mapping[str, str]] = None) -> str:
    """canonical の版: KURASHIFT_BUY_PLAN_CANONICAL_KEY（6桁）→ 251124。6桁でなければ既定。"""
    env = os.environ if env is None else env
    val = (env.get(CANONICAL_ENV) or "").strip()
    if re.fullmatch(r"\d{6}", val):
        return val
    return CANONICAL_KEY_DEFAULT


def resolve_note_sheet_words(env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    """コメントシートの語: KURASHIFT_BUY_PLAN_NOTE_SHEETS（カンマ区切り）→「さんコメント」。"""
    env = os.environ if env is None else env
    val = env.get(NOTE_SHEETS_ENV) or ""
    words = tuple(w.strip() for w in val.split(",") if w.strip())
    return words or NOTE_SHEETS_DEFAULT


def is_note_sheet(sheet_name: str, words: tuple[str, ...]) -> bool:
    return any(w in sheet_name for w in words)


def private_env_file(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    val = (env.get("JARVIS_PRIVATE_ENV_FILE") or "").strip()
    if val:
        return Path(val).expanduser()
    return REPO / ".env.jarvis_private"


def parse_env_text(text: str) -> dict[str, str]:
    """KEY=VALUE の行だけ読む（export 付き・引用符付きも可。コメント・空行は飛ばす）。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def load_supabase_env(env_file: Optional[Path] = None, env: Optional[dict[str, str]] = None) -> bool:
    """Supabase の URL・鍵が環境変数に無い時だけ、秘密の .env から補う（在る値は上書きしない）。

    戻り値: .env を読んだら True。値は表示しない。
    """
    env = os.environ if env is None else env  # type: ignore[assignment]
    if all((env.get(k) or "").strip() for k in SUPABASE_KEYS):
        return False
    path = env_file or private_env_file(env)
    if not path.is_file():
        return False
    try:
        vals = parse_env_text(path.read_text(encoding="utf-8"))
    except OSError:
        return False
    for k in SUPABASE_KEYS:
        if not (env.get(k) or "").strip() and vals.get(k):
            env[k] = vals[k]
    return True


def pick_step3_sheet(sheet_names: list[str]) -> str | None:
    """版によって STEP3 シート名が異なる（あなたのシート / ver2.0 / ver3.0）。SAMPLE は除外。"""
    preferred = [
        STEP3_NAME,
        "STEP3 夢を叶えるプランニングシート（ver2.0)",
        "STEP3 夢を叶えるプランニングシート（あなたのシート）",
    ]
    for name in preferred:
        if name in sheet_names:
            return name
    for name in sheet_names:
        if name.startswith("STEP3") and "SAMPLE" not in name.upper() and "サンプル" not in name:
            return name
    return None



def jst_now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def file_checksum(path: Path, limit: int = 2_000_000) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        remaining = limit
        while remaining > 0:
            chunk = f.read(min(65536, remaining))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def version_key_from_name(name: str) -> str | None:
    m = re.search(r"(\d{6})", name)
    return m.group(1) if m else None


def as_of_from_key(key: str) -> date:
    # YYMMDD → 20YY-MM-DD
    y, m, d = int(key[:2]), int(key[2:4]), int(key[4:6])
    return date(2000 + y, m, d)


def excel_to_date(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)):
        try:
            return (EXCEL_EPOCH + timedelta(days=float(val))).date()
        except Exception:
            return None
    return None


def cell_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).replace("\n", " ").strip()
    return s or None


def cell_num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).replace(",", "").replace("%", "").strip())
    except Exception:
        return None


def list_xlsx(buy_dir: Path, *, canonical_only: bool, canonical_key: str = CANONICAL_KEY_DEFAULT) -> list[Path]:
    out: list[Path] = []
    for p in sorted(buy_dir.glob("*.xlsx")):
        if p.name.startswith("~$"):
            continue
        key = version_key_from_name(p.name)
        if not key:
            continue
        if canonical_only and key != canonical_key:
            continue
        out.append(p)
    return out


def parse_step3(ws) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for r in range(9, (ws.max_row or 9) + 1):
        action = cell_str(ws.cell(r, 3).value)
        if not action:
            continue
        if action not in ("購入", "売却", "資金調達") and "購" not in action and "売" not in action:
            # 空行・説明行スキップ
            if not ws.cell(r, 2).value and not ws.cell(r, 7).value:
                continue
        no = ws.cell(r, 2).value
        row_no = int(no) if isinstance(no, (int, float)) else r
        price = cell_num(ws.cell(r, 10).value)
        yld = cell_num(ws.cell(r, 11).value)
        if yld is not None and yld > 1:
            yld = yld / 100.0
        rate = cell_num(ws.cell(r, 19).value)
        if rate is not None and rate > 1:
            rate = rate / 100.0
        rows.append(
            {
                "row_no": row_no,
                "action": action,
                "entity": cell_str(ws.cell(r, 6).value),
                "location": cell_str(ws.cell(r, 7).value),
                "structure": cell_str(ws.cell(r, 8).value),
                "built_year": cell_str(ws.cell(r, 9).value),
                "price_man": price,
                "yield_pct": yld,
                "reno_man": cell_num(ws.cell(r, 12).value),
                "cost_man": cell_num(ws.cell(r, 14).value),
                "bank": cell_str(ws.cell(r, 16).value),
                "loan_man": cell_num(ws.cell(r, 17).value),
                "down_man": cell_num(ws.cell(r, 18).value),
                "rate_pct": rate,
                "loan_years": cell_num(ws.cell(r, 20).value),
                "property_name": cell_str(ws.cell(r, 38).value),  # AL
                "sale_strategy": cell_str(ws.cell(r, 40).value),  # AN
                "event_date": excel_to_date(ws.cell(r, 5).value),
                "memo": cell_str(ws.cell(r, 1).value),
                "extras": {
                    "kind_label": cell_str(ws.cell(r, 15).value),
                    "self_funds": cell_num(ws.cell(r, 4).value),
                    "yield_after_reno": cell_num(ws.cell(r, 13).value),
                },
            }
        )
    return rows


def parse_area(ws) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    kind = "area"
    for r in range(1, (ws.max_row or 1) + 1):
        raw = cell_str(ws.cell(r, 1).value)
        if not raw:
            continue
        if "購入希望" in raw:
            kind = "purchase_rule"
        elif "希望エリア" in raw:
            kind = "area"
        out.append(
            {
                "kind": kind if kind in ("area", "purchase_rule") else "other",
                "sort_order": r,
                "payload": {"line": raw},
                "raw_text": raw,
            }
        )
    return out


def parse_constraints(ws) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in range(2, (ws.max_row or 2) + 1):
        lender = cell_str(ws.cell(r, 4).value)
        collateral = cell_str(ws.cell(r, 2).value)
        if not lender and not collateral:
            continue
        out.append(
            {
                "row_no": r,
                "updated_on": excel_to_date(ws.cell(r, 1).value),
                "collateral_type": collateral,
                "guarantor": cell_str(ws.cell(r, 3).value),
                "lender": lender,
                "limit_note": cell_str(ws.cell(r, 5).value),
                "attr_note": cell_str(ws.cell(r, 6).value),
                "rate_term": cell_str(ws.cell(r, 7).value),
                "prop_cond": cell_str(ws.cell(r, 8).value),
                "income_cond": cell_str(ws.cell(r, 9).value),
                "geo_cond": cell_str(ws.cell(r, 10).value),
                "extras": {"entity": cell_str(ws.cell(r, 11).value)},
            }
        )
    return out


def parse_notes(ws, sheet_name: str) -> dict[str, Any]:
    lines: list[str] = []
    for r in range(1, min((ws.max_row or 1), 200) + 1):
        vals = [cell_str(ws.cell(r, c).value) for c in range(1, 6)]
        vals = [v for v in vals if v]
        if vals:
            lines.append(" | ".join(vals))
    return {"sheet_name": sheet_name, "payload": {"lines": lines, "line_count": len(lines)}}


def upsert_version(
    sb: Any,
    path: Path,
    *,
    dry_run: bool,
    canonical_key: str = CANONICAL_KEY_DEFAULT,
    note_words: tuple[str, ...] = NOTE_SHEETS_DEFAULT,
) -> dict[str, Any]:
    from openpyxl import load_workbook  # CI など openpyxl の無い所でも純粋関数をテストできるよう、使う所で読む

    key = version_key_from_name(path.name)
    assert key
    st = path.stat()
    as_of = as_of_from_key(key)
    is_canonical = key == canonical_key
    wb = load_workbook(path, data_only=True, read_only=True)
    sheet_names = list(wb.sheetnames)
    # read_only だと一部操作が制限されるため通常モードで再読込
    wb.close()
    wb = load_workbook(path, data_only=True)

    events: list[dict[str, Any]] = []
    criteria: list[dict[str, Any]] = []
    constraints: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    notes_status = "ok"
    step3 = pick_step3_sheet(sheet_names)

    if step3:
        events = parse_step3(wb[step3])
    else:
        notes_status = "partial"
    if AREA_NAME in wb.sheetnames:
        criteria = parse_area(wb[AREA_NAME])
    if CONSTRAINT_NAME in wb.sheetnames:
        constraints = parse_constraints(wb[CONSTRAINT_NAME])
    for sn in wb.sheetnames:
        if is_note_sheet(sn, note_words):
            notes.append(parse_notes(wb[sn], sn))

    meta = {
        "checksum": file_checksum(path),
        "event_count": len(events),
        "criteria_count": len(criteria),
        "constraint_count": len(constraints),
        "step3_sheet": step3,
        "ingested_at": jst_now().isoformat(),
    }
    extract_notes = None
    if not events:
        extract_notes = (
            f"STEP3 rows empty (sheet={step3!r})"
            if step3
            else "STEP3 sheet missing"
        )
    version_row = {
        "version_key": key,
        "as_of": as_of.isoformat(),
        "source_path": str(path),
        "source_filename": path.name,
        "label": path.stem,
        "is_canonical": is_canonical,
        "file_mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "file_size_bytes": st.st_size,
        "extract_status": notes_status if (events or criteria or constraints) else "failed",
        "extract_notes": extract_notes,
        "sheet_names": sheet_names,
        "metadata": meta,
        "updated_at": jst_now().isoformat(),
    }
    summary = {
        "key": key,
        "events": len(events),
        "criteria": len(criteria),
        "constraints": len(constraints),
        "notes": len(notes),
        "canonical": is_canonical,
    }
    if dry_run:
        print(f"# dry-run {path.name}: {summary}")
        return summary

    if is_canonical:
        sb.table("kurashift_buy_plan_versions").update({"is_canonical": False}).eq(
            "is_canonical", True
        ).execute()

    up = (
        sb.table("kurashift_buy_plan_versions")
        .upsert(version_row, on_conflict="version_key")
        .execute()
    )
    vid = (up.data or [{}])[0].get("id")
    if not vid:
        got = (
            sb.table("kurashift_buy_plan_versions")
            .select("id")
            .eq("version_key", key)
            .limit(1)
            .execute()
        )
        vid = (got.data or [{}])[0].get("id")
    if not vid:
        raise RuntimeError(f"version id missing for {key}")

    sb.table("kurashift_buy_plan_events").delete().eq("version_id", vid).execute()
    sb.table("kurashift_buy_plan_criteria").delete().eq("version_id", vid).execute()
    sb.table("kurashift_buy_plan_constraints").delete().eq("version_id", vid).execute()
    sb.table("kurashift_buy_plan_notes").delete().eq("version_id", vid).execute()

    def chunks(items: list, n: int = 200):
        for i in range(0, len(items), n):
            yield items[i : i + n]

    for batch in chunks([{**e, "version_id": vid, "event_date": e["event_date"].isoformat() if e.get("event_date") else None} for e in events]):
        sb.table("kurashift_buy_plan_events").insert(batch).execute()
    for batch in chunks([{**c, "version_id": vid} for c in criteria]):
        sb.table("kurashift_buy_plan_criteria").insert(batch).execute()
    for batch in chunks(
        [
            {
                **c,
                "version_id": vid,
                "updated_on": c["updated_on"].isoformat() if c.get("updated_on") else None,
            }
            for c in constraints
        ]
    ):
        sb.table("kurashift_buy_plan_constraints").insert(batch).execute()
    for n in notes:
        sb.table("kurashift_buy_plan_notes").upsert(
            {**n, "version_id": vid}, on_conflict="version_id,sheet_name"
        ).execute()

    print(f"# ok {path.name}: {summary} version_id={vid}")
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="買い進めプラン Excel を Supabase へ取込")
    ap.add_argument("--dry-run", action="store_true", help="件数を表示するだけ（書込なし・鍵不要）")
    ap.add_argument("--canonical-only", action="store_true", help="canonical の版だけ取り込む")
    ap.add_argument("--dir", default=None, help=f"Excel の置き場（無ければ {DIR_ENV} → 従来の OneDrive）")
    args = ap.parse_args(argv)
    buy_dir = resolve_buy_dir(args.dir)
    canonical_key = resolve_canonical_key()
    note_words = resolve_note_sheet_words()
    if not buy_dir.is_dir():
        raise SystemExit(f"買い進めフォルダが無い: {buy_dir}")
    files = list_xlsx(buy_dir, canonical_only=args.canonical_only, canonical_key=canonical_key)
    if not files:
        raise SystemExit("対象 xlsx なし")
    if not args.dry_run:
        load_supabase_env()
    sb = None if args.dry_run else sb_client()
    totals = {"files": 0, "events": 0}
    for p in files:
        s = upsert_version(
            sb, p, dry_run=args.dry_run, canonical_key=canonical_key, note_words=note_words
        )
        totals["files"] += 1
        totals["events"] += int(s.get("events") or 0)
    print(f"📎 buy_plan_ingest: files={totals['files']} events={totals['events']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
