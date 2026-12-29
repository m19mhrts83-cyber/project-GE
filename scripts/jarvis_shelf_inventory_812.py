#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""812 残り棚棚卸し係。Todoist は GET のみ、AI は呼ばない。

run は .env.jarvis_private を読み、週1通 #ops に報告する運用口。
run --dry-run / trial は送信なし。--sample は架空の値、--no-remote は問い合わせなし。
題名入りの棚卸しと Slack 本文は ~/.jarvis_state/812/reports/ のみ（権限600）。
ログ・JSON・端末は件数と id のみ。停止: JARVIS_SHELF_TRIAL_812_DISABLE=1。
2026-12-29 松野さん確定: 停滞30日・閉じ確認90日・報告のみ・土曜朝・対象はTodoistとmd。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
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

# 確定（2026-12-29・Q3=B）
STALE_DAYS = 30        # この日数動きが無ければ「停滞」（HOLD の見直し 30 日と同じ）
CLOSE_CHECK_DAYS = 90  # 期限なしでこの日数動きが無ければ「閉じてよいか確認」の候補
DUE_SOON_DAYS = 7      # 期限がこの日数以内なら優先度 高
SLACK_TOP_N = 10
SLACK_SEPARATOR = "\n## #ops 投稿予定本文\n"
TOP_N = 20             # 下書きに載せる上限（件数は全件を数える）

# 状態（section）→ 止まっている理由。書類不備はコメントを読まないと分からないので分けない
REASONS = {"オーナー確認": "確認待ち", "相手待ち": "外部要因", "HOLD": "保留"}


class MissingToken(RuntimeError):
    """秘密値を含めず、キー名だけを保持する。"""


def token_key(owner: bool) -> str:
    return "TODOIST_API_TOKEN_OWNER" if owner else "TODOIST_API_TOKEN"


class Todoist:
    """GET だけの窓口（テストでは差し替える）。"""

    def __init__(self, env: Mapping[str, str], api_base: str):
        self.env = env
        self.api_base = api_base.rstrip("/")

    def tasks(self, project_id: str, owner: bool) -> Optional[list[dict[str, Any]]]:
        key = token_key(owner)
        token = (self.env.get(key) or "").strip()
        if not token:
            raise MissingToken(key)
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
        # 必要なトークンを全て確認してから通信。部分取得で続けない。
        if isinstance(todoist, Todoist):
            missing = sorted({token_key(p["owner"]) for p in projects
                              if not (todoist.env.get(token_key(p["owner"])) or "").strip()})
            if missing:
                return {"step": "n02", "state": "failed", "tasks": [], "shelf": [],
                        "projects_read": 0, "projects_total": len(projects),
                        "problems": ["トークンなし: " + ", ".join(missing)]}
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

    lines = [f"# 812 残り棚の棚卸し（ローカル保存） run {run_id}",
             "停滞30日・閉じ確認90日。閉じる・更新は寿限無・318が本人確認の手順で行う。"]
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
        {"step": "n03", "state": "executed", "note": "規則だけで分けた（AI なし・停滞30日・閉じ確認90日）"},
        {"step": "n04", "state": "executed", "note": "下書きを reports/ に保存"},
        {"step": "n05", "state": "not_run", "reason": "閉じる・保留・優先度は人が決める"},
        {"step": "n06", "state": "not_run", "reason": "Todoist は更新しない（Q1=A・318担当）", "would_update": 0},
        {"step": "n07", "state": "executed", "note": "件数と前回との差"},
        {"step": "n08", "state": "not_run", "reason": "Slack #ops は送らない（試運転）", "would_post": True},
    ]
    result = {**base, "status": status, "problems": problems, "steps": steps, "summary": summary,
              "open_ids": sorted(r["id"] for r in rows),
              "stale_ids": sorted(r["id"] for r in rows if r["stale"])}
    return result, report + SLACK_SEPARATOR + format_ops(result, rows) + "\n"


def format_ops(result: dict, rows: list[dict]) -> str:
    """Q4=B。題名は改行・Slackメンションを無効にし、最大10件。"""
    import html

    s = result["summary"]
    candidates = sorted((r for r in rows if r["close_check"]),
                        key=lambda r: (-(r["idle_days"] or 0), r["id"]))
    lines = ["【812 残り棚棚卸し・週次】",
             "判定: " + ("🟢 読取完了" if result["status"] == "ok" else "🟡 読取不全（取得分のみ）"),
             "", f"未完了 {s['open']}件／残り棚md {s['shelf']}件",
             f"停滞 {s['stale']}件／期限超過 {s['overdue']}件",
             f"閉じ確認 {s['close_check']}件／督促候補 {s['follow_up']}件",
             "", "閉じ確認の候補（最大10件）"]
    for r in candidates[:SLACK_TOP_N]:
        title = html.escape(" ".join(r["title"].split())[:160], quote=False)
        lines.append(f"・{title}（{r['idle_days']}日）")
    if not candidates:
        lines.append("・なし")
    if len(candidates) > SLACK_TOP_N:
        lines.append(f"ほか {len(candidates) - SLACK_TOP_N}件（ローカルの棚卸しを参照）")
    if result["problems"]:
        lines += ["", "読取の問題: " + "／".join(result["problems"])]
    lines += ["", "報告のみ。閉じる・更新は寿限無・318が担当。"]
    return "\n".join(lines)


