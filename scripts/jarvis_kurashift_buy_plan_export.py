#!/usr/bin/env python3
"""canonical 買い進めプランを STEP3 互換の簡易 Excel に export（運営共有用）。

何をする:
  Supabase の canonical な買い進めプラン（kurashift_buy_plan_versions の is_canonical=true の1版）と、
  その版の events / criteria / constraints を読み、3シートの xlsx を1つ書き出す。読むだけで DB は変えない。
  送信・アップロードはしない（書き出し先が OneDrive の同期フォルダなら、同期は OneDrive 側の働き）。

入力:
  Supabase の表 kurashift_buy_plan_versions / _events / _criteria / _constraints（先に
  scripts/jarvis_kurashift_buy_plan_ingest.py で取り込んでおく）。

出力:
  <書き出し先>/KURASHIFT_STEP3export_<version_key>_<YYYYmmdd_HHMM>.xlsx
  シート: STEP3 夢を叶えるプランニングシート（31字で切る）／物件購入検討エリア・条件／プランニング制約
  標準出力: 「📎 buy_plan_export: <パス>」と件数の2行（ジョブ worker がこの形を読む）。

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密）
      環境変数に無ければ、秘密の .env（JARVIS_PRIVATE_ENV_FILE、無ければ <リポ>/.env.jarvis_private）から読む。
      環境変数に在る値は上書きしない。値は表示しない。
  KURASHIFT_BUY_PLAN_EXPORT_DIR（任意）書き出し先。無ければ
      $HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/05_【購入】買い進めプランニング/exports
      （従来どおり）。--out-dir が最優先。

終了コード:
  0 書き出した（--dry-run は設定を表示しただけ）
  1 Supabase の URL・鍵が無い／canonical 版が無い（従来どおりメッセージを出して止まる）

画面:
  ブラウザ・Selenium・画面ロック解除は使わない（openpyxl と supabase だけ）。ssh や launchd からも同じに動く。

起動例:
  cd <リポ> && python3 scripts/jarvis_kurashift_buy_plan_export.py
  python3 scripts/jarvis_kurashift_buy_plan_export.py --out-dir /tmp/buy_plan_exports
  python3 scripts/jarvis_kurashift_buy_plan_export.py --dry-run   # 書き出し先・鍵の有無だけ表示（通信しない）
  （Mac の既定は ~/selenium_env/venv/bin/python。openpyxl と supabase が入っていればどの Python でもよい）
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

REPO = Path(__file__).resolve().parents[1]
OUT_DIR_ENV = "KURASHIFT_BUY_PLAN_EXPORT_DIR"
ONEDRIVE_ROOT_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
OUT_DIR_REL_DEFAULT = Path("215_神・大家さん倶楽部/05_【購入】買い進めプランニング/exports")
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
STEP3 = "STEP3 夢を叶えるプランニングシート（ver3.0)"


def default_out_dir(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ONEDRIVE_ROOT_DEFAULT / OUT_DIR_REL_DEFAULT


def resolve_out_dir(
    cli: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Path:
    """書き出し先: --out-dir → KURASHIFT_BUY_PLAN_EXPORT_DIR → 従来の OneDrive の場所。"""
    env = os.environ if env is None else env
    if cli and cli.strip():
        return Path(cli.strip()).expanduser()
    val = (env.get(OUT_DIR_ENV) or "").strip()
    if val:
        return Path(val).expanduser()
    return default_out_dir(home)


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


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


HEADERS = [
    "メモ",
    "No.",
    "購入・売却",
    "自己資金",
    "時期",
    "個人/法人",
    "立地",
    "構造",
    "築年",
    "価格(万円)",
    "利回り",
    "リフォーム額",
    "諸経費",
    "銀行",
    "融資額",
    "頭金",
    "金利",
    "借入年数",
    "物件名",
    "売却戦略",
]

EVENT_KEYS = [
    "memo",
    "row_no",
    "action",
    None,  # 自己資金は extras.self_funds
    "event_date",
    "entity",
    "location",
    "structure",
    "built_year",
    "price_man",
    "yield_pct",
    "reno_man",
    "cost_man",
    "bank",
    "loan_man",
    "down_man",
    "rate_pct",
    "loan_years",
    "property_name",
    "sale_strategy",
]

CONSTRAINT_HEADERS = [
    "更新日",
    "種別",
    "保証",
    "融資先",
    "融資枠",
    "個人属性",
    "期間/金利",
    "条件_物件",
    "条件_収入",
    "条件_地理",
]

CONSTRAINT_KEYS = [
    "updated_on",
    "collateral_type",
    "guarantor",
    "lender",
    "limit_note",
    "attr_note",
    "rate_term",
    "prop_cond",
    "income_cond",
    "geo_cond",
]


def event_row(e: Mapping[str, Any]) -> list[Any]:
    row: list[Any] = []
    for k in EVENT_KEYS:
        if k is None:
            row.append((e.get("extras") or {}).get("self_funds"))
        else:
            row.append(e.get(k))
    return row


def constraint_row(c: Mapping[str, Any]) -> list[Any]:
    return [c.get(k) for k in CONSTRAINT_KEYS]


def title_line(version: Mapping[str, Any]) -> str:
    return f"export from KURASHIFT canonical={version['version_key']} as_of={version.get('as_of')}"


def output_path(out_dir: Path, version_key: str, now: Optional[datetime] = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M")
    return out_dir / f"KURASHIFT_STEP3export_{version_key}_{stamp}.xlsx"


def fetch_plan(sb: Any) -> dict[str, Any]:
    ver = (
        sb.table("kurashift_buy_plan_versions")
        .select("id, version_key, label, as_of")
        .eq("is_canonical", True)
        .limit(1)
        .execute()
    )
    v = (ver.data or [None])[0]
    if not v:
        raise SystemExit("canonical buy plan がありません。先に ingest してください")
    events = (
        sb.table("kurashift_buy_plan_events")
        .select("*")
        .eq("version_id", v["id"])
        .order("row_no")
        .execute()
    )
    criteria = (
        sb.table("kurashift_buy_plan_criteria")
        .select("kind, raw_text, sort_order")
        .eq("version_id", v["id"])
        .order("sort_order")
        .execute()
    )
    constraints = (
        sb.table("kurashift_buy_plan_constraints")
        .select("*")
        .eq("version_id", v["id"])
        .order("row_no")
        .execute()
    )
    return {
        "version": v,
        "events": events.data or [],
        "criteria": criteria.data or [],
        "constraints": constraints.data or [],
    }


def build_workbook(plan: Mapping[str, Any]) -> Any:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = STEP3[:31]
    # 簡易ヘッダ（運営共有用の互換骨格。完全レイアウトではない）
    ws.append([title_line(plan["version"])])
    ws.append([])
    ws.append(HEADERS)
    for e in plan["events"]:
        ws.append(event_row(e))

    ws2 = wb.create_sheet("物件購入検討エリア・条件")
    for c in plan["criteria"]:
        ws2.append([c.get("raw_text")])

    ws3 = wb.create_sheet("プランニング制約")
    ws3.append(CONSTRAINT_HEADERS)
    for c in plan["constraints"]:
        ws3.append(constraint_row(c))
    return wb


def export(plan: Mapping[str, Any], out_dir: Path, now: Optional[datetime] = None) -> Path:
    wb = build_workbook(plan)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = output_path(out_dir, plan["version"]["version_key"], now)
    wb.save(out)
    return out


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="canonical 買い進めプランを STEP3 互換の簡易 Excel に書き出す")
    ap.add_argument("--out-dir", help=f"書き出し先（既定: {OUT_DIR_ENV}、無ければ OneDrive の従来の場所）")
    ap.add_argument("--dry-run", action="store_true", help="書き出し先と鍵の有無だけ表示（通信・書き込みなし）")
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None, client: Any = None) -> int:
    args = parse_args(argv)
    out_dir = resolve_out_dir(args.out_dir)
    if client is None:
        load_supabase_env()
    if args.dry_run:
        print(f"out_dir={out_dir}")
        for k in SUPABASE_KEYS:
            print(f"{k}={'set' if (os.environ.get(k) or '').strip() else 'missing'}")
        return 0

    sb = client if client is not None else sb_client()
    plan = fetch_plan(sb)
    out = export(plan, out_dir)
    print(f"📎 buy_plan_export: {out}")
    print(f"  events={len(plan['events'])} criteria={len(plan['criteria'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
