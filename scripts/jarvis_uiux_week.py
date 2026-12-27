#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UI/UX 磨き係（817）の隊長が使う小さな CLI。AI は呼ばない。

毎日版（2026-12-08〜。1日1テーマ）
  today --date YYYY-MM-DD  その日のアプリ（曜日の表）と、今日のテーマ候補を JSON で出す
  score --app X --axis Y --world N --japan N --note '...' [--page P] [--pr URL] [--date]
                           直した軸を採点し直し、その日の評価として採点表に残す
  trend [--app X] [--table]  日付ごとのアプリ別・軸別の点数と平均を出す
  mark --app X --axis Y --status done --pr URL   採点表の改善ポイントに 済み／対応中 を付ける

曜日: 月・木 dashboard／火・金 kurashift／水・土 loopware／日 3アプリの採点し直しと点数の推移。
テーマの候補の順: 未済の改善ポイント（点の低い軸が先）→ まだ磨いていないページ → 磨いたのが古いページ。
ページ一覧は各アプリの app/**/page.tsx から拾う（login と api は除く。一覧の別ファイルは持たない）。
ページを最後に磨いた日は、score --page で残した評価（evaluations[].rescored）から読む。
score は直前の評価を写して触った軸だけ書き換える。過去の日付の評価は書き換えない。同じ日は1件にまとめる。
評価の scope: "app"（無ければ app とみなす）＝アプリ全体の点。"/mail" のようなページの道＝そのページだけの点。
  score --page P はページの点だけを別の評価（scope=P）に書き、アプリ全体の点（scores）は動かさない。
  アプリ全体の点が動くのは --page なしの score と日曜の全軸採点だけ。today/pending/trend/札/ホームの帯は scope=app だけを読む。
  trend --pages でページ別の点（古い順）を出す。

旧・週替わり版（pick。残してあるだけで 817 の手順では使わない）
  pick --date YYYY-MM-DD   今週のアプリ（週替わりの表）と、未済の改善ポイント一覧を JSON で出す

