#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UI/UX 磨き係（817）の隊長が使う小さな CLI。AI は呼ばない。

  pick --date YYYY-MM-DD   今週のアプリ（週替わりの表）と、未済の改善ポイント一覧を JSON で出す
  mark --app X --axis Y --status done --pr URL   採点表の改善ポイントに 済み／対応中 を付ける

週替わり: 第1週 dashboard／第2週 kurashift／第3週 loopware／第4・5週 採点し直し。
週の数え方: 月曜始まりで、その月の1日を含む週が第1週。
初回だけ例外: 2026-12-07 の週はダッシュボードから始める（FIRST_RUN_OVERRIDE）。
採点表: apps/jarvis-dashboard/config/uiux_scorecard.json（最新の evaluations の improvements を読み書き）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
SCORECARD = REPO / "apps" / "jarvis-dashboard" / "config" / "uiux_scorecard.json"
WEEK_APPS = {1: "dashboard", 2: "kurashift", 3: "loopware"}
# 週の月曜 → アプリ（初回だけ。大佐の仮決め 2026-12-06）
FIRST_RUN_OVERRIDE = {"2026-12-07": "dashboard"}
STATUSES = ("todo", "doing", "done")


def week_of_month(d: date) -> int:
    monday = d - timedelta(days=d.weekday())
    first = d.replace(day=1)
    first_monday = first - timedelta(days=first.weekday())
    return (monday - first_monday).days // 7 + 1


def load(path: Path = SCORECARD) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(data: dict, path: Path = SCORECARD) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def latest_eval(data: dict) -> dict:
    return sorted(data["evaluations"], key=lambda e: e["date"])[-1]


def status_of(m: dict) -> str:
    return m.get("status") if m.get("status") in ("doing", "done") else "todo"


def pending(data: dict, app: str) -> list[dict]:
    out = []
    for i, m in enumerate(latest_eval(data)["improvements"].get(app, [])):
        if status_of(m) != "done":
            out.append({"index": i, "axis": m["axis"], "gap": m["gap"], "next": m["next"], "status": status_of(m)})
    return out


def pick(d: date, data: dict) -> dict:
    monday = d - timedelta(days=d.weekday())
    wk = week_of_month(d)
    override = FIRST_RUN_OVERRIDE.get(monday.isoformat())
    app = override or WEEK_APPS.get(wk)
    res: dict = {"date": d.isoformat(), "week_monday": monday.isoformat(), "week_of_month": wk,
                 "first_run_override": bool(override)}
    if app is None:
        res.update(mode="rescore", app=None,
                   pending_by_app={a["key"]: len(pending(data, a["key"])) for a in data["apps"]},
                   note="3アプリを同じ物差しで採点し直し、改善ポイントを入れ替える。好み帳のルール案を Nody /uiux へ")
    else:
        res.update(mode="improve", app=app, pending=pending(data, app))
    return res


def mark(data: dict, app: str, axis: str, status: str, pr: str | None, on: str) -> dict:
    items = latest_eval(data)["improvements"].get(app)
    if items is None:
        raise SystemExit(f"app が見つかりません: {app}")
    cands = [m for m in items if m["axis"] == axis]
    if not cands:
        raise SystemExit(f"改善ポイントが見つかりません: {app}/{axis}")
    m = next((c for c in cands if status_of(c) != status), cands[0])
    m["status"] = status
    if status == "done":
        m["done_on"] = on
    else:
        m.pop("done_on", None)
    if pr:
        m["pr"] = pr
    return m


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pick")
    p.add_argument("--date", default=None)
    p.add_argument("--scorecard", default=str(SCORECARD))
    m = sub.add_parser("mark")
    m.add_argument("--app", required=True)
    m.add_argument("--axis", required=True)
    m.add_argument("--status", required=True, choices=STATUSES)
    m.add_argument("--pr", default=None)
    m.add_argument("--date", default=None, help="済みにした日（既定は今日 JST）")
    m.add_argument("--scorecard", default=str(SCORECARD))
    a = ap.parse_args(argv)
    path = Path(a.scorecard)
    data = load(path)
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    if a.cmd == "pick":
        d = date.fromisoformat(a.date or today)
        print(json.dumps(pick(d, data), ensure_ascii=False, indent=2))
    else:
        item = mark(data, a.app, a.axis, a.status, a.pr, a.date or today)
        save(data, path)
        print(json.dumps({"app": a.app, "updated": item}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
