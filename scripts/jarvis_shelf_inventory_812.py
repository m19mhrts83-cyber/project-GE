#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""812 残り棚棚卸し係 — 試運転（dry-run 専用・読むだけ・AI を呼ばない）。

  python3 scripts/jarvis_shelf_inventory_812.py trial              # Todoist と残り棚の md を読む
  python3 scripts/jarvis_shelf_inventory_812.py trial --no-remote  # Todoist に問い合わせない（partial）
  python3 scripts/jarvis_shelf_inventory_812.py trial --sample     # 架空の値で動かす（ネットに出ない）
  python3 scripts/jarvis_shelf_inventory_812.py status             # 直近の試運転の要約

読むもの: config/todoist_projects.yaml に書いたプロジェクトの未完了タスク（GET だけ）と、
  docs/残り棚_アプリ受け入れ_20260830.md の L-xx のうち done・drop 以外。
守ること: 送らない・消さない・閉じない・更新しない。--apply / --post は無い。
  読めない所は OK にせず problems に出して partial にする。
記録: ~/.jarvis_state/812/（trial.log・runs/<run_id>.json・latest.json は件数と id だけ）。
  タスクの題名が入る下書きは reports/<run_id>.md（自分だけ読める権限）。画面とログには題名を出さない。
停止: JARVIS_SHELF_TRIAL_812_DISABLE=1
トークン: TODOIST_API_TOKEN と TODOIST_API_TOKEN_OWNER（環境変数。値は出さない）。
工程番号は 812 の flow.json の n01〜n08 に合わせる。
停滞・候補の線（flow.json の Q3）と優先度の決め方は仮置き。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / ".jarvis_state" / "812"
CONFIG = REPO / "config" / "todoist_projects.yaml"
SHELF_MD = REPO / "docs" / "残り棚_アプリ受け入れ_20260830.md"

# 仮置き（線は flow.json の Q3）
STALE_DAYS = 30        # この日数動きが無ければ「停滞」（HOLD の見直し 30 日と同じ）
CLOSE_CHECK_DAYS = 90  # 期限なしでこの日数動きが無ければ「閉じてよいか確認」の候補
DUE_SOON_DAYS = 7      # 期限がこの日数以内なら優先度 高
TOP_N = 20             # 下書きに載せる上限（件数は全件を数える）

# 状態（section）→ 止まっている理由。書類不備はコメントを読まないと分からないので分けない
REASONS = {"オーナー確認": "確認待ち", "相手待ち": "外部要因", "HOLD": "保留"}


class Todoist:
    """GET だけの窓口（テストでは差し替える）。"""

    def __init__(self, env: Mapping[str, str], api_base: str):
        self.env = env
        self.api_base = api_base.rstrip("/")

    def tasks(self, project_id: str, owner: bool) -> Optional[list[dict[str, Any]]]:
        key = "TODOIST_API_TOKEN_OWNER" if owner else "TODOIST_API_TOKEN"
        token = (self.env.get(key) or "").strip()
        if not token:
            return None
        out: list[dict[str, Any]] = []
        cursor = ""
        try:
            while True:
                q = {"project_id": project_id, "limit": 200, **({"cursor": cursor} if cursor else {})}
                req = urllib.request.Request(
                    f"{self.api_base}/tasks?{urllib.parse.urlencode(q)}",
                    headers={"Authorization": f"Bearer {token}"}, method="GET")
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                out += data["results"]
                cursor = data.get("next_cursor") or ""
                if not cursor:
                    return out
        except (OSError, ValueError, KeyError, TypeError):
            return None


