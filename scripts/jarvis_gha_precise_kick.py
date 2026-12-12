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


def expand_jobs(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """config の jobs と day_jobs（時刻のリスト）を、1 枠 1 件の job に並べる。

    id は jobs なら workflow 名のまま、day_jobs なら「workflow@HH:MM」（枠ごとに今日 1 回だけ起動するため）。
    """
    out: list[dict[str, Any]] = []
    for j in cfg.get("jobs") or []:
        out.append({**j, "id": str(j["workflow"])})
    for j in cfg.get("day_jobs") or []:
        for t in j.get("times") or []:
            row = {k: v for k, v in j.items() if k != "times"}
            out.append({**row, "id": f"{j['workflow']}@{t}", "time": str(t)})
    return out


def job_by_id(cfg: dict[str, Any], job_id: str) -> dict[str, Any]:
    for j in expand_jobs(cfg):
        if j["id"] == job_id:
            return j
    raise KeyError(job_id)


def day_disabled(repo: str) -> bool:
    """リポジトリ変数 JARVIS_GMAIL_DAYTIME_DISABLE=1（日中便を止めている）か。読めない・未設定は False。"""
    r = slot._gh(["variable", "get", "JARVIS_GMAIL_DAYTIME_DISABLE", "-R", repo])
    return r.returncode == 0 and str(r.stdout or "").strip() == "1"


def marker_steps(cfg: dict[str, Any]) -> dict[str, str]:
    """ジョブごとの main_marker_step（任意）。指定したジョブだけ本便だけを「実行済み」と数える。"""
    return {str(j["workflow"]): str(j["main_marker_step"]) for j in cfg.get("jobs") or [] if j.get("main_marker_step")}


def slot_time(cfg: dict[str, Any], job_id: str, now: datetime) -> datetime:
    """今日（JST）のその job の定刻。"""
    hh, mm = (int(x) for x in str(job_by_id(cfg, job_id)["time"]).split(":"))
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def due_jobs(cfg: dict[str, Any], now: datetime, kicked: dict[str, str]) -> list[str]:
    """now（JST）時点で起動すべき job id（jobs は workflow 名・day_jobs は workflow@HH:MM）。"""
    grace = timedelta(minutes=int(cfg.get("grace_min") or 90))
    today = now.strftime("%Y-%m-%d")
    out: list[str] = []
    for j in expand_jobs(cfg):
        days = j.get("weekdays")
        if days and now.isoweekday() not in days:
            continue
        hh, mm = (int(x) for x in str(j["time"]).split(":"))
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if not (target <= now <= target + grace):
            continue
        if kicked.get(j["id"]) == today:
            continue
        out.append(j["id"])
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

    limit = slot.guard_settings(cfg)["list_limit"]
    worst = 0
    markers = marker_steps(cfg)
    for jid in due_jobs(cfg, now, kicked):
        job = job_by_id(cfg, jid)
        wf = str(job["workflow"])
        # 日中便（inputs つき）を止めている間は起動せず「未実行」とも数えない（止めた回を毎回起こし直さない）
        if job.get("inputs") and day_disabled(repo):
            print(f"{LOG}: {jid} 日中便は JARVIS_GMAIL_DAYTIME_DISABLE=1 で停止中 → 起動しない")
            continue
        target = slot_time(cfg, jid, now)
        # day_jobs（日中便）は本便専用ステップで数えない: 枠以降に走った実行ならどれでも実行済み
        marker = markers.get(wf) if jid == wf else None
        st = slot.check_slot(repo, wf, target, marker, limit=limit)
        if st == slot.SERVED:
            print(f"{LOG}: {jid} 今日の {target:%H:%M} 枠は実行済み → キック不要")
            kicked[jid] = today
            continue
        if st == slot.PENDING:
            print(f"{LOG}: {jid} {target:%H:%M} 枠の schedule が判定中 → 次の回に見直す")
            continue
        if st == slot.ERROR:
            print(f"{LOG}: {jid} 実行一覧を読めない → 二重を避けて今回は起こさない（次の回に再試行）", file=sys.stderr)
            worst = 1
            continue
        if args.dry_run:
            print(f"{LOG}: dry-run {jid} を起動する予定")
            continue
        cmd = ["workflow", "run", wf, "-R", repo, "--ref", "main"]
        for k, v in (job.get("inputs") or {}).items():
            cmd += ["-f", f"{k}={v}"]
        r = slot._gh(cmd)
        if r.returncode == 0:
            print(f"{LOG}: kicked {jid}")
            kicked[jid] = today
        else:
            print(f"{LOG}: {jid} FAIL: {r.stderr.strip()[:300]}", file=sys.stderr)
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