週替わり: 第1週 dashboard／第2週 kurashift／第3週 loopware／第4・5週 採点し直し。
週の数え方: 月曜始まりで、その月の1日を含む週が第1週。
初回だけ例外: 2026-12-07 の週はダッシュボードから始める（FIRST_RUN_OVERRIDE）。
採点表: apps/jarvis-dashboard/config/uiux_scorecard.json（最新の evaluations を読み書き）。
"""
from __future__ import annotations

import argparse
import copy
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
# 曜日（月=0）→ アプリ。日曜は採点し直し
DAY_APPS = {0: "dashboard", 3: "dashboard", 1: "kurashift", 4: "kurashift", 2: "loopware", 5: "loopware"}
WEEKDAYS = "月火水木金土日"
APP_DIRS = {"dashboard": "apps/jarvis-dashboard/app", "kurashift": "apps/trade-desk/app",
            "loopware": "apps/loopware/app"}
SKIP_SEGMENTS = {"api", "login"}
REGIONS = ("world", "japan")
SCORE_METHOD = "毎日の磨き（触った軸だけ採点し直し。他の軸は前回の点を引き継ぎ）"
PAGE_METHOD = "ページの磨き（そのページの点だけ。アプリ全体の点は動かさない）"
APP_SCOPE = "app"


def week_of_month(d: date) -> int:
    monday = d - timedelta(days=d.weekday())
    first = d.replace(day=1)
    first_monday = first - timedelta(days=first.weekday())
    return (monday - first_monday).days // 7 + 1


def load(path: Path = SCORECARD) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(data: dict, path: Path = SCORECARD) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def scope_of(e: dict) -> str:
    """評価の範囲。scope が無い過去の記録は app（アプリ全体）。"""
    return e.get("scope") or APP_SCOPE


def app_evals(data: dict) -> list[dict]:
    return [e for e in data["evaluations"] if scope_of(e) == APP_SCOPE]


def latest_eval(data: dict) -> dict:
    return sorted(app_evals(data), key=lambda e: e["date"])[-1]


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


def app_pages(app: str, repo: Path = REPO) -> list[str]:
    """画面の一覧（ルート）。固定のページが先、[id] などを含むページが後。"""
    root = repo / APP_DIRS[app]
    routes = set()
    for f in root.rglob("page.tsx"):
        parts = [p for p in f.relative_to(root).parts[:-1] if not (p.startswith("(") and p.endswith(")"))]
        if any(p in SKIP_SEGMENTS or p.startswith("_") for p in parts):
            continue
        routes.add("/" + "/".join(parts))
    return sorted(routes, key=lambda r: ("[" in r, r))


def polished_pages(data: dict, app: str) -> dict[str, str]:
    """ページ → 最後に磨いた日。"""
    out: dict[str, str] = {}
    for e in data["evaluations"]:
        for r in e.get("rescored", []):
            if r.get("app") == app and r.get("page"):
                out[r["page"]] = max(e["date"], out.get(r["page"], ""))
    return out


def candidates(data: dict, app: str, pages: list[str]) -> list[dict]:
    scores = latest_eval(data)["scores"].get(app, {})

    def low_first(p: dict) -> tuple:
        # 目標の地域（日本）の点が低い軸が先。同点は世界の点、それも同じなら採点表の並び順
        return (scores.get("japan", {}).get(p["axis"], 11), scores.get("world", {}).get(p["axis"], 11), p["index"])

    out = [{"type": "improvement", **p, "scores": {r: scores.get(r, {}).get(p["axis"]) for r in REGIONS}}
           for p in sorted(pending(data, app), key=low_first)]
    done = polished_pages(data, app)
    out += [{"type": "page", "page": p, "last_polished": None} for p in pages if p not in done]
    out += [{"type": "page", "page": p, "last_polished": done[p]}
            for p in sorted((p for p in pages if p in done), key=lambda p: (done[p], p))]
    return out


def today_theme(d: date, data: dict, repo: Path = REPO) -> dict:
    res: dict = {"date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()]}
    app = DAY_APPS.get(d.weekday())
    if app is None:
        res.update(mode="rescore", app=None, apps=[a["key"] for a in data["apps"]],
                   note="3アプリを同じ物差しで採点し直し（score）、点数の推移（trend）を確かめる")
        return res
    cands = candidates(data, app, app_pages(app, repo))
    res.update(mode="improve", app=app, theme=cands[0] if cands else None, candidates=cands)
    return res


def score(data: dict, app: str, axis: str, world: int, japan: int, note: str, on: str,
          page: str | None = None, pr: str | None = None, repo: Path = REPO) -> dict:
    if app not in [a["key"] for a in data["apps"]]:
        raise SystemExit(f"app が見つかりません: {app}")
    if axis not in [a["key"] for a in data["axes"]]:
        raise SystemExit(f"axis が見つかりません: {axis}")
    if not all(0 <= v <= 10 for v in (world, japan)):
        raise SystemExit("点数は 0〜10 です")
    if page and page not in app_pages(app, repo):
        raise SystemExit(f"ページが見つかりません: {app} {page}")
    date.fromisoformat(on)
    last = latest_eval(data)
    if on < last["date"]:
        raise SystemExit(f"最新の評価（{last['date']}）より前の日付には追記できません: {on}")
    if page:
        return score_page(data, app, page, axis, world, japan, note, on, pr)
    if on == last["date"]:
        if "rescored" not in last:
            raise SystemExit(f"{on} の評価は score で作ったものではないので書き換えません")
        ev = last
    else:
        ev = {"date": on, "method": SCORE_METHOD, "by": "Claude",
              "scores": copy.deepcopy(last["scores"]), "improvements": copy.deepcopy(last["improvements"]),
              "rescored": []}
        data["evaluations"].append(ev)
    prev = {r: ev["scores"].get(app, {}).get(r, {}).get(axis) for r in REGIONS}
    for region, value in (("world", world), ("japan", japan)):
        ev["scores"].setdefault(app, {}).setdefault(region, {})[axis] = value
    entry = {"app": app, "axis": axis, "world": world, "japan": japan, "note": note}
    if pr:
        entry["pr"] = pr
    key = (app, axis)
    ev["rescored"] = [r for r in ev["rescored"] if (r["app"], r["axis"]) != key or r.get("page")] + [entry]
    return {"date": on, "scope": APP_SCOPE, "previous": prev, "entry": entry}


def page_evals(data: dict, app: str | None = None, page: str | None = None) -> list[dict]:
    return sorted((e for e in data["evaluations"] if scope_of(e) != APP_SCOPE
                   and (app is None or e.get("app") == app) and (page is None or e["scope"] == page)),
                  key=lambda e: e["date"])


def score_page(data: dict, app: str, page: str, axis: str, world: int, japan: int, note: str, on: str,
               pr: str | None) -> dict:
    """ページの点だけを scope=page の評価に書く。アプリ全体の scores・improvements には触らない。"""
    same = [e for e in page_evals(data, app, page) if e["date"] == on]
    if same:
        ev = same[0]
    else:
        ev = {"date": on, "scope": page, "app": app, "method": PAGE_METHOD, "by": "Claude",
              "scores": {}, "rescored": []}
        data["evaluations"].append(ev)
    prev_ev = [e for e in page_evals(data, app, page) if e["date"] < on]
    prev = {r: (prev_ev[-1]["scores"].get(app, {}).get(r, {}).get(axis) if prev_ev else None) for r in REGIONS}
    for region, value in (("world", world), ("japan", japan)):
        ev["scores"].setdefault(app, {}).setdefault(region, {})[axis] = value
    entry = {"app": app, "axis": axis, "world": world, "japan": japan, "note": note, "page": page}
    if pr:
        entry["pr"] = pr
    ev["rescored"] = [r for r in ev["rescored"] if r["axis"] != axis] + [entry]
    return {"date": on, "scope": page, "previous": prev, "entry": entry}


def pages_trend(data: dict, app: str | None = None) -> list[dict]:
    """ページ別の点（古い順）。アプリ全体の trend には混ぜない。"""
    out = []
    for e in page_evals(data, app):
        out.append({"date": e["date"], "app": e.get("app"), "page": e["scope"],
                    "scores": {r: e["scores"].get(e.get("app"), {}).get(r, {}) for r in REGIONS}})
    return out


def total(axis_scores: dict | None, axes: list[str]) -> int | None:
    """100点換算。ダッシュボードの lib/uiuxScorecard.ts の total と同じ計算。"""
    vals = [axis_scores[a] for a in axes if axis_scores and a in axis_scores]
    if not vals:
        return None
    return int(sum(vals) * 10 / len(vals) + 0.5)


def trend(data: dict, app: str | None = None) -> list[dict]:
    keys = [a["key"] for a in data["apps"]]
    if app and app not in keys:
        raise SystemExit(f"app が見つかりません: {app}")
    axes = [a["key"] for a in data["axes"]]
    out = []
    for e in sorted(app_evals(data), key=lambda e: e["date"]):
        apps = {}
        for k in ([app] if app else keys):
            s = e["scores"].get(k)
            if not s:
                continue
            apps[k] = {r: {"total": total(s.get(r), axes), "axes": s.get(r, {})} for r in REGIONS}
        average = {}
        for r in REGIONS:
            vals = [v[r]["total"] for v in apps.values() if v[r]["total"] is not None]
            average[r] = round(sum(vals) / len(vals), 1) if vals else None
        out.append({"date": e["date"], "apps": apps, "average": average,
                    "rescored": [r for r in e.get("rescored", []) if not app or r["app"] == app]})
    return out


def trend_table(rows: list[dict]) -> str:
    keys: list[str] = []
    for row in rows:
        keys += [k for k in row["apps"] if k not in keys]
    lines = ["点数は 日本/世界（100点換算）", "\t".join(["date", *keys, "平均"])]
    for row in rows:
        cells = [f"{row['apps'][k]['japan']['total']}/{row['apps'][k]['world']['total']}" if k in row["apps"] else "-"
                 for k in keys]
        lines.append("\t".join([row["date"], *cells, f"{row['average']['japan']}/{row['average']['world']}"]))
    return "\n".join(lines)


def pages_table(rows: list[dict]) -> str:
    lines = ["ページ別の点 日本/世界（軸ごと 0〜10）", "\t".join(["date", "app", "page", "点"])]
    for r in rows:
        axes = sorted(set(r["scores"]["japan"]) | set(r["scores"]["world"]))
        cells = " ".join(f"{a}={r['scores']['japan'].get(a, '-')}/{r['scores']['world'].get(a, '-')}" for a in axes)
        lines.append("\t".join([r["date"], r["app"] or "-", r["page"], cells]))
    return "\n".join(lines)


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
    t = sub.add_parser("today")
    t.add_argument("--date", default=None)
    t.add_argument("--scorecard", default=str(SCORECARD))
    s = sub.add_parser("score")
    s.add_argument("--app", required=True)
    s.add_argument("--axis", required=True)
    s.add_argument("--world", required=True, type=int)
    s.add_argument("--japan", required=True, type=int)
    s.add_argument("--note", required=True, help="その点にした理由（公開リポに残るので固有名詞・金額は書かない）")
    s.add_argument("--page", default=None)
    s.add_argument("--pr", default=None)
    s.add_argument("--date", default=None, help="採点した日（既定は今日 JST）")
    s.add_argument("--scorecard", default=str(SCORECARD))
    r = sub.add_parser("trend")
    r.add_argument("--app", default=None)
    r.add_argument("--table", action="store_true", help="JSON ではなく表で出す")
    r.add_argument("--pages", action="store_true", help="ページ別の点（scope=ページ）を出す。アプリ全体の推移には含めない")
    r.add_argument("--scorecard", default=str(SCORECARD))
    a = ap.parse_args(argv)
    path = Path(a.scorecard)
    data = load(path)
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    if a.cmd in ("pick", "today"):
        d = date.fromisoformat(a.date or today)
        res = pick(d, data) if a.cmd == "pick" else today_theme(d, data)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif a.cmd == "score":
        res = score(data, a.app, a.axis, a.world, a.japan, a.note, a.date or today, a.page, a.pr)
        save(data, path)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif a.cmd == "trend":
        if a.pages:
            prow = pages_trend(data, a.app)
            print(pages_table(prow) if a.table else json.dumps(prow, ensure_ascii=False, indent=2))
            return 0
        rows = trend(data, a.app)
        print(trend_table(rows) if a.table else json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        item = mark(data, a.app, a.axis, a.status, a.pr, a.date or today)
        save(data, path)
        print(json.dumps({"app": a.app, "updated": item}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