def project_list(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """読む対象。共有の受信箱＋ projects。OWNER のトークンが要るかはレーンの指定に合わせる。"""
    owner_ids = {str(v.get("project_id")) for v in (cfg.get("lanes") or {}).values()
                 if isinstance(v, dict) and v.get("use_owner_token")}
    rows = [("inbox", cfg.get("inbox") or {})] + list((cfg.get("projects") or {}).items())
    out, seen = [], set()
    for key, p in rows:
        pid = str((p or {}).get("project_id") or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        out.append({"key": key, "id": pid, "owner": pid in owner_ids,
                    "sections": {str(v): k for k, v in (p.get("section_ids") or {}).items()}})
    return out


def _day(value: Any) -> Optional[date]:
    text = str(value or "")
    if not text:
        return None
    try:
        if "T" not in text:
            return date.fromisoformat(text[:10])
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t.astimezone(JST) if t.tzinfo else t).date()


# ---------- n02 集める ----------
def step_collect(todoist: Any, cfg: dict[str, Any], shelf_text: Optional[str], remote: bool) -> dict[str, Any]:
    problems: list[str] = []
    tasks: list[dict[str, Any]] = []
    read = 0
    projects = project_list(cfg)
    if not remote:
        problems.append("Todoist に問い合わせない指定（--no-remote）")
    elif not projects:
        problems.append("読むプロジェクトが設定に無い")
    else:
        for p in projects:
            rows = todoist.tasks(p["id"], p["owner"])
            if rows is None:
                problems.append(f"Todoist の {p['key']} が読めない")
                continue
            read += 1
            tasks += [{**r, "_project": p["key"], "_section": p["sections"].get(str(r.get("section_id")), "")}
                      for r in rows]
    shelf = parse_shelf(shelf_text)
    if shelf is None:
        problems.append("残り棚の md が読めないか、L-xx が1件も取れない")
    return {"step": "n02", "state": "executed", "tasks": tasks, "shelf": shelf or [],
            "projects_read": read, "projects_total": len(projects), "problems": problems}


def parse_shelf(text: Optional[str]) -> Optional[list[dict[str, str]]]:
    items, total = [], 0
    for block in re.split(r"\n###\s+", text or "")[1:]:
        lines = block.split("\n## ")[0].strip().splitlines()
        m = re.match(r"(L-\d+)\s+(.+)", lines[0].strip()) if lines else None
        if not m:
            continue
        total += 1
        status = next((x.split(":", 1)[1].strip() for x in lines if x.startswith("- 状態:")), "")
        word = re.match(r"[A-Za-z-]*", status).group(0)
        if word in ("done", "drop"):
            continue
        items.append({"id": m.group(1), "title": m.group(2), "status": word or "不明"})
    return items if total else None


# ---------- n03 理由と優先度 ----------
def classify(task: dict[str, Any], today: date) -> dict[str, Any]:
    updated = _day(task.get("updated_at") or task.get("added_at"))
    due = _day((task.get("due") or {}).get("date"))
    idle = (today - updated).days if updated else None
    section = task.get("_section") or ""
    reason = REASONS.get(section) or ("外部要因" if "waiting" in (task.get("labels") or []) else "")
    stale = idle is not None and idle >= STALE_DAYS
    if not reason and stale:
        reason = "忘れ"
    # Todoist の priority は 4 が画面の P1
    if (due and (due - today).days <= DUE_SOON_DAYS) or task.get("priority") == 4:
        priority = "高"
    else:
        priority = "中" if stale else "低"
    return {"id": str(task.get("id")), "title": str(task.get("content") or ""), "project": task.get("_project"),
            "section": section, "reason": reason, "priority": priority, "idle_days": idle,
            "stale": stale, "overdue": bool(due and due < today),
            "close_check": bool(not due and idle is not None and idle >= CLOSE_CHECK_DAYS),
            "follow_up": bool(reason == "外部要因" and stale)}


# ---------- n04 下書き ----------
def draft_report(run_id: str, rows: list[dict], shelf: list[dict], problems: list[str]) -> str:
    def listing(title: str, items: list[dict]) -> list[str]:
        items = sorted(items, key=lambda r: -(r["idle_days"] or 0))
        out = ["", f"## {title}（{len(items)}件）"]
        out += [f"- [{r['project']}] {r['title']}（{r['idle_days']}日・{r['reason'] or '理由なし'}・id {r['id']}）"
                for r in items[:TOP_N]]
        if len(items) > TOP_N:
            out.append(f"- ほか {len(items) - TOP_N} 件")
        return out

    lines = [f"# 812 残り棚の棚卸し（下書き・送っていない） run {run_id}",
             "停滞・候補・優先度の線はすべて仮置き。閉じる・更新は人が決める。"]
    lines += listing("閉じてよいか確認する候補", [r for r in rows if r["close_check"]])
    lines += listing("督促の候補（相手待ちで停滞）", [r for r in rows if r["follow_up"]])
    lines += listing("優先度 高", [r for r in rows if r["priority"] == "高"])
    lines += ["", f"## 残り棚の md（{len(shelf)}件）"]
    lines += [f"- {i['id']} {i['title']}（{i['status']}）" for i in shelf]
    if problems:
        lines += ["", "## 読めなかった物"] + [f"- {p}" for p in problems]
    return "\n".join(lines) + "\n"


# ---------- n07 まとめ ----------
def summarize(rows: list[dict], shelf: list[dict], previous: Optional[dict], complete: bool) -> dict[str, Any]:
    s: dict[str, Any] = {
        "open": len(rows),
        "stale": sum(r["stale"] for r in rows),
        "overdue": sum(r["overdue"] for r in rows),
        "close_check": sum(r["close_check"] for r in rows),
        "follow_up": sum(r["follow_up"] for r in rows),
        "priority": dict(Counter(r["priority"] for r in rows)),
        "reasons": dict(Counter(r["reason"] or "理由なし" for r in rows)),
        "shelf": len(shelf),
        "shelf_status": dict(Counter(i["status"] for i in shelf)),
        "diff": None,
    }
    # 前回も今回も全部読めた時だけ比べる（読み漏れを「消えた」と数えない）
    if complete and previous:
        before, now = set(previous.get("open_ids") or []), {r["id"] for r in rows}
        old_stale = set(previous.get("stale_ids") or [])
        s["diff"] = {"since": previous.get("run_id"), "gone": len(before - now), "added": len(now - before),
                     "new_stale": len({r["id"] for r in rows if r["stale"]} - old_stale)}
    return s


def read_previous(state_dir: Path) -> Optional[dict]:
    """直近の「全部読めた本物の試運転」。"""
    for p in sorted((state_dir / "runs").glob("812-*.json"), reverse=True):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if r.get("status") == "ok" and not r.get("sample"):
            return r
    return None


SAMPLE_CFG = {"inbox": {"project_id": "p0", "section_ids": {"相手待ち": "s1"}}}


class SampleTodoist:
    """--sample 用の架空のタスク。ネットに出ない。"""

    def __init__(self, now: datetime):
        self.now = now

    def tasks(self, project_id: str, owner: bool):
        def t(i, days, **kw):
            return {"id": f"x{i}", "content": f"見本のタスク{i}",
                    "updated_at": (self.now - timedelta(days=days)).isoformat(), **kw}

        return [t(1, 1, due={"date": self.now.date().isoformat()}), t(2, 45, section_id="s1"), t(3, 120)]


SAMPLE_SHELF = "# 見本\n\n### L-99 見本の項目\n\n- 状態: parked\n"


def run_trial(todoist: Any, cfg: dict[str, Any], shelf_text: Optional[str], now: datetime,
              env: Mapping[str, str], *, sample: bool = False, remote: bool = True,
              previous: Optional[dict] = None,
              trigger: str = "手動（試運転・dry-run）") -> tuple[dict[str, Any], str]:
    """(記録, 下書き)。記録には題名を入れない。"""
    run_id = "812-" + now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    base = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
            "writes": "記録フォルダ以外は何も書かない／送らない"}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger}]
    if env.get("JARVIS_SHELF_TRIAL_812_DISABLE", "").strip() in ("1", "true", "yes"):
        return {**base, "status": "skipped_disabled", "problems": [], "steps": steps}, ""
    got = step_collect(todoist, cfg, shelf_text, remote)
    problems = got["problems"]
    rows = [classify(t, now.date()) for t in got["tasks"]]
    report = draft_report(run_id, rows, got["shelf"], problems)
    summary = summarize(rows, got["shelf"], previous, complete=not problems)
    summary["projects"] = f"{got['projects_read']}/{got['projects_total']}"
    if not got["projects_read"] and not got["shelf"]:
        status = "failed"
    else:
        status = "partial" if problems else "ok"
    steps += [
        {"step": "n02", "state": "executed", "projects_read": got["projects_read"],
         "tasks": len(rows), "shelf": len(got["shelf"])},
        {"step": "n03", "state": "executed", "note": "規則だけで分けた（AI なし・線は仮置き）"},
        {"step": "n04", "state": "executed", "note": "下書きを reports/ に保存"},
        {"step": "n05", "state": "not_run", "reason": "閉じる・保留・優先度は人が決める"},
        {"step": "n06", "state": "not_run", "reason": "Todoist は更新しない（試運転）", "would_update": 0},
        {"step": "n07", "state": "executed", "note": "件数と前回との差"},
        {"step": "n08", "state": "not_run", "reason": "Slack #ops は送らない（試運転）", "would_post": True},
    ]
    return {**base, "status": status, "problems": problems, "steps": steps, "summary": summary,
            "open_ids": sorted(r["id"] for r in rows),
            "stale_ids": sorted(r["id"] for r in rows if r["stale"])}, report


