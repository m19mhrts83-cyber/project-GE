#!/usr/bin/env python3
"""見直し日を過ぎた判断の一覧と、確信度・見直し日の付け方（アイテム458 E）。AI は呼ばない。

  python3 scripts/jarvis_decisions_review_due.py list                       # 見直し待ち（見直し日 ≦ 今日・見直し済みでない）
  python3 scripts/jarvis_decisions_review_due.py set --id 123 --confidence 中 --review-on 2027-01-31
  python3 scripts/jarvis_decisions_review_due.py done --id 123              # 見直した（一覧から外れる）
出力は番号・入口・内容の種類・日付だけ（判断の中身は出さない）。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_heartbeat as hb  # noqa: E402

JST = timezone(timedelta(hours=9))
LEVELS = ("高", "中", "低")


def is_due(row: dict[str, Any], today: date) -> bool:
    """見直し待ち＝見直し日を過ぎた（今日を含む）・まだ見直していない"""
    r = row.get("review_on")
    return bool(r) and not row.get("reviewed_on") and date.fromisoformat(str(r)[:10]) <= today


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("set")
    s.add_argument("--id", type=int, required=True)
    s.add_argument("--confidence", choices=LEVELS)
    s.add_argument("--review-on")
    d = sub.add_parser("done")
    d.add_argument("--id", type=int, required=True)
    a = ap.parse_args(argv)
    hb.load_env()
    today = datetime.now(JST).date()
    if a.cmd == "list":
        rows = hb.rest("GET", f"owner_decisions?select=id,decided_at,surface,action,confidence,review_on,reviewed_on&review_on=lte.{today.isoformat()}&reviewed_on=is.null&order=review_on.asc&limit=200") or []
        print(f"見直し待ち {len(rows)}件（{today}）")
        for r in rows:
            print(f"  #{r['id']} 見直し日 {r['review_on']} 確信度 {r.get('confidence') or '—'} 入口 {r.get('surface')} 種類 {r.get('action')} 判断日 {str(r['decided_at'])[:10]}")
        return 0
    if a.cmd == "set":
        body: dict[str, Any] = {}
        if a.confidence:
            body["confidence"] = a.confidence
        if a.review_on:
            body["review_on"] = date.fromisoformat(a.review_on).isoformat()
        if not body:
            raise SystemExit("--confidence か --review-on のどちらかは要ります")
        hb.rest("PATCH", f"owner_decisions?id=eq.{a.id}", body, prefer="return=minimal")
        print(f"#{a.id} を更新しました")
        return 0
    hb.rest("PATCH", f"owner_decisions?id=eq.{a.id}", {"reviewed_on": today.isoformat()}, prefer="return=minimal")
    print(f"#{a.id} を見直し済みにしました")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
