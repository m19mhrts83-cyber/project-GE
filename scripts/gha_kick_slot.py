#!/usr/bin/env python3
"""定刻キックと _kick-guard の共通判定 —「その定刻枠（slot）がもう実行済みか」（AI なし・標準ライブラリ＋gh）。

2026-12-08 の直し: 以前は「JST の 0 時以降に実行があるか」（キック側）と「直近 8 時間に dispatch があるか」
（guard 側）で数えていた。GHA の schedule は 17〜23 時間遅れる日があり、
  - キック側: 前日枠の遅延便（例 06:50 着）を当日分と数え、当日の回を起こさなかった（12/2 昼・12/3 朝）
  - guard 側: dispatch から 8 時間を過ぎて着いた遅延便を通し、同じ枠が 2 回走った（ほぼ毎日）
両方を「枠の時刻以降に作られた実行」で数えるように揃える。

  枠の時刻（slot）:
    キック側 = 今日の config の time（JST）
    guard 側 = その schedule 実行の cron が直前に発火した時刻（github.event.schedule から逆算）
  数える実行（served）:
    workflow_dispatch … 枠の時刻以降に作られたもの（guard 側は failure/cancelled を除く＝schedule を保険に残す）
    schedule          … 枠の時刻以降に作られ、本体ジョブが skip されずに走ったもの
    main_marker_step  … 指定したジョブはそのステップが skipped の実行（日中便）を数えない
  判定がつかない実行（pending）: schedule が走り始めたが本体の可否がまだ不明 → キック側は次の回まで待つ
  一覧の読取に失敗（error）: キック側は起こさない・guard 側は skip（二重実行を避ける側に倒す）

guard から:  python3 scripts/gha_kick_slot.py guard --repo R --workflow W --cron "C" --run-id N
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

REPO_DIR = Path(__file__).resolve().parents[1]
CONFIG = REPO_DIR / "config" / "gha_precise_kick.yaml"
UTC = timezone.utc

# 差し替え: 設定値は config/gha_precise_kick.yaml の guard: にまとめる（無いときの既定値）
DEFAULTS = {
    "cron_lookback_days": 8,  # guard が cron の直前発火を探す範囲（週次 cron でも見つかる日数）
    "list_limit": 30,  # 枠以降の実行を gh run list で読む件数
}

SERVED, PENDING, NONE, ERROR = "served", "pending", "none", "error"


# ---------- cron ----------

def _field(spec: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
            if step != 1:
                b = hi
        out.update(range(a, b + 1, step))
    return out


def last_fire(cron: str, at: datetime, lookback_days: int = DEFAULTS["cron_lookback_days"]) -> datetime | None:
    """cron（UTC・5 フィールド）が at 以前に発火した直近の時刻。見つからなければ None。"""
    f = cron.split()
    if len(f) != 5:
        raise ValueError(f"cron は 5 フィールド: {cron!r}")
    mins, hours = _field(f[0], 0, 59), _field(f[1], 0, 23)
    doms, months = _field(f[2], 1, 31), _field(f[3], 1, 12)
    dows = {d % 7 for d in _field(f[4], 0, 7)}
    dom_any, dow_any = f[2] == "*", f[4] == "*"
    t = at.astimezone(UTC).replace(second=0, microsecond=0)
    end = t - timedelta(days=lookback_days)
    while t >= end:
        dow = (t.isoweekday()) % 7  # 0=日
        if dom_any or dow_any:
            day_ok = (t.day in doms) and (dow in dows)
        else:  # cron の慣例: 日と曜日の両方を指定したら OR
            day_ok = (t.day in doms) or (dow in dows)
        if t.month in months and day_ok and t.hour in hours:
            ms = [m for m in sorted(mins, reverse=True) if m <= t.minute]
            if ms:
                return t.replace(minute=ms[0])
        t = (t.replace(minute=0) - timedelta(minutes=1))  # 前の時間の 59 分へ
    return None


# ---------- 1 件の実行の判定 ----------

def _is_guard_job(name: str) -> bool:
    return name == "guard" or name.startswith("guard /") or name.startswith("guard/")


def run_state(run: dict[str, Any], marker_step: str | None = None, *, count_failed_dispatch: bool = True) -> str:
    """gh run view --json event,status,conclusion,jobs の 1 件 → served / pending / none。"""
    event = run.get("event") or ""
    done = (run.get("status") or "") == "completed"
    concl = run.get("conclusion") or ""
    jobs = [j for j in (run.get("jobs") or []) if not _is_guard_job(str(j.get("name") or ""))]

    if marker_step:
        for job in jobs:
            for st in job.get("steps") or []:
                if st.get("name") != marker_step:
                    continue
                sc = st.get("conclusion") or ""
                if sc == "skipped":
                    return NONE  # 日中便
                if sc or st.get("status") == "in_progress":
                    if event == "workflow_dispatch" and not count_failed_dispatch and done and concl in ("failure", "cancelled"):
                        return NONE
                    return SERVED

    if event == "workflow_dispatch":
        if not count_failed_dispatch and done and concl in ("failure", "cancelled"):
            return NONE
        return SERVED  # 走行中・未到達も「起こした」と数える（従来どおり）

    # schedule（その他のイベントも同じ扱い）
    decided = [j for j in jobs if (j.get("conclusion") or "") not in ("", "skipped")]
    running = [j for j in jobs if (j.get("status") or "") == "in_progress" and not j.get("conclusion")]
    if marker_step:
        # 本体は走ったがマーカーに未到達: 日中便か本便かまだ分からない
        if (decided or running) and not done:
            return PENDING
        if decided:  # 完了したのにマーカーが無い＝本便ステップ手前で失敗。本便として数える（二重を避ける側）
            return SERVED
    else:
        if decided or running:
            return SERVED
    if done:
        return NONE  # guard が skip した・本体が無い
    return PENDING  # guard 判定待ち


def slot_status(
    runs: Iterable[dict[str, Any]],
    slot_utc: datetime,
    view: Callable[[int], dict[str, Any] | None],
    marker_step: str | None = None,
    *,
    exclude_id: int | None = None,
    count_failed_dispatch: bool = True,
    pending_schedule_counts: bool = False,
) -> str:
    """枠の時刻以降に作られた実行を見て served / pending / none / error。

    runs: gh run list --json databaseId,event,createdAt の配列。view(id) は gh run view の JSON（失敗で None）。
    """
    slot_s = slot_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    pending = False
    for r in runs:
        rid = int(r.get("databaseId") or 0)
        if exclude_id and rid == exclude_id:
            continue
        if str(r.get("createdAt") or "") < slot_s:
            continue  # 前の枠の遅延便は数えない（今回の直しの要点）
        v = view(rid)
        if v is None:
            return ERROR
        st = run_state(v, marker_step, count_failed_dispatch=count_failed_dispatch)
        if st == SERVED:
            return SERVED
        if st == PENDING:
            if v.get("event") == "workflow_dispatch" or pending_schedule_counts:
                return SERVED
            pending = True
    return PENDING if pending else NONE


# ---------- gh ----------

def _gh(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)


def gh_list_runs(repo: str, wf: str, limit: int) -> list[dict[str, Any]] | None:
    r = _gh(["run", "list", "-R", repo, "-w", wf, "-L", str(limit), "--json", "databaseId,event,createdAt"])
    if r.returncode != 0:
        print(f"gh run list FAIL: {r.stderr.strip()[:300]}", file=sys.stderr)
        return None
    try:
        return json.loads(r.stdout or "[]")
    except ValueError:
        return None


def gh_view_run(repo: str, rid: int) -> dict[str, Any] | None:
    r = _gh(["run", "view", str(rid), "-R", repo, "--json", "event,status,conclusion,jobs"])
    if r.returncode != 0:
        print(f"gh run view {rid} FAIL: {r.stderr.strip()[:300]}", file=sys.stderr)
        return None
    try:
        return json.loads(r.stdout or "{}")
    except ValueError:
        return None


def check_slot(repo: str, wf: str, slot_utc: datetime, marker_step: str | None = None, *, limit: int | None = None,
               exclude_id: int | None = None, count_failed_dispatch: bool = True,
               pending_schedule_counts: bool = False) -> str:
    runs = gh_list_runs(repo, wf, limit or DEFAULTS["list_limit"])
    if runs is None:
        return ERROR
    return slot_status(
        runs, slot_utc, lambda rid: gh_view_run(repo, rid), marker_step,
        exclude_id=exclude_id, count_failed_dispatch=count_failed_dispatch,
        pending_schedule_counts=pending_schedule_counts,
    )


# ---------- 設定 ----------

def load_config(path: Path = CONFIG) -> dict[str, Any]:
    import yaml  # GHA の guard では無ければ pip で入れる（_kick-guard.yml）

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def guard_settings(cfg: dict[str, Any]) -> dict[str, int]:
    g = cfg.get("guard") or {}
    return {k: int(g.get(k) or v) for k, v in DEFAULTS.items()}


def marker_for(cfg: dict[str, Any], wf: str, cron: str | None = None) -> str | None:
    """本便専用ステップ名。cron を渡すと、その cron が本便の定刻（jobs の time）と同じ時だけ返す
    （日中便の cron では None＝枠以降に走った実行ならどれでも実行済み）。"""
    for j in cfg.get("jobs") or []:
        if str(j.get("workflow")) == wf and j.get("main_marker_step"):
            if cron is not None:
                f = cron.split()
                hh, mm = (int(x) for x in str(j["time"]).split(":"))
                if len(f) != 5 or f[0] != str(mm) or f[1] != str((hh - 9) % 24):
                    continue
            return str(j["main_marker_step"])
    return None


# ---------- guard CLI ----------

def guard_decision(status: str) -> bool:
    """guard 側: 枠が実行済み（served）か、読めない（error）なら skip。"""
    return status in (SERVED, ERROR)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("guard")
    g.add_argument("--repo", required=True)
    g.add_argument("--workflow", required=True, help="workflow ファイル名（例 jarvis-mail-action-noon.yml）")
    g.add_argument("--cron", required=True, help="github.event.schedule")
    g.add_argument("--run-id", type=int, required=True)
    g.add_argument("--now", help="試験用 ISO8601（既定は現在時刻）")
    a = ap.parse_args(argv)

    cfg = load_config()
    gs = guard_settings(cfg)
    now = datetime.fromisoformat(a.now) if a.now else datetime.now(UTC)
    slot = last_fire(a.cron, now, gs["cron_lookback_days"])
    if slot is None:
        print(f"::warning::cron {a.cron!r} の直前発火が {gs['cron_lookback_days']} 日内に無い → skip しない")
        print("skip=false")
        return 0
    st = check_slot(
        a.repo, a.workflow, slot, marker_for(cfg, a.workflow, a.cron), limit=gs["list_limit"],
        exclude_id=a.run_id, count_failed_dispatch=False, pending_schedule_counts=False,
    )
    slot_s = slot.strftime("%Y-%m-%dT%H:%MZ")
    if st == ERROR:
        print(f"::error::実行一覧を読めない → 二重実行を避けて skip（枠 {slot_s}）")
    elif st == SERVED:
        print(f"::notice::枠 {slot_s} は実行済み（定刻キック等）→ この schedule は skip")
    else:
        print(f"枠 {slot_s} は未実行（{st}）→ 実行する")
    print(f"skip={'true' if guard_decision(st) else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
