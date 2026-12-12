#!/usr/bin/env python3
"""KPI タブへ値を書き込む口（アイテム458）。AI は呼ばない。足すだけ（既存の値は同じ週・同じ月だけ置き換える）。

  # 週1の1問（大佐が土曜の見直しで書く）。配分は時間。キー: space realestate ai_team ai_consult family_health
  python3 scripts/jarvis_owner_checkin.py checkin --week 2026-12-07 --alloc space=5,realestate=10,ai_team=20,ai_consult=3,family_health=12 --space-step yes --note "ひと言"
  # 全体の返済比率（月1・%）。取れなければ書かない（画面は「記録なし」）
  python3 scripts/jarvis_owner_checkin.py ratio --month 2026-12 --pct 41.5
  # 月 CF の道筋の設定: 1件あたりの CF の目安（円）。値は Supabase の sync_meta にだけ置き、公開リポには書かない
  python3 scripts/jarvis_owner_checkin.py cf-setting --per-deal-yen 30000
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_heartbeat as hb  # noqa: E402

JST = timezone(timedelta(hours=9))
AREAS = ("space", "realestate", "ai_team", "ai_consult", "family_health")
AREA_LABEL = {"space": "宇宙", "realestate": "不動産", "ai_team": "AIチーム", "ai_consult": "AIコンサル", "family_health": "家族・健康"}
SETTING_KEY = "kpi_cf_path_settings"


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def parse_alloc(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for part in [p for p in text.split(",") if p.strip()]:
        k, _, v = part.partition("=")
        k = k.strip()
        if k not in AREAS:
            raise ValueError(f"領域は {' / '.join(AREAS)} のどれか: {k}")
        x = float(v)
        if x < 0 or x > 168:
            raise ValueError(f"時間が範囲外（0〜168）: {k}={v}")
        out[k] = x
    return out


def parse_yes_no(v: str | None) -> bool | None:
    if v is None or v == "":
        return None
    if v in ("yes", "y", "true", "1", "はい"):
        return True
    if v in ("no", "n", "false", "0", "いいえ"):
        return False
    raise ValueError("--space-step は yes / no")


def checkin_row(week: str | None, alloc: str, step: str | None, note: str | None, today: date | None = None) -> dict[str, Any]:
    d = date.fromisoformat(week) if week else monday_of(today or datetime.now(JST).date())
    if d.weekday() != 0:
        d = monday_of(d)  # 月曜に寄せる
    row: dict[str, Any] = {"week_start": d.isoformat(), "alloc": parse_alloc(alloc), "space_step": parse_yes_no(step),
                           "updated_at": datetime.now(JST).isoformat(timespec="seconds")}
    if note:
        row["note"] = note[:400]
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("checkin")
    c.add_argument("--week")
    c.add_argument("--alloc", default="")
    c.add_argument("--space-step")
    c.add_argument("--note")
    r = sub.add_parser("ratio")
    r.add_argument("--month", required=True, help="YYYY-MM")
    r.add_argument("--pct", type=float, required=True)
    s = sub.add_parser("cf-setting")
    s.add_argument("--per-deal-yen", type=int, required=True)
    a = ap.parse_args(argv)
    hb.load_env()
    if a.cmd == "checkin":
        row = checkin_row(a.week, a.alloc, a.space_step, a.note)
        hb.rest("POST", "owner_weekly_checkin?on_conflict=week_start", [row], prefer="resolution=merge-duplicates,return=minimal")
        print(f"週 {row['week_start']} を書きました（配分 {len(row['alloc'])}領域・宇宙の一歩 {row['space_step']}）")
    elif a.cmd == "ratio":
        if not (0 <= a.pct <= 100):
            raise SystemExit("--pct は 0〜100")
        rec = date.fromisoformat(f"{a.month}-01").isoformat()
        hb.rest("POST", "metrics?on_conflict=metric,entity,recorded_at",
                [{"metric": "kpi_repayment_ratio", "entity": "all", "value": a.pct, "unit": "%", "recorded_at": rec, "payload": {"month": a.month}}],
                prefer="resolution=merge-duplicates,return=minimal")
        print(f"返済比率 {a.month} を書きました")
    else:
        if a.per_deal_yen <= 0:
            raise SystemExit("--per-deal-yen は正の数")
        hb.rest("POST", "sync_meta?on_conflict=key",
                {"key": SETTING_KEY, "value": json.dumps({"per_deal_cf_yen": a.per_deal_yen}), "updated_at": datetime.now(JST).isoformat(timespec="seconds")},
                prefer="resolution=merge-duplicates,return=minimal")
        print("月 CF の道筋の設定を書きました（値はここには出しません）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
