#!/usr/bin/env python3
"""KURASHIFT: ライフプラン .numbers 時点版 + Zaim 財務履歴を Supabase へ取込。

読み替え: ユーザーの「.json（ドットナンバー）」→「.numbers（ドットナンバーズ）」

使い方
------
前提:
  - --lifeplan --extract は .numbers を直接読む（Numbers.app は開かない）。専用の Python が要る
    （準備は zaim_budget_sync/numbers_file_read.py の先頭。無ければ何も書かずに止まる）
  - Python に pyyaml / supabase。--finance と --dry-run は Numbers 不要
  - 書き込み先 Supabase の URL・キーは環境変数（値はリポに置かない）

設定（環境変数。未設定なら右の既定値＝従来どおり）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY  必須（--dry-run の --finance/--lifeplan では不要）
  KURASHIFT_LIFEPLAN_DIR  .numbers 置き場
                          既定 ~/Library/Mobile Documents/com~apple~Numbers/Documents/Life Plan
  ZAIM_CSV_BASE_DIR       年度フォルダ（NNNN年度/Zaim.NNNN年度.csv）の親。
                          jarvis_finance_metrics.py と同じ変数・同じ既定値
  KURASHIFT_PYTHON        metrics push で子プロセスに使う Python
                          既定 ~/selenium_env/venv/bin/python（無ければ今の Python）
                          ※ 名前は venv の名前だけで、このスクリプトはブラウザ操作をしない
  KURASHIFT_NUMBERS_PYTHON  .numbers を読む Python（numbers-parser 入り）
                          既定 ~/.venvs/numbers-parser/bin/python
  KURASHIFT_HISTORY_STATE_DIR  実行結果 JSON の置き場（既定 <repo>/.jarvis_state/kurashift_history）
  個人のパス・ファイル名などは ~/git-repos/.env.jarvis_private 側に置く（リポに書かない）。

実行例:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  PY=${KURASHIFT_PYTHON:-python3}
  $PY scripts/jarvis_kurashift_history_ingest.py --finance --dry-run   # 件数を数えるだけ
  $PY scripts/jarvis_kurashift_history_ingest.py --finance               # 全部の年を消して入れ直す
  $PY scripts/jarvis_kurashift_history_ingest.py --finance --year 2026   # その年だけ。ほかの年は触らない
  $PY scripts/jarvis_kurashift_history_ingest.py --lifeplan --extract
  $PY scripts/jarvis_kurashift_history_ingest.py --all --extract

--lifeplan の対象と読み方:
  - ファイル名に「写し」「コピー」「バックアップ」「copy」「backup」を含む物は対象外（playbook の正本は外さない）。
    足す時は --exclude <文字>（何回でも）。外さない時は --include-copies
  - 2018年ごろの古い形式は直接読めない。その版は DB の前の取り込みを残し、結果の unreadable に出す
  - --reader app で、以前の読み方（Numbers.app を画面で開く。Mac の画面ロックを外して実行）
  - 「<年>月別_資金繰り」シートがあるファイルは、月別の年だけ不動産（個人事業・法人）と収入も入れる
    （zaim_budget_sync/plan_cashflow.py）。収入は series='plan_income' で、
    apps/jarvis-dashboard の 20270116_lifeplan_plan_income.sql を当てた DB にだけ入る

テスト: python -m unittest discover -s scripts/tests -p 'test_jarvis_kurashift_history_ingest.py'
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
DEFAULT_LIFEPLAN_DIR = "~/Library/Mobile Documents/com~apple~Numbers/Documents/Life Plan"
# jarvis_finance_metrics.DEFAULT_CSV と同じ値（ZAIM_CSV_BASE_DIR で上書き）
DEFAULT_TAX_DIR = (
    "~/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/50_税金,確定申告"
)
DEFAULT_PY = "~/selenium_env/venv/bin/python"


def env_path(name: str, default: str | Path, env: dict[str, str] | None = None) -> Path:
    """環境変数（空は未設定扱い）→ 既定値。~ を展開する。"""
    env = os.environ if env is None else env
    raw = (env.get(name) or "").strip()
    return Path(raw or str(default)).expanduser()


def resolve_python(env: dict[str, str] | None = None) -> Path:
    py = env_path("KURASHIFT_PYTHON", DEFAULT_PY, env)
    return py if py.exists() else Path(sys.executable)


LIFEPLAN_DIR = env_path("KURASHIFT_LIFEPLAN_DIR", DEFAULT_LIFEPLAN_DIR)
TAX_DIR = env_path("ZAIM_CSV_BASE_DIR", DEFAULT_TAX_DIR)
PLAYBOOK = REPO / "config" / "trade_theme_playbook.yaml"
ZAIM_SYNC = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
MAP_PATH = REPO / "config" / "finance_entity_map.yaml"
STATE = env_path("KURASHIFT_HISTORY_STATE_DIR", REPO / ".jarvis_state" / "kurashift_history")
PY = resolve_python()

BUDGET_SHEET = "シングルインカム年収手取"
BUDGET_TABLE = "表1.月別予算設定"
CANONICAL_KEY = "260621"
# ファイル名にこれを含む .numbers は、人が作った写しなので計画の版として扱わない
COPY_MARKS = ("写し", "コピー", "バックアップ", "copy", "backup")

sys.path.insert(0, str(ZAIM_SYNC))
sys.path.insert(0, str(REPO / "scripts"))
import numbers_file_read  # noqa: E402
from numbers_budget_extract import extract_plan, load_mapping  # noqa: E402
from plan_cashflow import INCOME_SERIES, extract_cashflow  # noqa: E402
from jarvis_kurashift_abg import (  # noqa: E402
    classify_abg,
    is_total_row,
    split_mark,
    summary_marks,
    zaim_raw_csv_beside,
)


def jst_now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def playbook() -> dict:
    return yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8")) or {}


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
    h.update(str(path.stat().st_size).encode())
    return h.hexdigest()[:40]


def parse_as_of_from_name(name: str) -> date | None:
    """ファイル名から時点日を推定。YYMMDD / YYYYMMDD / _YYMMDD。"""
    stem = Path(name).stem
    m = re.search(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", stem)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d)
        except ValueError:
            pass
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)", stem)
    if m:
        yy, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = 2000 + yy if yy < 80 else 1900 + yy
        try:
            return date(y, mo, d)
        except ValueError:
            pass
    return None


def version_key_from_path(path: Path) -> str:
    stem = path.stem
    m = re.search(r"(?<!\d)(\d{6}|\d{8})(?!\d)", stem)
    if m:
        return m.group(1)
    # 日本語サフィックスのみの旧名
    safe = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")
    return safe[:48] or path.name[:48]


def canonical_numbers_path() -> Path | None:
    raw = str((playbook().get("numbers") or {}).get("canonical_path") or "").strip()
    return Path(raw).expanduser() if raw else None


def name_has_mark(name: str, marks: tuple[str, ...]) -> bool:
    """大文字小文字と、Mac のファイル名の濁点の持ち方（NFD）の違いを無視して比べる。"""
    def norm(text: str) -> str:
        return unicodedata.normalize("NFKC", text).casefold()

    return any(norm(m) in norm(name) for m in marks if m)


def discover_numbers_files(exclude: tuple[str, ...] = COPY_MARKS) -> list[Path]:
    canonical = canonical_numbers_path()
    files = list(LIFEPLAN_DIR.glob("*.numbers"))
    old = LIFEPLAN_DIR / "old"
    if old.is_dir():
        files.extend(old.glob("*.numbers"))
    usable: list[Path] = []
    for p in files:
        if not p.exists():
            continue
        if p != canonical and name_has_mark(p.name, exclude):
            print(f"# skip copy: {p.name}", flush=True)
            continue
        try:
            # 空パッケージ（数百バイト）はスキップ
            if p.stat().st_size < 1024:
                print(f"# skip tiny numbers: {p.name} ({p.stat().st_size}B)", flush=True)
                continue
        except OSError:
            continue
        usable.append(p)
    return sorted(set(usable), key=lambda p: (parse_as_of_from_name(p.name) or date.min, p.name))


def yen_num(raw: str | None) -> float:
    try:
        return float(str(raw or "0").replace(",", "").replace("円", "") or 0)
    except ValueError:
        return 0.0


# ----- finance -----


def load_entity_map() -> dict[str, Any]:
    return yaml.safe_load(MAP_PATH.read_text(encoding="utf-8")) or {}


def classify_txn(row: dict[str, str], cfg: dict[str, Any]) -> tuple[str, str]:
    """jarvis_finance_metrics.classify_row と同じ趣旨。"""
    method = (row.get("方法") or "").strip()
    if method in (cfg.get("exclude_methods") or []):
        return "skip", "transfer"
    agg = (row.get("集計の設定") or "").strip()
    if agg in (cfg.get("exclude_aggregation_labels") or ["集計に含めない"]):
        return "skip", "aggregation_exclude"
    cat = (row.get("カテゴリ") or "").strip()
    pay = (row.get("支払元") or "").strip()
    dep = (row.get("入金先") or "").strip()

    def match_rule(text: str, rules: list) -> dict | None:
        for r in rules or []:
            m = str(r.get("match") or "")
            if m and m in (text or ""):
                return r
        return None

    cr = match_rule(cat, cfg.get("category_rules") or [])
    if cr:
        return str(cr.get("entity") or "personal"), str(cr.get("kind") or "other")
    ar = match_rule(pay, cfg.get("account_rules") or []) or match_rule(
        dep, cfg.get("account_rules") or []
    )
    entity = str((ar or {}).get("entity") or "personal")
    defaults = cfg.get("defaults") or {}
    kind = (
        str(defaults.get("income_kind") or "other_income")
        if method == "income"
        else str(defaults.get("expense_kind") or "other_expense")
    )
    if "修繕" in cat or "修繕" in (row.get("品目") or "") or "修繕" in (row.get("メモ") or ""):
        kind = "repair"
    if "家賃" in cat and method == "income":
        kind = "rent_income"
    return entity, kind


def upsert_chunks(sb: Any, table: str, rows: list[dict], on_conflict: str, size: int = 200) -> int:
    n = 0
    for i in range(0, len(rows), size):
        chunk = rows[i : i + size]
        sb.table(table).upsert(chunk, on_conflict=on_conflict).execute()
        n += len(chunk)
    return n


def yen_or_none(raw: Any) -> Any:
    """空と 0 は None（動きなし）。それ以外は yen_num と同じ"""
    if raw in (None, ""):
        return None
    return yen_num(raw) or None


def mark_finance_ingested(sb: Any, year: int, at: datetime) -> None:
    """明細を取り直した時刻を sync_meta mq_monthly_refresh の finance_at に書く（画面の「◯月◯日時点」の元）。

    月次更新の結果（at・ok・cycle_month）は変えない。過去の年度だけの取り直しでは動かさない。
    読めない時は書かない（月次更新の結果を消さないため）。失敗しても取込は止めない。
    """
    if year < at.year:
        return
    try:
        rows = sb.table("sync_meta").select("value").eq("key", "mq_monthly_refresh").execute().data or []
        raw = rows[0].get("value") if rows else None
        value = json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
        stamp = at.isoformat(timespec="seconds")
        sb.table("sync_meta").upsert(
            {
                "key": "mq_monthly_refresh",
                "value": json.dumps({**value, "finance_at": stamp}, ensure_ascii=False),
                "updated_at": stamp,
            },
            on_conflict="key",
        ).execute()
    except Exception as e:
        print(f"# sync_meta mq_monthly_refresh warn: {type(e).__name__}", flush=True)


def ingest_zaim_raw(sb: Any, year: int, path: Path, *, dry_run: bool, push_metrics: bool) -> dict:
    cfg = load_entity_map()
    source_key = f"zaim_raw_{year}"
    st = path.stat()
    checksum = file_checksum(path)
    rows_out: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=1):
            entity, kind = classify_txn(row, cfg)
            d_raw = (row.get("日付") or "").strip()
            txn_date = None
            if len(d_raw) >= 10:
                try:
                    txn_date = datetime.strptime(d_raw[:10], "%Y-%m-%d").date().isoformat()
                except ValueError:
                    txn_date = None
            rows_out.append(
                {
                    "fiscal_year": year,
                    "row_index": idx,
                    "txn_date": txn_date,
                    "method": (row.get("方法") or "").strip() or None,
                    "category": (row.get("カテゴリ") or "").strip() or None,
                    "subcategory": (row.get("カテゴリの内訳") or "").strip() or None,
                    "description": (row.get("品目") or "").strip() or None,
                    "memo": (row.get("メモ") or "").strip() or None,
                    "from_account": (row.get("支払元") or "").strip() or None,
                    "to_account": (row.get("入金先") or "").strip() or None,
                    "income_jpy": yen_num(row.get("収入")),
                    "expense_jpy": yen_num(row.get("支出")),
                    "balance_jpy": yen_num(row.get("残高")) if row.get("残高") not in (None, "") else None,
                    # 振替と残高調整は収入・支出の列に出ない。口座の残高をさかのぼるのに要る
                    "transfer_jpy": yen_or_none(row.get("振替")),
                    "adjustment_jpy": yen_or_none(row.get("残高調整")),
                    "currency": (row.get("通貨") or "").strip() or None,
                    "aggregation": (row.get("集計の設定") or "").strip() or None,
                    "entity": entity,
                    "kind": kind,
                }
            )

    meta = {
        "source_key": source_key,
        "fiscal_year": year,
        "kind": "zaim_raw",
        "source_path": str(path),
        "row_count": len(rows_out),
        "checksum": checksum,
        "file_mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "metadata": {"bytes": st.st_size},
    }
    out = {"year": year, "path": str(path), "rows": len(rows_out), "dry_run": dry_run}
    if dry_run:
        return out

    # 列が無い DB だと、消した後の挿入で落ちて明細が空になる。消す前に確かめる
    try:
        sb.table("kurashift_finance_transactions").select("transfer_jpy,adjustment_jpy").limit(1).execute()
    except Exception as e:
        raise SystemExit(
            "kurashift_finance_transactions に transfer_jpy / adjustment_jpy がありません"
            f"（20261227_kurashift_finance_transfer_amounts.sql を先に適用）: {type(e).__name__}"
        ) from e

    src = (
        sb.table("kurashift_finance_sources")
        .upsert(meta, on_conflict="source_key")
        .execute()
        .data
    )
    source_id = src[0]["id"]
    # 再取込時は当該ソースの明細を差し替え
    sb.table("kurashift_finance_transactions").delete().eq("source_id", source_id).execute()
    for r in rows_out:
        r["source_id"] = source_id
    # insert in chunks (no upsert needed after delete)
    n = 0
    for i in range(0, len(rows_out), 250):
        chunk = rows_out[i : i + 250]
        sb.table("kurashift_finance_transactions").insert(chunk).execute()
        n += len(chunk)
    out["inserted"] = n
    out["source_id"] = source_id
    mark_finance_ingested(sb, year, jst_now())

    if push_metrics:
        # 既存メトリクスへ月次集計も載せる
        cmd = [
            str(PY),
            str(REPO / "scripts" / "jarvis_finance_metrics.py"),
            "--year",
            str(year),
            "--push",
        ]
        proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)
        out["metrics_push_rc"] = proc.returncode
        out["metrics_push_stderr"] = (proc.stderr or "")[-400:]
    return out


def ingest_zaim_summary(sb: Any, year: int, path: Path, *, dry_run: bool) -> dict:
    source_key = f"zaim_summary_{year}"
    st = path.stat()
    marks, marks_from = summary_marks(path, year)
    raw = zaim_raw_csv_beside(path, year)
    cats: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            mark, cat = split_mark(row.get("カテゴリ"))
            # 「合計」の行を入れると、足した時に2倍になる
            if not cat or is_total_row(cat):
                continue
            income = yen_num(row.get("収入（円）") or row.get("収入"))
            expense = yen_num(row.get("支出（円）") or row.get("支出"))
            net = yen_num(row.get("収支（収入－支出）（円）") or row.get("収支"))
            if net == 0 and (income or expense):
                net = income - expense
            cats.append(
                {
                    "fiscal_year": year,
                    "category": cat,
                    "income_jpy": income,
                    "expense_jpy": expense,
                    "net_jpy": net,
                    "abg": classify_abg(cat, mark or marks.get(cat)),
                }
            )
    out = {
        "year": year,
        "path": str(path),
        "categories": len(cats),
        "marks_from": marks_from,
        "dry_run": dry_run,
    }
    if dry_run:
        return out
    meta = {
        "source_key": source_key,
        "fiscal_year": year,
        "kind": "zaim_lifeplan_summary",
        "source_path": str(path),
        "row_count": len(cats),
        "checksum": file_checksum(path),
        "file_mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        # 画面の「◯月◯日時点」は、サマリーと元の明細の古い方で出す
        "metadata": {
            "marks_from": marks_from,
            "raw_file_mtime": datetime.fromtimestamp(raw.stat().st_mtime, tz=timezone.utc).isoformat()
            if raw
            else None,
        },
    }
    src = (
        sb.table("kurashift_finance_sources")
        .upsert(meta, on_conflict="source_key")
        .execute()
        .data
    )
    source_id = src[0]["id"]
    sb.table("kurashift_finance_category_year").delete().eq("source_id", source_id).execute()
    for c in cats:
        c["source_id"] = source_id
    for i in range(0, len(cats), 100):
        sb.table("kurashift_finance_category_year").insert(cats[i : i + 100]).execute()
    out["source_id"] = source_id
    return out


def find_summary_csv(year: int) -> Path | None:
    year_dir = TAX_DIR / f"{year}年度"
    for p in [
        year_dir / f"Zaim_ライフプラン_サマリー_{year}年度.csv",
        year_dir / f"Zaim_ライフプラン_サマリー_{year}年度.csv",
    ]:
        if p.is_file():
            return p
    if year_dir.is_dir():
        for p in sorted(year_dir.glob("Zaim*サマリー*.csv")):
            return p
    return None


def build_category_year_from_txns(sb: Any, year: int, *, dry_run: bool = False) -> dict:
    """サマリーCSVが無い年度向け。取引明細から費目年次を作る。"""
    source_key = f"zaim_txn_rollup_{year}"
    totals: dict[str, dict[str, float]] = {}
    marks: dict[str, str] = {}
    start = 0
    page = 1000
    scanned = 0
    while True:
        res = (
            sb.table("kurashift_finance_transactions")
            .select("category,method,aggregation,income_jpy,expense_jpy")
            .eq("fiscal_year", year)
            .order("id")
            .range(start, start + page - 1)
            .execute()
        )
        rows = res.data or []
        if not rows:
            break
        for row in rows:
            scanned += 1
            agg = str(row.get("aggregation") or "")
            if "含めない" in agg:
                continue
            method = str(row.get("method") or "")
            if method in ("balance", "transfer"):
                continue
            mark, cat = split_mark(str(row.get("category") or ""))
            if not cat or cat == "-" or is_total_row(cat):
                continue
            if mark:
                marks.setdefault(cat, mark)
            bucket = totals.setdefault(cat, {"income": 0.0, "expense": 0.0})
            bucket["income"] += float(row.get("income_jpy") or 0)
            bucket["expense"] += float(row.get("expense_jpy") or 0)
        if len(rows) < page:
            break
        start += page

    cats = []
    for cat, v in sorted(totals.items()):
        income = round(v["income"])
        expense = round(v["expense"])
        if income == 0 and expense == 0:
            continue
        cats.append(
            {
                "fiscal_year": year,
                "category": cat,
                "income_jpy": income,
                "expense_jpy": expense,
                "net_jpy": income - expense,
                "abg": classify_abg(cat, marks.get(cat)),
            }
        )
    out = {
        "year": year,
        "source": "txn_rollup",
        "scanned": scanned,
        "categories": len(cats),
        "dry_run": dry_run,
    }
    if dry_run:
        return out

    meta = {
        "source_key": source_key,
        "fiscal_year": year,
        # check制約は zaim_raw / zaim_lifeplan_summary のみ。ロールアップは summary 扱い。
        "kind": "zaim_lifeplan_summary",
        "source_path": f"kurashift_finance_transactions:{year}",
        "row_count": len(cats),
        "checksum": hashlib.sha256(f"{year}:{len(cats)}:{scanned}".encode()).hexdigest()[:40],
        "file_mtime": jst_now().isoformat(),
        "metadata": {"from": "transactions", "scanned": scanned, "rollup": True},
    }
    src = (
        sb.table("kurashift_finance_sources")
        .upsert(meta, on_conflict="source_key")
        .execute()
        .data
    )
    source_id = src[0]["id"]
    sb.table("kurashift_finance_category_year").delete().eq("source_id", source_id).execute()
    for c in cats:
        c["source_id"] = source_id
    for i in range(0, len(cats), 100):
        sb.table("kurashift_finance_category_year").insert(cats[i : i + 100]).execute()
    out["source_id"] = source_id
    return out


def run_category_from_txns(years: list[int], *, dry_run: bool) -> dict:
    sb = None if dry_run else sb_client()
    results = []
    for year in years:
        if dry_run:
            # dry-run still needs read for counts
            sb = sb or sb_client()
        results.append(build_category_year_from_txns(sb, year, dry_run=dry_run))
        print(
            f"# category_from_txns {year}: cats={results[-1].get('categories')} "
            f"scanned={results[-1].get('scanned')}",
            flush=True,
        )
    return {"ok": True, "years": years, "results": results}


def parse_years(raw: str) -> list[int]:
    """「2026」「2025,2026」→ 年の一覧。"""
    try:
        years = sorted({int(x) for x in raw.split(",") if x.strip()})
    except ValueError:
        years = []
    if not years or any(not 1000 <= y <= 9999 for y in years):
        raise argparse.ArgumentTypeError(f"年は 2026 か 2025,2026 の形で指定: {raw!r}")
    return years


def run_finance(*, dry_run: bool, push_metrics: bool, only_years: list[int] | None = None) -> dict:
    """only_years が無ければ全部の年。あればその年だけを消して入れ直す（ほかの年の行は触らない）。"""
    years = []
    for year_dir in sorted(TAX_DIR.glob("*年度")):
        m = re.match(r"^(\d{4})年度$", year_dir.name)
        if not m:
            continue
        years.append(int(m.group(1)))
    if only_years is not None:
        # 年の打ち間違いや CSV の置き忘れに、何も消さないうちに気づけるようにする
        missing = [y for y in only_years if not (TAX_DIR / f"{y}年度" / f"Zaim.{y}年度.csv").is_file()]
        if missing:
            raise SystemExit(f"明細 CSV（Zaim.<年>年度.csv）がありません: {missing}（何も書いていません）")
        years = list(only_years)
    sb = None if dry_run else sb_client()
    results = []
    for year in years:
        raw = TAX_DIR / f"{year}年度" / f"Zaim.{year}年度.csv"
        if raw.is_file():
            if dry_run:
                with raw.open(encoding="utf-8-sig") as f:
                    results.append({"year": year, "raw_rows": sum(1 for _ in f) - 1})
            else:
                results.append(ingest_zaim_raw(sb, year, raw, dry_run=False, push_metrics=push_metrics))
                print(f"# finance raw {year}: {results[-1].get('inserted', results[-1].get('rows'))} rows", flush=True)
        summary = find_summary_csv(year)
        if summary:
            if dry_run:
                results.append({"year": year, "summary": str(summary), "marks_from": summary_marks(summary, year)[1]})
            else:
                results.append(ingest_zaim_summary(sb, year, summary, dry_run=False))
                print(f"# finance summary {year}: {results[-1].get('categories')} cats", flush=True)
        elif only_years is not None:
            print(f"# finance summary {year}: サマリー CSV が無いので、年×費目は前のまま"
                  f"（明細から作るのは --category-from-txns --year {year}）", flush=True)
    if not dry_run and sb:
        sb.table("sync_meta").upsert(
            {
                "key": "kurashift_finance_history_ingested_at",
                "value": jst_now().isoformat(timespec="seconds"),
                "updated_at": jst_now().isoformat(timespec="seconds"),
            },
            on_conflict="key",
        ).execute()
    return {"ok": True, "years": years, "results": results}


# ----- lifeplan -----


def applescript_list_sheets(path: Path) -> list[str]:
    script = f'''
set docPath to POSIX file "{path}"
tell application "Numbers"
    open docPath
    delay 0.8
    set theDoc to front document
    set names to name of every sheet of theDoc
    close theDoc saving no
    set AppleScript's text item delimiters to "||"
    return names as text
end tell
'''
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "list sheets failed")
    return [x for x in proc.stdout.strip().split("||") if x]


SEP = "\u241f"  # unit separator proxy（セル内の | や改行と衝突しにくい）


def applescript_list_tables(path: Path, sheet: str) -> list[str]:
    script = f'''
set docPath to POSIX file "{path}"
tell application "Numbers"
    open docPath
    delay 0.8
    set theDoc to front document
    try
        set theSheet to sheet "{sheet}" of theDoc
        set names to name of every table of theSheet
    on error errMsg
        close theDoc saving no
        return "ERR|" & errMsg
    end try
    close theDoc saving no
    set AppleScript's text item delimiters to "||"
    return names as text
end tell
'''
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "list tables failed")
    out = proc.stdout.strip()
    if out.startswith("ERR|"):
        raise RuntimeError(out[4:])
    return [x for x in out.split("||") if x]


def applescript_dump_table(
    path: Path, sheet: str, table: str, *, max_cols: int = 90, max_rows: int = 250
) -> dict:
    """任意シート／表の生グリッド。区切りは SEP（セル内 | 対策）。"""
    script = f'''
set docPath to POSIX file "{path}"
set sep to "{SEP}"
tell application "Numbers"
    open docPath
    delay 1.0
    set theDoc to front document
    try
        set theSheet to sheet "{sheet}" of theDoc
        set theTable to table "{table}" of theSheet
    on error errMsg
        close theDoc saving no
        return "ERR|" & errMsg
    end try
    set rowCount to row count of theTable
    set colCount to column count of theTable
    if colCount > {max_cols} then set colCount to {max_cols}
    if rowCount > {max_rows} then set rowCount to {max_rows}
    set out to "META" & sep & rowCount & sep & colCount & linefeed
    repeat with r from 1 to rowCount
        set rowLine to (r as text)
        repeat with c from 1 to colCount
            try
                set v to value of cell r of column c of theTable
                if v is missing value then
                    set t to ""
                else
                    set t to v as text
                end if
            on error
                set t to ""
            end try
            set t to my replaceText(t, sep, "/")
            set t to my replaceText(t, linefeed, " ")
            set rowLine to rowLine & sep & t
        end repeat
        set out to out & rowLine & linefeed
    end repeat
    close theDoc saving no
    return out
end tell

on replaceText(theText, searchString, replacementString)
    set AppleScript's text item delimiters to searchString
    set theItems to every text item of theText
    set AppleScript's text item delimiters to replacementString
    set theText to theItems as string
    set AppleScript's text item delimiters to ""
    return theText
end replaceText
'''
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "dump failed")
    text = proc.stdout.strip()
    if text.startswith("ERR|"):
        raise RuntimeError(text[4:])
    lines = [ln for ln in text.splitlines() if ln]
    if not lines or not lines[0].startswith("META" + SEP):
        raise RuntimeError("unexpected dump output")
    meta = lines[0].split(SEP)
    rc, cc = int(meta[1]), int(meta[2])
    grid = []
    for ln in lines[1:]:
        parts = ln.split(SEP)
        try:
            rnum = int(parts[0])
        except ValueError:
            continue
        grid.append({"r": rnum, "cells": parts[1:]})
    return {"row_count": rc, "col_count": cc, "grid": grid}


def make_reader(name: str) -> SimpleNamespace:
    """.numbers の読み方。file＝ファイルを直接読む / app＝Numbers.app を画面で開く。"""
    if name == "file":
        nf = numbers_file_read
        return SimpleNamespace(name=name, list_sheets=nf.list_sheets, list_tables=nf.list_tables,
                               dump_table=nf.dump_table, extract_plan=nf.extract_plan)
    return SimpleNamespace(name=name, list_sheets=applescript_list_sheets, list_tables=applescript_list_tables,
                           dump_table=applescript_dump_table, extract_plan=extract_plan)


def cashflow_named_tables() -> tuple[str, list[str]]:
    sheets = (playbook().get("numbers") or {}).get("sheets") or {}
    cf = str(sheets.get("cashflow") or "キャッシュフロー")
    named = [str(v) for v in (sheets.get("cashflow_tables") or {}).values() if v]
    return cf, named


def upsert_table_dump(sb: Any, version: dict, sheet: str, table: str, reader: SimpleNamespace) -> None:
    path = Path(version["source_path"])
    dump = reader.dump_table(path, sheet, table)
    sb.table("kurashift_lifeplan_sheet_dumps").upsert(
        {
            "version_id": version["id"],
            "sheet_name": sheet,
            "table_name": table,
            "row_count": dump["row_count"],
            "col_count": dump["col_count"],
            "payload": {"grid": dump["grid"], "source": "legacy_table_dump"},
        },
        on_conflict="version_id,sheet_name,table_name",
    ).execute()


def dump_named_cashflow_tables(sb: Any, version: dict, reader: SimpleNamespace) -> int:
    """正本のキャッシュフロー表（ライフイベント含む）を名前指定で保存。"""
    path = Path(version["source_path"])
    cf_sheet, named = cashflow_named_tables()
    if not named:
        return 0
    try:
        tables = reader.list_tables(path, cf_sheet)
    except Exception as e:
        print(f"# dump named skip {version.get('version_key')} {cf_sheet}: {e}", flush=True)
        return 0
    dumped = 0
    for table in named:
        if table not in tables:
            continue
        try:
            upsert_table_dump(sb, version, cf_sheet, table, reader)
            dumped += 1
        except Exception as e:
            print(f"# dump skip {version.get('version_key')} {cf_sheet}/{table}: {e}", flush=True)
    return dumped


def dump_legacy_sheets(sb: Any, version: dict, reader: SimpleNamespace, *, per_sheet: int = 3) -> int:
    """表名が現行と違う旧版向け。各シートの先頭表を生保存。"""
    path = Path(version["source_path"])
    sheets = list(version.get("sheet_names") or [])
    if not sheets:
        return 0
    cf_sheet, cf_named = cashflow_named_tables()
    dumped = 0
    for sheet in sheets:
        try:
            tables = reader.list_tables(path, sheet)
        except Exception:
            continue
        if sheet == cf_sheet and cf_named:
            pick = [t for t in cf_named if t in tables]
            for t in tables[:per_sheet]:
                if t not in pick:
                    pick.append(t)
        else:
            pick = tables[:per_sheet]
        for table in pick:
            try:
                upsert_table_dump(sb, version, sheet, table, reader)
                dumped += 1
            except Exception as e:
                print(f"# dump skip {version.get('version_key')} {sheet}/{table}: {e}", flush=True)
    return dumped

def find_unreadable(files: list[Path]) -> dict[Path, str]:
    """直接は読めないファイルと、その理由。"""
    out: dict[Path, str] = {}
    for path in files:
        try:
            numbers_file_read.load(path)
        except (numbers_file_read.UnreadableNumbers, subprocess.TimeoutExpired) as e:
            out[path] = str(e)[:200]
            print(f"# unreadable: {path.name}（前の取り込みを残す）: {out[path]}", flush=True)
    return out


def register_versions(
    sb: Any, files: list[Path], *, dry_run: bool, skip: dict[Path, str] | None = None
) -> list[dict]:
    """版を登録する。skip のファイルは登録し直さない（版の名前の決め方だけ、全部のファイルでそろえる）。"""
    canonical = canonical_numbers_path()
    out = []
    for path in files:
        as_of = parse_as_of_from_name(path.name) or date.fromtimestamp(path.stat().st_mtime)
        key = version_key_from_path(path)
        # 衝突回避
        if any(x["version_key"] == key for x in out):
            key = f"{key}_{path.parent.name}"
        st = path.stat()
        row = {
            "version_key": key,
            "as_of": as_of.isoformat(),
            "source_path": str(path),
            "source_filename": path.name,
            "label": path.stem,
            "is_canonical": (
                path.resolve() == canonical.resolve()
                if canonical is not None and canonical.exists()
                else key == CANONICAL_KEY
            ),
            "file_mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            "file_size_bytes": st.st_size,
            "extract_status": "pending",
            "updated_at": jst_now().isoformat(timespec="seconds"),
        }
        out.append(row)
    out = [r for r in out if Path(r["source_path"]) not in (skip or {})]
    if dry_run:
        return out
    upsert_chunks(sb, "kurashift_lifeplan_versions", out, on_conflict="version_key", size=50)
    return out


def extract_structured_budget(sb: Any, version: dict, years: list[int], reader: SimpleNamespace) -> dict:
    """表1 の計画を年ごとに取り込む。列は見出しから決める（plan_layout）。

    月別の12列はそのファイルの計画年の分だけ。ほかの年は年計の列しか無いので、
    年計を12等分して入れる（合計は Numbers の年計と一致する。月ごとの配分は実際の計画ではない）。
    「<年>月別_資金繰り」シートがあるファイルは、月別の年だけ不動産（個人事業・法人）と収入も入れる。
    """
    path = Path(version["source_path"])
    version_id = version["id"]
    exact, skip_patterns = load_mapping(ZAIM_SYNC / "budget_category_map.yaml")
    plan = reader.extract_plan(path, BUDGET_SHEET, BUDGET_TABLE, years, exact, skip_patterns)
    cashflow = (
        extract_cashflow(reader, path, BUDGET_SHEET, BUDGET_TABLE, plan.monthly_year)
        if plan.monthly_year in years else []
    )
    all_recs = [
        {
            "version_id": version_id,
            "plan_year": rec["year"],
            "month": rec["month"],
            "numbers_category": rec["numbers_category"],
            "category_key": rec.get("category_key"),
            "amount_yen": rec["amount_yen"],
            "series": rec.get("series", "plan"),
        }
        for rec in [*plan.records, *cashflow]
    ]
    expense = [r for r in all_recs if r["series"] != INCOME_SERIES]
    income = [r for r in all_recs if r["series"] == INCOME_SERIES]
    errors = [f"{plan.monthly_year}:月別の合計が年計と違う {label}" for label in plan.mismatched]
    # 差し替え（読めた時だけ。上で例外になれば前の行を残す）
    sb.table("kurashift_lifeplan_budget_rows").delete().eq("version_id", version_id).execute()
    for i in range(0, len(expense), 200):
        sb.table("kurashift_lifeplan_budget_rows").insert(expense[i : i + 200]).execute()
    written = len(expense)
    # 収入は後から入れる。series の制約が古い DB でも、支出の行は残る
    if income:
        try:
            sb.table("kurashift_lifeplan_budget_rows").insert(income).execute()
            written += len(income)
        except Exception as e:
            errors.append(f"{plan.monthly_year}:収入の行を入れられない（plan_income のマイグレーションが未適用か確認） {e}")
    return {
        "budget_rows": written,
        "errors": errors,
        "monthly_year": plan.monthly_year,
        "annual_only_years": plan.annual_only_years,
        "years_without_plan": plan.missing_years,
    }


def extract_one_version(
    sb: Any, version: dict, reader: SimpleNamespace, *, dump_sheet: bool, structured_years: list[int] | None
) -> dict:
    path = Path(version["source_path"])
    notes: list[str] = []
    sheet_names: list[str] = []
    status = "ok"
    result: dict[str, Any] = {"version_key": version["version_key"]}

    try:
        sheet_names = reader.list_sheets(path)
        result["sheets"] = sheet_names
    except Exception as e:
        notes.append(f"sheets:{e}")
        status = "failed"
        result["error"] = str(e)

    years = structured_years
    if years is None:
        as_of = date.fromisoformat(version["as_of"])
        # 正本は広め、旧版は前後2年
        if version.get("is_canonical"):
            years = list(range(max(2018, as_of.year - 4), as_of.year + 3))
        else:
            years = list(range(max(2018, as_of.year - 1), as_of.year + 2))

    if status != "failed":
        try:
            ex = extract_structured_budget(sb, version, years, reader)
            result.update(ex)
            if ex["errors"] and ex["budget_rows"] == 0:
                status = "partial"
                notes.extend(ex["errors"][:3])
            elif ex["errors"]:
                status = "partial"
                notes.append(f"partial_years:{len(ex['errors'])}")
        except Exception as e:
            notes.append(f"structured:{e}")
            status = "partial"

    # 正本はライフイベント（表3）を含むキャッシュフロー表を名前指定で保存
    if status != "failed" and version.get("is_canonical"):
        try:
            n_cf = dump_named_cashflow_tables(sb, version, reader)
            result["cashflow_dumps"] = n_cf
        except Exception as e:
            notes.append(f"cashflow_dump:{e}")

    # 現行表名で取れない／明示 dump 時 → シート内の表を生保存
    need_legacy = dump_sheet or not result.get("budget_rows")
    if status != "failed" and need_legacy:
        try:
            n_dump = dump_legacy_sheets(
                sb, {**version, "sheet_names": sheet_names or version.get("sheet_names")}, reader
            )
            result["sheet_dumps"] = n_dump
            if n_dump and not result.get("budget_rows"):
                status = "ok"
            elif n_dump and status == "partial":
                notes.append(f"legacy_dumps:{n_dump}")
        except Exception as e:
            notes.append(f"legacy_dump:{e}")

    sb.table("kurashift_lifeplan_versions").update(
        {
            "extract_status": status,
            "extract_notes": "; ".join(notes)[:2000] if notes else None,
            "sheet_names": sheet_names,
            "updated_at": jst_now().isoformat(timespec="seconds"),
            "metadata": {
                "budget_rows": result.get("budget_rows"),
                "sheet_dumps": result.get("sheet_dumps"),
                "structured_years": years,
                "monthly_year": result.get("monthly_year"),
                "annual_only_years": result.get("annual_only_years"),
                "years_without_plan": result.get("years_without_plan"),
            },
        }
    ).eq("id", version["id"]).execute()
    # 参照用に plan_snapshots へ要約も1件
    if result.get("budget_rows"):
        sb.table("kurashift_plan_snapshots").insert(
            {
                "label": f"numbers_{version['version_key']}",
                "fiscal_year": date.fromisoformat(version["as_of"]).year,
                "snapshot_at": version["as_of"],
                "metrics": {
                    "kind": "lifeplan_version",
                    "version_key": version["version_key"],
                    "budget_rows": result.get("budget_rows"),
                    "sheets": sheet_names[:20],
                    "source_path": version["source_path"],
                },
                "notes": f"history ingest from {version['source_filename']}",
            }
        ).execute()

    result["extract_status"] = status
    result["notes"] = notes
    return result


def run_lifeplan(
    *,
    dry_run: bool,
    extract: bool,
    dump_sheet: bool,
    reader_name: str = "file",
    exclude: tuple[str, ...] = COPY_MARKS,
) -> dict:
    files = discover_numbers_files(exclude)
    print(f"# discovered {len(files)} .numbers under {LIFEPLAN_DIR}", flush=True)
    if dry_run:
        preview = []
        for p in files:
            preview.append(
                {
                    "file": p.name,
                    "as_of": (parse_as_of_from_name(p.name) or date.fromtimestamp(p.stat().st_mtime)).isoformat(),
                    "key": version_key_from_path(p),
                    "bytes": p.stat().st_size,
                }
            )
        return {"ok": True, "dry_run": True, "files": preview}

    unreadable: dict[Path, str] = {}
    if extract and reader_name == "file":
        # 書く前に、読める物と読めない物を分ける。読めない版の行は触らない
        numbers_file_read.require_available()
        unreadable = find_unreadable(files)
        canonical = canonical_numbers_path()
        if canonical in unreadable:
            raise SystemExit(f"正本が読めません（何も書いていません）: {unreadable[canonical]}")
    reader = make_reader(reader_name)

    sb = sb_client()
    registered = {r["version_key"] for r in register_versions(sb, files, dry_run=False, skip=unreadable)}
    vers = (
        sb.table("kurashift_lifeplan_versions")
        .select("*")
        .order("as_of")
        .execute()
        .data
        or []
    )
    # DB にだけ残る版（ファイルが無い・対象外）は読み直さない
    vers = [v for v in vers if v["version_key"] in registered]
    extracts = []
    if extract:
        for v in vers:
            print(f"# extracting {v['version_key']} ({v['source_filename']}) …", flush=True)
            try:
                extracts.append(
                    extract_one_version(sb, v, reader, dump_sheet=dump_sheet, structured_years=None)
                )
            except Exception as e:
                extracts.append({"version_key": v["version_key"], "error": str(e)})
                sb.table("kurashift_lifeplan_versions").update(
                    {
                        "extract_status": "failed",
                        "extract_notes": str(e)[:2000],
                        "updated_at": jst_now().isoformat(timespec="seconds"),
                    }
                ).eq("id", v["id"]).execute()
            print(f"#   → {extracts[-1].get('extract_status') or extracts[-1].get('error')} "
                  f"budget_rows={extracts[-1].get('budget_rows')}", flush=True)

    sb.table("sync_meta").upsert(
        {
            "key": "kurashift_lifeplan_history_ingested_at",
            "value": jst_now().isoformat(timespec="seconds"),
            "updated_at": jst_now().isoformat(timespec="seconds"),
        },
        on_conflict="key",
    ).execute()
    return {
        "ok": True,
        "versions": len(vers),
        "extracts": extracts,
        "registered": [v["version_key"] for v in vers],
        "reader": reader_name,
        "unreadable": {p.name: why for p, why in unreadable.items()},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="KURASHIFT history → Supabase")
    ap.add_argument("--finance", action="store_true", help="Zaim 年度CSVを取込")
    ap.add_argument("--lifeplan", action="store_true", help="Life Plan .numbers を登録")
    ap.add_argument("--all", action="store_true", help="finance + lifeplan")
    ap.add_argument(
        "--category-from-txns",
        action="store_true",
        help="取引明細から費目年次を作る（サマリーCSVが無い年向け）",
    )
    ap.add_argument(
        "--years",
        default="",
        help="カンマ区切り年度（--category-from-txns 用。例: 2022,2023,2024）",
    )
    ap.add_argument(
        "--year",
        type=parse_years,
        help="--finance の対象の年（例: 2026 / 2025,2026）。その年だけ消して入れ直す。無ければ全部の年",
    )
    ap.add_argument("--extract", action="store_true", help="Numbers から予算を抽出")
    ap.add_argument(
        "--reader",
        choices=("file", "app"),
        default="file",
        help="--extract の読み方。file=ファイルを直接読む（既定） / app=Numbers.app を画面で開く",
    )
    ap.add_argument("--exclude", action="append", default=[], metavar="文字",
                    help="ファイル名にこの文字を含む .numbers を外す（何回でも）")
    ap.add_argument("--include-copies", action="store_true", help="写し・バックアップも対象に入れる")
    ap.add_argument("--dump-sheet", action="store_true", help="月別予算表の生グリッドも保存")
    ap.add_argument("--no-metrics-push", action="store_true", help="metrics テーブルへの月次pushを省略")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    if not (args.finance or args.lifeplan or args.all or args.category_from_txns):
        ap.error("--finance / --lifeplan / --all / --category-from-txns のいずれかを指定")
    if args.year and not (args.finance or args.all or args.category_from_txns):
        ap.error("--year は --finance か --category-from-txns と使う")

    STATE.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"at": jst_now().isoformat(timespec="seconds")}

    if args.category_from_txns:
        years = [int(x.strip()) for x in args.years.split(",") if x.strip()] or args.year
        if not years:
            years = [2022, 2023, 2024]
        print("# === category_from_txns ===", flush=True)
        report["category_from_txns"] = run_category_from_txns(years, dry_run=args.dry_run)

    if args.all or args.finance:
        print("# === finance ===", flush=True)
        report["finance"] = run_finance(
            dry_run=args.dry_run,
            push_metrics=not args.no_metrics_push and not args.dry_run,
            only_years=args.year,
        )
    if args.all or args.lifeplan:
        print("# === lifeplan ===", flush=True)
        report["lifeplan"] = run_lifeplan(
            dry_run=args.dry_run,
            extract=args.extract and not args.dry_run,
            dump_sheet=args.dump_sheet,
            reader_name=args.reader,
            exclude=(() if args.include_copies else COPY_MARKS) + tuple(args.exclude),
        )

    out_path = STATE / f"ingest_{jst_now().strftime('%Y%m%d_%H%M%S')}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"# wrote {out_path}", flush=True)
    print(json.dumps({k: (v if k != "finance" else {"years": v.get("years"), "n": len(v.get("results") or [])})
                      if isinstance(v, dict) else v
                      for k, v in report.items()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
