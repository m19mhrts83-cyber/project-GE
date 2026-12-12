#!/usr/bin/env python3
"""AI エージェントチームの「今週の変化」を、registry の Git の履歴から数える（2026-12-06）。

ダッシュボード /agent-team の「今週の変化」（新しく作った・格上げ・止めた・工程が書けた）の元データ。
状態（status）は今の値しか持っていないので、agents_registry.yaml の週末ごとの版を Git から読み、
前の週との差を出す。AI は呼ばない。何度流しても同じ結果（同じなら書かない）。

  python scripts/agent_team_weekly_changes.py            # data/agentTeamChanges.json を書く
  python scripts/agent_team_weekly_changes.py --check    # 書かずに差があるかだけ（差があれば終了コード 1）
  python scripts/agent_team_weekly_changes.py --weeks 8  # さかのぼる週の数（既定 12）

週は月曜始まり・日曜終わり（日本時間）。ダッシュの「時間の使い方」と同じ区切り。
動かす所: GitHub Actions agent-team-sync の週次（土曜）と、手元。履歴が要るので checkout は fetch-depth: 0。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
HUB_REL = "docs/AIエージェントチーム"
REGISTRY_REL = f"{HUB_REL}/agents_registry.yaml"
BOTS_REL = "config/orca_bots.json"  # Orca のボット（大佐・隊長・スペシャリスト）。orca bot list の書き出し（2026-12-05〜 Git に履歴がある）
OUT = ROOT / "apps" / "jarvis-dashboard" / "data" / "agentTeamChanges.json"
JST = timezone(timedelta(hours=9))

# 状態の順（上がる＝格上げ）。停止は順の外。正の表 apps/jarvis-dashboard/config/agent_stages.json から（6段階・2026-12-06 製作中を新設）
sys.path.insert(0, str(ROOT / "scripts"))
from agent_stages import RANK  # noqa: E402
from agent_stages import base_status as _base_status  # noqa: E402
STOP = "停止"


def _git(*args: str, cwd: Path = ROOT) -> str:
    # core.quotepath=false: 日本語のパスを \\343… に変えずに返す
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} に失敗: {r.stderr.strip()[:300]}")
    return r.stdout


def week_start(d: date) -> date:
    """その日を含む週の月曜"""
    return d - timedelta(days=d.weekday())


def base_status(raw: Any) -> str:
    """registry の status を6段階へ寄せる（scripts/agent_stages.py の base_status。理由つきの停止・廃止も「停止」。空は「候補」）。"""
    return _base_status(raw)


def status_reason(raw: Any) -> str:
    """状態に添えた理由（括弧の中）。無ければ空"""
    m = re.search(r"[（(](.+)[）)]\s*$", str(raw or "").strip())
    return m.group(1).strip() if m else ""


def parse_registry(text: str) -> dict[str, dict[str, str]]:
    """registry の文字から {社員番号: {name, status}}。読めない版は空（その週は比べない）。"""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return {}
    agents = data.get("agents") if isinstance(data, dict) else None
    out: dict[str, dict[str, str]] = {}
    if isinstance(agents, dict):
        for aid, row in agents.items():
            if isinstance(row, dict):
                out[str(aid)] = {
                    "name": str(row.get("name") or ""),
                    "status": base_status(row.get("status")),
                    "reason": status_reason(row.get("status")),
                }
    return out


def parse_bots(text: str) -> dict[str, dict[str, str]]:
    """config/orca_bots.json から {"bot:番号": {name, status}}。読めない・空は空（その週は比べない）。
    ボットは段階を持たないので status は「運用」（止めているボットは「停止」）。新設は created に数える。"""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for b in (data.get("bots") if isinstance(data, dict) else None) or []:
        if isinstance(b, dict) and b.get("code"):
            out[f"bot:{b['code']}"] = {
                "name": str(b.get("nickname") or b.get("name") or ""),
                "status": "停止" if b.get("paused") else "運用",
                "reason": "",
            }
    return out


def bots_at(moment: datetime, cwd: Path = ROOT) -> dict[str, dict[str, str]]:
    sha = _git("rev-list", "-1", f"--before={moment.isoformat()}", "HEAD", "--", BOTS_REL, cwd=cwd).strip()
    if not sha:
        return {}
    return parse_bots(_git("show", f"{sha}:{BOTS_REL}", cwd=cwd))


def classify(before: str, after: str) -> str | None:
    """状態の変わり方: up（格上げ）／down（格下げ）／stopped（止めた）／resumed（再開）。同じなら None。"""
    if before == after or not after:
        return None
    if after == STOP:
        return "stopped"
    if before == STOP:
        return "resumed"
    if before in RANK and after in RANK:
        return "up" if RANK[after] > RANK[before] else "down"
    return None


def diff_week(prev: dict[str, dict[str, str]], cur: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """前の週末 → この週末 の差。prev が空（読めない・まだ無い）の時は比べない。"""
    if not prev or not cur:
        return []
    rows: list[dict[str, str]] = []
    for aid in sorted(cur):
        a = cur[aid]
        if aid not in prev:
            rows.append({"kind": "created", "id": aid, "name": a["name"], "from": "", "to": a["status"]})
            continue
        kind = classify(prev[aid]["status"], a["status"])
        if kind:
            row = {"kind": kind, "id": aid, "name": a["name"], "from": prev[aid]["status"], "to": a["status"]}
            if a.get("reason"):
                row["reason"] = a["reason"]
            rows.append(row)
    for aid in sorted(set(prev) - set(cur)):
        rows.append({"kind": "removed", "id": aid, "name": prev[aid]["name"], "from": prev[aid]["status"], "to": ""})
    return rows


def registry_at(moment: datetime, cwd: Path = ROOT) -> dict[str, dict[str, str]]:
    """その時刻までの最後の版の registry"""
    sha = _git("rev-list", "-1", f"--before={moment.isoformat()}", "HEAD", "--", REGISTRY_REL, cwd=cwd).strip()
    if not sha:
        return {}
    return parse_registry(_git("show", f"{sha}:{REGISTRY_REL}", cwd=cwd))


def flow_added(cwd: Path = ROOT) -> dict[str, str]:
    """社員フォルダに flow.json が入った日（日本時間）。{社員番号: 日付}。入れ直しは最初の日。"""
    log = _git("log", "--diff-filter=A", "--format=@%cI", "--name-only", "--", f"{HUB_REL}/*/flow.json", f"{HUB_REL}/*/*/flow.json", cwd=cwd)
    out: dict[str, str] = {}
    day = ""
    for line in log.splitlines():
        line = line.strip()
        if line.startswith("@"):
            day = datetime.fromisoformat(line[1:]).astimezone(JST).date().isoformat()
            continue
        m = re.search(r"/(\d{3})_[^/]+/flow\.json$", line)
        if m and day:
            # git log は新しい順。古い日で上書きして「最初に入った日」にする
            out[m.group(1)] = day
    return out


def build(today: date, weeks: int = 12, cwd: Path = ROOT) -> dict[str, Any]:
    if _git("rev-parse", "--is-shallow-repository", cwd=cwd).strip() == "true":
        raise RuntimeError("履歴が浅い checkout です（fetch-depth: 0 で取り直してください）。前の写しを残します。")
    this_monday = week_start(today)
    current = parse_registry((cwd / REGISTRY_REL).read_text(encoding="utf-8"))
    flows = flow_added(cwd)
    names = {aid: row["name"] for aid, row in current.items()}
    out_weeks: list[dict[str, Any]] = []
    for k in range(weeks):
        start = this_monday - timedelta(days=7 * k)
        end = start + timedelta(days=6)
        # 週の終わり＝次の月曜 0:00（日本時間）の直前。今の週は今の registry
        boundary = datetime.combine(start + timedelta(days=7), datetime.min.time(), tzinfo=JST)
        prev_boundary = datetime.combine(start, datetime.min.time(), tzinfo=JST)
        cur = current if k == 0 else registry_at(boundary, cwd)
        prev = registry_at(prev_boundary, cwd)
        changes = diff_week(prev, cur)
        # Orca のボット・スペシャリストの新設も「新しく作った」に数える（前の版が無い週は比べない）
        cur_bots = parse_bots((cwd / BOTS_REL).read_text(encoding="utf-8")) if k == 0 and (cwd / BOTS_REL).exists() else bots_at(boundary, cwd)
        for row in diff_week(bots_at(prev_boundary, cwd), cur_bots):
            row["group"] = "orca_bot"
            changes.append(row)
        flow_ids = sorted(aid for aid, d in flows.items() if start.isoformat() <= d <= end.isoformat())
        counts = {key: sum(1 for c in changes if c["kind"] == key) for key in ("created", "up", "down", "stopped", "resumed", "removed")}
        out_weeks.append(
            {
                "week_start": start.isoformat(),
                "week_end": end.isoformat(),
                "counts": {**counts, "flow_added": len(flow_ids)},
                "changes": changes,
                "flow_added": [{"id": aid, "name": names.get(aid, "")} for aid in flow_ids],
                "total": len(cur),  # 社員の数（ボットは含めない）
            }
        )
    return {
        "source": f"{REGISTRY_REL} の Git の履歴（週末ごとの版の差）と、社員フォルダの flow.json が入った日。scripts/agent_team_weekly_changes.py",
        "week_rule": "月曜始まり・日曜終わり（日本時間）",
        "weeks": out_weeks,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--weeks", type=int, default=12)
    ap.add_argument("--check", action="store_true", help="書かずに差があるかだけ見る")
    ap.add_argument("--today", help="基準日（YYYY-MM-DD。試し用。既定は今日の日本時間）")
    args = ap.parse_args()
    today = date.fromisoformat(args.today) if args.today else datetime.now(JST).date()
    try:
        data = build(today, args.weeks)
    except RuntimeError as e:
        # 読めない時は前の写しを残す（空で上書きしない）
        print(f"::warning::今週の変化を作れませんでした: {e}")
        return 0 if not args.check else 1
    body = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    if body == old:
        print("  agentTeamChanges.json: 変化なし")
        return 0
    if args.check:
        print("  ✗ agentTeamChanges.json が履歴とずれています（python scripts/agent_team_weekly_changes.py）")
        return 1
    OUT.write_text(body, encoding="utf-8")
    w = data["weeks"][0]
    print(f"  agentTeamChanges.json を書きました（今週 {w['week_start']}〜: {w['counts']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