def load_runtime_env(path: Path, env=None) -> dict[str, str]:
    """正本を読む。シェル実行・展開はしない。既存環境変数を優先する。"""
    from dotenv import dotenv_values

    values = dotenv_values(path, interpolate=False) if path.is_file() else {}
    return {**{k: v for k, v in values.items() if v is not None},
            **dict(os.environ if env is None else env)}


def post_ops(body: str, env: Mapping[str, str]) -> bool:
    # #report へのフォールバックを許さず、共通投稿口を使う。
    if not (env.get("SLACK_WEBHOOK_AI_TEAM_OPS") or "").strip():
        return False
    try:
        p = subprocess.run([sys.executable, str(REPO / "scripts/jarvis_slack_webhook_post.py"),
                            "--channel", "ops", "--agent", "812", "--no-fb-footer", "--text", body],
                           env=dict(env), capture_output=True, timeout=90, check=False)
        return p.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def publish_weekly(result: dict, body: str, state_dir: Path, now: datetime,
                   env: Mapping[str, str], *, dry_run: bool, post=post_ops) -> dict:
    """同じ週は再送しない。dry-run は投稿印に触れない。呼出側でロックする。"""
    if result["status"] not in ("ok", "partial"):
        return {"state": "not_run", "sent": 0}
    if dry_run:
        return {"state": "dry_run", "sent": 0}
    mark = state_dir / "posted.json"
    week = now.strftime("%G-W%V")
    try:
        posted = json.loads(mark.read_text(encoding="utf-8")) if mark.exists() else {}
        if not isinstance(posted, dict):
            raise ValueError
    except (OSError, ValueError):
        return {"state": "failed", "sent": 0, "reason": "投稿済み記録が読めない"}
    if week in posted:
        return {"state": "already_posted", "sent": 0}
    if not post(body, env):
        return {"state": "failed", "sent": 0, "reason": "#ops 投稿失敗（Webhook設定と通信を確認）"}
    _write_private(mark, json.dumps({**posted, week: result["run_id"]}))
    return {"state": "posted", "sent": 1}


def format_summary(r: dict[str, Any]) -> str:
    head = f"【812 残り棚棚卸し係（{r.get('mode', 'dry-run')}）】{r['status']}｜run {r['run_id']}"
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
    if "posting" in r:
        lines[-1] = f"・送信 {r['posting']['sent']}・更新0（{r['posting']['state']}）"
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
        if SLACK_SEPARATOR in report:
            _write_private(state_dir / "reports" / f"{result['run_id']}.slack.txt",
                           report.split(SLACK_SEPARATOR, 1)[1])
    with (state_dir / "trial.log").open("a", encoding="utf-8") as f:
        f.write(format_summary(result) + "\n")
    return path


def _main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="812 残り棚棚卸し係（Todoistは読むだけ・週次#ops報告）")
    ap.add_argument("command", choices=["trial", "run", "status"])
    ap.add_argument("--dry-run", action="store_true", help="Slackに投稿せず本文をローカルへ保存")
    ap.add_argument("--env-file", type=Path, default=Path.home() / "git-repos" / ".env.jarvis_private")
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
    env = load_runtime_env(args.env_file) if not args.sample else dict(os.environ)
    if args.sample:
        todoist, cfg, shelf = SampleTodoist(now), SAMPLE_CFG, SAMPLE_SHELF
    else:
        import yaml

        cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
        todoist = Todoist(env, cfg.get("api_base") or "https://api.todoist.com/api/v1")
        shelf = SHELF_MD.read_text(encoding="utf-8") if SHELF_MD.is_file() else None
    result, report = run_trial(todoist, cfg, shelf, now, env, sample=args.sample,
                               remote=not args.no_remote,
                               previous=None if args.sample else read_previous(args.state_dir))
    dry_run = args.command != "run" or args.dry_run or args.sample or args.no_remote
    result["mode"] = "dry-run" if dry_run else "production"
    if not dry_run:
        result["writes"] = "ローカル記録とSlack #ops週1通のみ。Todoist更新0"
    body = report.split(SLACK_SEPARATOR, 1)[1] if SLACK_SEPARATOR in report else ""
    result["posting"] = publish_weekly(result, body, args.state_dir, now, env, dry_run=dry_run)
    for step in result["steps"]:
        if step["step"] == "n08":
            step.update(result["posting"])
            step["reason"] = "週1通 #ops。dry-runは送らない"
    if result["posting"]["state"] == "failed":
        result["status"] = "failed"
        result["problems"].append(result["posting"]["reason"])
    save_run(result, report, args.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_summary(result))
    return 1 if result["status"] in ("failed", "partial") else 0


def main(argv: Optional[list[str]] = None) -> int:
    # 同時起動を避ける（状態フォルダと独立した共通ロック）。
    lock = DEFAULT_STATE / "execution.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("812 は実行中（重ねて動かさない）")
            return 1
        try:
            return _main(argv)
        except (OSError, ValueError, ImportError):
            print("812 実行失敗（設定・依存・保存先を確認。秘密値は出力しない）", file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