def format_summary(r: dict[str, Any]) -> str:
    head = f"【812 残り棚棚卸し係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    s = r["summary"]
    d = s["diff"]
    lines = [head,
             f"・未完了 {s['open']} 件（プロジェクト {s['projects']}）｜残り棚の md {s['shelf']} 件",
             f"・停滞 {s['stale']}・期限超過 {s['overdue']}・閉じ確認の候補 {s['close_check']}・督促の候補 {s['follow_up']}",
             "・優先度 " + "／".join(f"{k} {s['priority'].get(k, 0)}" for k in ("高", "中", "低")),
             "・理由 " + "／".join(f"{k} {v}" for k, v in s["reasons"].items()),
             (f"・前回 {d['since']} から 無くなった {d['gone']}・増えた {d['added']}・新しく停滞 {d['new_stale']}"
              if d else "・前回との差は出せない（全部読めた前回が無いか、今回読み漏れあり）"),
             "・送信0・更新0"]
    lines += [f"  - {p}" for p in r["problems"][:20]]
    return "\n".join(lines)


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def save_run(result: dict[str, Any], report: str, state_dir: Path) -> Path:
    body = json.dumps(result, ensure_ascii=False, indent=2)
    path = state_dir / "runs" / f"{result['run_id']}.json"
    _write_private(path, body)
    _write_private(state_dir / "latest.json", body)
    if report:
        _write_private(state_dir / "reports" / f"{result['run_id']}.md", report)
    with (state_dir / "trial.log").open("a", encoding="utf-8") as f:
        f.write(format_summary(result) + "\n")
    return path


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="812 残り棚棚卸し係の試運転（読むだけ）")
    ap.add_argument("command", choices=["trial", "status"])
    ap.add_argument("--no-remote", action="store_true", help="Todoist に問い合わせない")
    ap.add_argument("--sample", action="store_true", help="架空の値で動かす")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    args = ap.parse_args(argv)

    if args.command == "status":
        latest = args.state_dir / "latest.json"
        if not latest.is_file():
            print("まだ試運転していない")
            return 1
        print(format_summary(json.loads(latest.read_text(encoding="utf-8"))))
        return 0

    now = datetime.now(JST)
    if args.sample:
        todoist, cfg, shelf = SampleTodoist(now), SAMPLE_CFG, SAMPLE_SHELF
    else:
        import yaml

        cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
        todoist = Todoist(os.environ, cfg.get("api_base") or "https://api.todoist.com/api/v1")
        shelf = SHELF_MD.read_text(encoding="utf-8") if SHELF_MD.is_file() else None
    result, report = run_trial(todoist, cfg, shelf, now, os.environ, sample=args.sample,
                               remote=not args.no_remote,
                               previous=None if args.sample else read_previous(args.state_dir))
    save_run(result, report, args.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_summary(result))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
