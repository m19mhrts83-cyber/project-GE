#!/usr/bin/env python3
"""GHA 定刻キック — 時刻が要る workflow を Mac から workflow_dispatch で起動する（AI なし）。

GHA の schedule は混雑で 2〜6 時間遅れる（46_週次レビュー）。config/gha_precise_kick.yaml の
ジョブを定刻〜grace_min の間に 1 日 1 回だけ起動する。遅れて来た schedule 実行は
.github/workflows/_kick-guard.yml が skip するので二重にはならない。
「今日の枠はもう実行済みか」は今日の定刻以降に作られた実行だけで数える（scripts/gha_kick_slot.py・
2026-12-08 の直し。前日枠の遅延便を当日分と数えて起こし損ねていた）。
Mac が寝ていて定刻を逃した日は grace を過ぎたら何もしない（schedule がそのまま保険になる）。

    ~/selenium_env/venv/bin/python scripts/jarvis_gha_precise_kick.py --dry-run
    ~/selenium_env/venv/bin/python scripts/jarvis_gha_precise_kick.py

入口: launchd 10 分おき（install_gha_precise_kick_launchd.sh）
状態: .jarvis_state/gha_precise_kick.json（その日にキックした workflow）
停止: JARVIS_GHA_PRECISE_KICK_DISABLE=1
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gha_kick_slot as slot  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "gha_precise_kick.yaml"
STATE = REPO / ".jarvis_state" / "gha_precise_kick.json"
JST = ZoneInfo("Asia/Tokyo")
LOG = "📎 GHA 定刻キック"


def marker_steps(cfg: dict[str, Any]) -> dict[str, str]:
    """ジョブごとの main_marker_step（任意）。指定したジョブだけ本便だけを「実行済み」と数える。"""
    return {str(j["workflow"]): str(j["main_marker_step"]) for j in cfg.get("jobs") or [] if j.get("main_marker_step")}


def slot_time(cfg: dict[str, Any], wf: str, now: datetime) -> datetime:
    """今日（JST）のその workflow の定刻。"""
    for j in cfg.get("jobs") or []:
        if str(j["workflow"]) == wf:
            hh, mm = (int(x) for x in str(j["time"]).split(":"))
            return now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    raise KeyError(wf)


def due_jobs(cfg: dict[str, Any], now: datetime, kicked: dict[str, str]) -> list[str]:
    """now（JST）時点で起動すべき workflow ファイル名。"""
    grace = timedelta(minutes=int(cfg.get("grace_min") or 90))
    today = now.strftime("%Y-%m-%d")
    out: list[str] = []
    for j in cfg.get("jobs") or []:
        wf = str(j["workflow"])
        days = j.get("weekdays")
        if days and now.isoweekday() not in days:
            continue
        hh, mm = (int(x) for x in str(j["time"]).split(":"))
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if not (target <= now <= target + grace):
            continue
        if kicked.get(wf) == today:
            continue
        out.append(wf)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if os.environ.get("JARVIS_GHA_PRECISE_KICK_DISABLE") == "1":
        print(f"{LOG}: disabled")
        return 0

    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    repo = str(cfg.get("repo") or "")
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    state: dict[str, Any] = {}
    if STATE.is_file():
        try:
            state = json.loads(STATE.read_text(encoding="utf-8"))
        except ValueError:
            state = {}
    kicked: dict[str, str] = {k: v for k, v in (state.get("kicked") or {}).items() if v == today}

    markers = marker_steps(cfg)
    limit = slot.guard_settings(cfg)["list_limit"]
    worst = 0
    for wf in due_jobs(cfg, now, kicked):
        target = slot_time(cfg, wf, now)
        st = slot.check_slot(repo, wf, target, markers.get(wf), limit=limit)
        if st == slot.SERVED:
            print(f"{LOG}: {wf} 今日の {target:%H:%M} 枠は実行済み → キック不要")
            kicked[wf] = today
            continue
        if st == slot.PENDING:
            print(f"{LOG}: {wf} {target:%H:%M} 枠の schedule が判定中 → 次の回に見直す")
            continue
        if st == slot.ERROR:
            print(f"{LOG}: {wf} 実行一覧を読めない → 二重を避けて今回は起こさない（次の回に再試行）", file=sys.stderr)
            worst = 1
            continue
        if args.dry_run:
            print(f"{LOG}: dry-run {wf} を起動する予定")
            continue
        r = slot._gh(["workflow", "run", wf, "-R", repo, "--ref", "main"])
        if r.returncode == 0:
            print(f"{LOG}: kicked {wf}")
            kicked[wf] = today
        else:
            print(f"{LOG}: {wf} FAIL: {r.stderr.strip()[:300]}", file=sys.stderr)
            worst = 1

    if not args.dry_run:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(
            json.dumps({"kicked": kicked, "at": now.isoformat()}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
