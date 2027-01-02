#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定時の見張り（アイテム419）— 全室の定時を外から集めて「動いている証拠」を残す。AI を呼ばない。

  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_schedule_watch.py run             # 集めて判定して表示（書かない）
  ~/selenium_env/venv/bin/python scripts/jarvis_schedule_watch.py run --apply     # 状態ファイルと Supabase へ書く
  ~/selenium_env/venv/bin/python scripts/jarvis_schedule_watch.py night-line      # 夜の総まとめ用の1行（⚫🔴が無ければ何も出さない）

集める物（各定時のコードは直さない・読むだけ）:
  Orca 定時   … orca automations list / runs（起きた・事前チェックで黙った・事前チェックの出力）
  GitHub      … .github/workflows の schedule と gh run list
  launchd     … ~/Library/LaunchAgents の plist と launchctl print（実行回数 runs・最後の終了コード）
  書き込み口  … 各室が scripts/jarvis_heartbeat.py で書いた「見た件数と結果」（Supabase と Mac の控え）
状態（設定 config/schedule_watch.yaml の judge）:
  🟢 green 異常なし（N日連続）／🟡 yellow 空振りの疑い／🔴 red 異常・失敗／⚫ black 止まり／⚪ white 見張りなし
書く物（--apply）:
  .jarvis_state/schedule_watch/state.json   収集の控え（前回の runs・日ごとのまとめ）
  .jarvis_state/schedule_watch.json         315 の「異常→1手」の事前チェックが読む（⚫＝stopped・🔴＝failed・他は ok）
  .jarvis_state/schedule_watch_night.txt    夜の総まとめ用の1行（⚫🔴が無ければ空）
  Supabase schedule_heartbeats（source=collector）と sync_meta.schedule_watch_meta
読めなかった種類は「収集できず」と残し、前の値を正常や0にしない。
入口: launchd 30分ごと（launchd/schedule_watch_runner.sh）。315 鮮度監視から呼んでも同じ結果になる。
停止: JARVIS_SCHEDULE_WATCH_DISABLE=1
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import plistlib
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_heartbeat as hb  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "schedule_watch.yaml"
JST = ZoneInfo("Asia/Tokyo")
UTC = timezone.utc
MARK = {"green": "🟢", "yellow": "🟡", "red": "🔴", "black": "⚫", "white": "⚪"}
RANK = {"black": 4, "red": 3, "yellow": 2, "green": 1, "white": 0}
SYNC_KEY = "schedule_watch_meta"


# ------------------------------------------------------------------ 予定（cron・RRULE・launchd）

def _field(expr: str, lo: int, hi: int) -> set[int] | None:
    """cron の1項目 → 値の集合。'*' は None（制限なし）。"""
    if expr == "*":
        return None
    out: set[int] = set()
    for part in expr.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = int(x), int(y)
        else:
            a = b = int(part)
            if step > 1:
                b = hi
        out.update(range(a, b + 1, step))
    return out


class Entry:
    """1つの予定（分・時・日・月・曜日。曜日は 0=日曜）。"""

    def __init__(self, tz, minutes, hours, dom=None, months=None, dow=None):
        self.tz = tz
        self.minutes = sorted(minutes) if minutes is not None else list(range(60))
        self.hours = sorted(hours) if hours is not None else list(range(24))
        self.dom, self.months = dom, months
        self.dow = {d % 7 for d in dow} if dow is not None else None

    def _day_ok(self, d: datetime) -> bool:
        if self.months is not None and d.month not in self.months:
            return False
        wd = (d.weekday() + 1) % 7
        if self.dom is not None and self.dow is not None:  # cron の決まり: 両方あれば、どちらか
            return d.day in self.dom or wd in self.dow
        if self.dom is not None:
            return d.day in self.dom
        if self.dow is not None:
            return wd in self.dow
        return True

    def next_after(self, after: datetime) -> datetime | None:
        loc = after.astimezone(self.tz)
        day = loc.replace(hour=0, minute=0, second=0, microsecond=0)
        for i in range(400):
            d = day + timedelta(days=i)
            if not self._day_ok(d):
                continue
            for h in self.hours:
                for m in self.minutes:
                    t = d.replace(hour=h, minute=m)
                    if t > loc:
                        return t.astimezone(UTC)
        return None


def cron_entry(expr: str, tz) -> Entry | None:
    p = expr.split()
    if len(p) != 5:
        return None
    try:
        return Entry(tz, _field(p[0], 0, 59), _field(p[1], 0, 23), _field(p[2], 1, 31), _field(p[3], 1, 12), _field(p[4], 0, 7))
    except ValueError:
        return None


_DAYS = {"SU": 0, "MO": 1, "TU": 2, "WE": 3, "TH": 4, "FR": 5, "SA": 6}


def rrule_entry(rule: str, tz) -> Entry | None:
    kv = dict(x.split("=", 1) for x in rule.split(";") if "=" in x)
    if kv.get("FREQ") not in ("DAILY", "WEEKLY") or kv.get("INTERVAL", "1") != "1":
        return None
    try:
        hours = {int(x) for x in kv["BYHOUR"].split(",")}
        minutes = {int(x) for x in kv.get("BYMINUTE", "0").split(",")}
        dow = {_DAYS[x] for x in kv["BYDAY"].split(",")} if "BYDAY" in kv else None
    except (KeyError, ValueError):
        return None
    if kv["FREQ"] == "WEEKLY" and dow is None:
        return None
    return Entry(tz, minutes, hours, dow=dow)


class Plan:
    """定時の予定。entries（時刻で動く）か every_min（間隔で動く）か daemon（常駐）。"""

    def __init__(self, entries: list[Entry] | None = None, every_min: float | None = None, daemon: bool = False):
        self.entries, self.every_min, self.daemon = entries or [], every_min, daemon

    @property
    def known(self) -> bool:
        return bool(self.entries) or self.every_min is not None or self.daemon

    def next_after(self, after: datetime) -> datetime | None:
        if self.every_min is not None:
            return after + timedelta(minutes=self.every_min)
        ts = [t for t in (e.next_after(after) for e in self.entries) if t]
        return min(ts) if ts else None

    def interval_min(self, at: datetime) -> float | None:
        """at の次の予定と、その次の予定の間（分）。"""
        if self.every_min is not None:
            return self.every_min
        a = self.next_after(at)
        b = self.next_after(a) if a else None
        return (b - a).total_seconds() / 60 if a and b else None


def orca_plan(rrule: str | None, tzname: str | None) -> Plan:
    if not rrule:
        return Plan()
    try:
        tz = ZoneInfo(tzname or "Asia/Tokyo")
    except Exception:
        tz = JST
    e = rrule_entry(rrule, tz) if "FREQ=" in rrule else cron_entry(rrule, tz)
    return Plan([e]) if e else Plan()


def gha_plan(yml_text: str) -> Plan:
    crons = re.findall(r"""^\s*-\s*cron:\s*["']([^"']+)["']""", yml_text, re.M)
    return Plan([e for e in (cron_entry(c, UTC) for c in crons) if e])


def launchd_plan(pl: dict[str, Any]) -> Plan:
    if pl.get("KeepAlive"):
        return Plan(daemon=True)
    entries: list[Entry] = []
    sci = pl.get("StartCalendarInterval")
    for c in ([sci] if isinstance(sci, dict) else (sci or [])):
        one = lambda k: ({int(c[k])} if k in c else None)  # noqa: E731
        entries.append(Entry(JST, one("Minute"), one("Hour"), one("Day"), one("Month"), one("Weekday")))
    if entries:
        return Plan(entries)
    if "StartInterval" in pl:
        return Plan(every_min=float(pl["StartInterval"]) / 60)
    return Plan()


# ------------------------------------------------------------------ 判定（純関数）

def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


EARLY_STAMP_MIN = 5  # 予定のこの分数以内に付いた記録は、その予定の回とみなす


def deadline(plan: Plan, last: datetime, judge: dict[str, Any], observed_gap_min: float | None = None) -> tuple[datetime | None, datetime | None]:
    """(次に動くはずの時刻, これを過ぎたら止まり)。"""
    due = plan.next_after(last)
    # 収集の時刻が予定の直前に付く（例: 10:14:29 で記録された 10:15 の回）。
    # 時刻指定の予定で、直後の予定が数分以内なら、その回は走った回として次へ送る。
    if due and plan.every_min is None and (due - last) <= timedelta(minutes=EARLY_STAMP_MIN):
        last = due
        due = plan.next_after(last)
    if not due:
        return None, None
    iv = plan.interval_min(last) or 0
    grace = _clamp(iv * float(judge.get("grace_ratio", 0.5)), float(judge.get("grace_min_minutes", 10)),
                   float(judge.get("grace_max_hours", 12)) * 60)
    dead = due + timedelta(minutes=grace)
    if observed_gap_min:
        dead = max(dead, last + timedelta(minutes=observed_gap_min * float(judge.get("observed_gap_ratio", 1.5))))
    return due, dead


def p90(vals: list[float]) -> float | None:
    if len(vals) < 5:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * 0.9))]


def streak(days: dict[str, dict[str, Any]], today: str, state_now: str) -> int:
    """異常なしが続いた日数（今日を含む。記録の無い日で切る）。"""
    if state_now != "green":
        return 0
    n, d = 1, datetime.fromisoformat(today).date()
    while True:
        d -= timedelta(days=1)
        r = days.get(d.isoformat())
        if not r or r.get("worst") != "green":
            return n
        n += 1


def quiet_by_design(events: list[dict[str, Any]], n: int = 3) -> bool:
    """直近の回がどれも「起きた」か「事前チェックが何を見たか報告して見送った」なら True。
    回が1つも無い・出力の無い見送りが混じる時は False（壊れて永久に起きない形を 🟡 で拾う）。"""
    recent = sorted(events, key=lambda e: e["at"])[-n:]
    return bool(recent) and all(e.get("woke") or e.get("checked") for e in recent)


def judge_job(job: dict[str, Any], days: dict[str, dict[str, Any]], now: datetime, judge: dict[str, Any]) -> tuple[str, str]:
    """(state, 短い理由)。job: plan・last_run_at・last_result・daemon_running・has_precheck・zero_ok・watch・first_seen・resumed_at。"""
    if job.get("watch") is False:
        return "white", job.get("why") or "対象から外してある"
    plan: Plan = job["plan"]
    if plan.daemon:
        return ("green", "常駐・動いている") if job.get("daemon_running") else ("black", "常駐なのに動いていない")
    if not plan.known:
        return "white", "予定を読めない"
    last: datetime | None = job.get("last_run_at")
    base = last or job.get("first_seen") or now
    due, dead = deadline(plan, base, judge, job.get("observed_gap_min"))
    resumed: datetime | None = job.get("resumed_at")
    if dead and resumed and plan.every_min is not None and job.get("kind", "launchd") == "launchd":
        # Mac が寝ていた直後は、間隔で動く定時が1周するまで待つ
        dead = max(dead, resumed + timedelta(minutes=plan.every_min * 1.5 + 5))
    if dead and now > dead:
        return "black", ("予定を過ぎても走っていない" if last else "走った記録がない")
    if job.get("exit_bad"):
        return "red", job.get("last_why") or "最後の終了コードが0でない"
    if not last:
        return "green", "初回の予定の前"
    if job.get("last_result") in ("error", "alert"):
        return "red", job.get("last_why") or ("途中で失敗" if job["last_result"] == "error" else "異常を見つけた")
    if not job.get("zero_ok"):
        ran = [d for _, d in sorted(days.items(), reverse=True) if d.get("runs")]
        n = int(judge.get("zero_days", 3))
        recent = ran[:n]
        if len(recent) >= n and all(d.get("seen") == 0 for d in recent):
            return "yellow", f"見た件数0が{n}日続いた"
        # 月1回だけ起きる定時（毎週走り、事前チェックが日付で見送る）は、14日では必ず「起きていない」に見える。定時ごとに窓を替えられる
        m = int(job.get("never_woke_days") or judge.get("never_woke_days", 14))
        if job.get("has_precheck"):
            span = [days.get((now.astimezone(JST).date() - timedelta(days=i)).isoformat()) for i in range(m)]
            if all(d is not None for d in span) and sum(int(d.get("woke") or 0) for d in span) == 0 \
                    and not quiet_by_design(job.get("events") or []):
                return "yellow", f"{m}日間1回も起きていない"
    return "green", "異常なし"


# ------------------------------------------------------------------ 収集

def _run(cmd: list[str], timeout: int = 90, cwd: Path | None = None) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[:120] or f"exit {r.returncode}")
    return r.stdout


def _ms(v: Any) -> datetime | None:
    return datetime.fromtimestamp(v / 1000, UTC) if isinstance(v, (int, float)) and v > 0 else None


def _iso(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


_LAST: dict[str, Any] = {}  # 直近の Orca の一覧（1回きりの期限切れを数えるための控え）
BOT_RE = re.compile(r"^★?(\d{3})(.*?)_(.+)$")


# 動いている途中の Orca の状態。ここで数えると、あとで completed になっても 🔴 が次の予定まで残る
# （dispatching のまま拾った週1の回が1週間 🔴 だった。2026-12-23 アイテム589）
ORCA_IN_PROGRESS = ("pending", "queued", "prechecking", "dispatching", "dispatched", "launching", "starting", "running")
# 前の回が同じチャットで待っている（質問の答え待ち・使用量の上限）ため、Orca が重ねずに見送った回の印。
# 1.4.328 から、チャットで続ける定時ではこの見送りが普通に起きる。失敗ではないので数えない。
# 待ちが長引けば「予定を過ぎても走っていない」の ⚫ で出る（アイテム570）
ORCA_WAITING_BEHIND = "earlierRunQueued"


def orca_event(run: dict[str, Any], seen_re: re.Pattern[str]) -> dict[str, Any] | None:
    """Orca の1回分 → {at, result, seen, woke, ref, why}（事前チェックの見送りは checked も）。動いている途中の回・前の回を待って見送った回は None。"""
    at = _ms(run.get("scheduledFor")) or _ms(run.get("createdAt"))
    st = str(run.get("status") or "")
    if not at or st in ORCA_IN_PROGRESS:
        return None
    if st == "skipped_unavailable" and run.get("errorCode") == ORCA_WAITING_BEHIND:
        return None
    pre = run.get("precheckResult") or {}
    seen = None
    m = seen_re.search(str(pre.get("stdout") or ""))
    if m:
        seen = int(m.group(1))
    ev = {"at": at, "seen": seen, "woke": 1 if st == "completed" else 0, "ref": f"orca run {run.get('runNumber')}", "why": None}
    if st == "completed":
        ev["result"] = "ok"
    elif st == "skipped_precheck":
        bad = pre.get("timedOut") or pre.get("error") or pre.get("exitCode") not in (0, 1)
        ev["result"] = "error" if bad else ("zero" if seen == 0 else "ok")
        ev["why"] = "事前チェックが異常終了" if bad else None
        # exit 1 は Python の例外や cd の失敗でも出る。何を見たかの出力があり、例外の跡が無い時だけ「健全に見た」とする
        ev["checked"] = bool(not bad and pre.get("exitCode") == 1 and str(pre.get("stdout") or "").strip()
                             and "Traceback (most recent call last)" not in str(pre.get("stderr") or ""))
    else:
        ev["result"], ev["why"] = "error", f"Orca の状態 {st}"[:60]
    return ev


def collect_orca(cfg: dict[str, Any], run_cmd=_run) -> list[dict[str, Any]]:
    bots = {b["id"]: b.get("name") or "" for b in (json.loads(run_cmd(["orca", "bot", "list", "--json"]))["result"].get("bots") or [])}
    autos = json.loads(run_cmd(["orca", "automations", "list", "--json"]))["result"]["automations"]
    _LAST["autos"] = autos
    runs = json.loads(run_cmd(["orca", "automations", "runs", "--json"], timeout=180))["result"]["runs"]
    by: dict[str, list[dict[str, Any]]] = {}
    for r in runs:
        by.setdefault(r.get("automationId"), []).append(r)
    _LAST["ran_ids"] = set(by)
    ov = cfg.get("overrides") or {}
    jobs = []
    for a in autos:
        if not a.get("rrule"):
            continue  # 1回きり・イベント待ちは名簿に入れない（期限切れの数だけ別に数える）
        jid = f"orca:{a['id'][:8]}"
        o = ov.get(jid) or {}
        m = BOT_RE.match(bots.get((a.get("bot") or {}).get("botId"), ""))
        # 見た件数は推し量らない。事前チェックが「seen=数字」と出した時（か、設定の型に合った時）だけ拾う
        seen_re = re.compile(o.get("seen_regex") or r"\bseen=(\d+)")
        evs = [e for e in (orca_event(r, seen_re) for r in by.get(a["id"], [])) if e]
        jobs.append({
            "job_id": jid, "kind": "orca", "label": str(a.get("name") or "")[:160],
            "room": m.group(1) if m else None, "owner": m.group(3) if m else None,
            "plan": orca_plan(a.get("rrule"), a.get("timezone")), "events": evs,
            "has_precheck": bool(a.get("precheck")), "first_seen": _ms(a.get("createdAt")),
            **({"watch": False, "why": "止めてある"} if a.get("enabled") is False else {}),
        })
    return jobs


def overdue_oneshots(autos: list[dict[str, Any]], runs_by: set[str], now: datetime) -> int:
    """1回きりの定時のうち、期限と待ち時間を過ぎても走った記録が無い本数。"""
    n = 0
    for a in autos:
        by = _ms((a.get("once") or {}).get("by"))
        grace = timedelta(minutes=float(a.get("missedRunGraceMinutes") or 720))
        if a.get("enabled") and by and by + grace < now and a["id"] not in runs_by:
            n += 1
    return n


def owner_of(kind: str, name: str, cfg: dict[str, Any]) -> tuple[str | None, str | None]:
    for o in ((cfg.get("owners") or {}).get(kind) or []):
        if fnmatch.fnmatch(name, str(o.get("match"))):
            return str(o.get("room")) if o.get("room") else None, o.get("owner")
    return None, None


def collect_gha(cfg: dict[str, Any], repo: Path = REPO, run_cmd=_run, fetch: bool = True) -> list[dict[str, Any]]:
    """fetch=False は GitHub を呼ばず、予定だけ読む（前回までの記録で判定し直す）。"""
    events = set((cfg.get("collect") or {}).get("gha_events") or ["schedule", "workflow_dispatch"])
    jobs: list[dict[str, Any]] = []
    failed: list[str] = []
    # 別のリポで動く workflow は、置き場と予定を設定から読む（手元に同じ名前の古い写しがあっても、そちらは見ない）
    other = {str(o["file"]): o for o in ((cfg.get("collect") or {}).get("gha_other_repos") or [])}
    targets: list[tuple[str, Plan, list[str]]] = [
        (f.name, gha_plan(f.read_text(encoding="utf-8")), [])
        for f in sorted((repo / ".github" / "workflows").glob("*.yml")) if f.name not in other]
    for name, o in other.items():
        e = cron_entry(str(o.get("cron") or ""), UTC)
        targets.append((name, Plan([e]) if e else Plan(), ["-R", str(o["repo"])]))
    for name, plan, repo_args in targets:
        if not plan.known:
            continue
        room, owner = owner_of("gha", name, cfg)
        job = {"job_id": f"gha:{name}", "kind": "gha", "label": name, "room": room, "owner": owner, "plan": plan, "events": []}
        jobs.append(job)
        try:
            rows = json.loads(run_cmd(["gh", "run", "list", "-w", name, *repo_args, "-L", "40", "--json",
                                       "databaseId,createdAt,conclusion,event,status"], cwd=repo) or "[]") if fetch else []
        except Exception as e:
            # 1本読めなくても他を止めない（例: 手元にだけあって GitHub にまだ無い workflow）
            failed.append(f"{name}: {type(e).__name__}: {e}"[:100])
            job["fetch_failed"] = True
            if "not found on the default branch" in str(e):
                job.update({"watch": False, "why": "GitHub にまだ無い（手元だけの workflow）"})
            continue
        evs = []
        for r in rows:
            at, con = _iso(r.get("createdAt")), r.get("conclusion")
            if not at or r.get("event") not in events or r.get("status") != "completed" or con in ("cancelled", "skipped"):
                continue
            bad = con != "success"
            evs.append({"at": at, "result": "error" if bad else "ok", "seen": None, "woke": None,
                        "ref": f"gh run {r.get('databaseId')}", "why": f"GitHub の結果 {con}" if bad else None})
        job["events"] = evs
    if jobs and len(failed) == len(jobs):
        raise RuntimeError(failed[0])  # 全部読めない＝GitHub に繋がらない。前回の値を残す
    return jobs


def launchctl_info(text: str) -> dict[str, Any]:
    g = lambda pat: (re.search(pat, text, re.M) or [None, None])[1]  # noqa: E731
    runs, code, pid = g(r"^\s*runs = (\d+)"), g(r"^\s*last exit code = (-?\d+)"), g(r"^\s*pid = (\d+)")
    return {"runs": int(runs) if runs else None, "exit": int(code) if code else None, "running": pid is not None}


def collect_launchd(cfg: dict[str, Any], prev: dict[str, Any], now: datetime, run_cmd=_run,
                    agents_dir: Path | None = None) -> list[dict[str, Any]]:
    """runs（実行回数）が前回より増えていたら「走った」。初めて見る定時は今の値を控えるだけ。"""
    prefix = str((cfg.get("collect") or {}).get("launchd_prefix") or "com.")
    agents_dir = agents_dir or Path.home() / "Library" / "LaunchAgents"
    uid = os.getuid()
    jobs = []
    for f in sorted(agents_dir.glob(f"{prefix}*.plist")):
        try:
            pl = plistlib.loads(f.read_bytes())
        except Exception:
            continue
        label = str(pl.get("Label") or f.stem)
        name = label[len(prefix):] if label.startswith(prefix) else label
        jid = f"launchd:{name}"
        plan = launchd_plan(pl)
        room, owner = owner_of("launchd", name, cfg)
        job = {"job_id": jid, "kind": "launchd", "label": name, "room": room, "owner": owner, "plan": plan, "events": []}
        try:
            info = launchctl_info(run_cmd(["launchctl", "print", f"gui/{uid}/{label}"], timeout=20))
        except Exception:
            job.update({"watch": False, "why": "launchd に読み込まれていない"})
            jobs.append(job)
            continue
        job["daemon_running"] = info["running"]
        job["counter"] = info["runs"]
        before = (prev.get(jid) or {}).get("counter")
        bad = info["exit"] not in (0, None) and not info["running"] and not plan.daemon
        job["exit_bad"] = bad
        job["exit_why"] = f"最後の終了コード {info['exit']}" if bad else None
        if info["runs"] is not None and before is not None and info["runs"] != before and not plan.daemon:
            n = info["runs"] - before if info["runs"] > before else info["runs"]  # 減っていたら再読み込み・再起動のあと
            for i in range(min(n, 500)):
                last_one = i == n - 1
                job["events"].append({"at": now, "result": "error" if (bad and last_one) else "ok", "seen": None, "woke": None,
                                      "ref": None, "why": job["exit_why"] if (bad and last_one) else None})
        jobs.append(job)
    return jobs


# ------------------------------------------------------------------ まとめ（状態ファイル ⇄ 判定 ⇄ 行）

def fold(job: dict[str, Any], st: dict[str, Any], keep_days: int, now: datetime) -> None:
    """まだ数えていない回を日ごとのまとめへ足す。st は state.json の1定時分（書き換える）。
    参照先（run 番号）のある回は参照先で、無い回（launchd）は前回の印より後かどうかで、二重に数えない。"""
    cursor = _iso(st.get("cursor"))
    refs: list[str] = st.setdefault("refs", [])
    known = set(refs)
    days = st.setdefault("days", {})
    cut = (now.astimezone(JST).date() - timedelta(days=keep_days)).isoformat()
    evs = sorted(job.get("events") or [], key=lambda e: e["at"])
    for e in evs:
        day = e["at"].astimezone(JST).date().isoformat()
        if e.get("ref") and e["ref"] in known and e["ref"] == st.get("last_ref") and st.get("last_from") == "collector" \
                and e["result"] != st.get("last_result"):
            # 最後に数えた回の結果が、あとで変わった（途中の状態で拾った回が completed になった等）。最後の結果だけ直す
            d = days.get(day)
            if d and st.get("last_result") in ("error", "alert") and e["result"] not in ("error", "alert"):
                d["fails"] = max(0, int(d.get("fails") or 0) - 1)
            elif d and e["result"] in ("error", "alert") and st.get("last_result") not in ("error", "alert"):
                d["fails"] = int(d.get("fails") or 0) + 1
            st.update({"last_result": e["result"], "last_why": e.get("why")})
            continue
        if day < cut or (e.get("ref") in known if e.get("ref") else bool(cursor and e["at"] <= cursor)):
            continue
        d = days.setdefault(day, {"runs": 0, "fails": 0})
        d["runs"] += 1
        if e["result"] in ("error", "alert"):
            d["fails"] += 1
        if e.get("woke") is not None:
            d["woke"] = int(d.get("woke") or 0) + e["woke"]
        if e.get("seen") is not None:
            d["seen"] = int(d.get("seen") or 0) + e["seen"]
        if e.get("ref"):
            refs.append(e["ref"])
        prev_last = _iso(st.get("last_run_at"))
        if not prev_last or e["at"] >= prev_last:
            st.update({"last_run_at": e["at"].isoformat(), "last_result": e["result"], "last_why": e.get("why"),
                       "last_ref": e.get("ref"), "last_from": "collector"})
    if evs:
        st["cursor"] = max(cursor, evs[-1]["at"]).isoformat() if cursor else evs[-1]["at"].isoformat()
    del refs[:-600]
    gaps = [(b["at"] - a["at"]).total_seconds() / 60 for a, b in zip(evs, evs[1:])]
    if gaps:
        st["observed_gap_min"] = p90(gaps)
    if job.get("counter") is not None:
        st["counter"] = job["counter"]
    st.setdefault("first_seen", (job.get("first_seen") or now).isoformat())
    for k in [k for k in days if k < cut]:
        days.pop(k)


def apply_writer(st: dict[str, Any], wrows: Iterable[dict[str, Any]]) -> None:
    """書き込み口の行（その日の合計）を日ごとのまとめへ重ねる。見た件数と結果は、書いた室の値を優先する。"""
    days = st.setdefault("days", {})
    for w in sorted(wrows, key=lambda w: str(w["day"])):
        d = days.setdefault(str(w["day"]), {"runs": 0, "fails": 0})
        d["runs"] = max(int(d.get("runs") or 0), int(w.get("runs") or 0))
        d["fails"] = max(int(d.get("fails") or 0), int(w.get("fails") or 0))
        if w.get("seen") is not None:
            d["seen"] = int(w["seen"])
        at, last = _iso(w.get("last_run_at")), _iso(st.get("last_run_at"))
        # 外から見た最後の回と同じ回（45分以内）か、それより新しければ、書いた室の結果を採る
        if at and (not last or at >= last - timedelta(minutes=45)):
            st.update({"last_result": w.get("last_result") or st.get("last_result"), "last_why": w.get("note"), "last_from": "writer"})
            if not last or at > last:
                st["last_run_at"] = at.isoformat()


def build_row(job: dict[str, Any], st: dict[str, Any], now: datetime, cfg: dict[str, Any], resumed_at: datetime | None) -> dict[str, Any]:
    judge = cfg.get("judge") or {}
    o = (cfg.get("overrides") or {}).get(job["job_id"]) or {}
    plan: Plan = job["plan"]
    if o.get("interval_min") and not plan.known:
        plan = Plan(every_min=float(o["interval_min"]))
    last = _iso(st.get("last_run_at"))
    today = now.astimezone(JST).date().isoformat()
    days = st.setdefault("days", {})
    obs = st.get("observed_gap_min") if job["kind"] in (judge.get("observed_gap_kinds") or []) else None
    result, why_last = st.get("last_result"), st.get("last_why")
    exit_bad = job.get("exit_bad")
    if job["kind"] == "launchd" and st.get("last_from") != "writer":
        # launchd は「今の終了コード」で決める（直ったら次の収集で戻る）
        result, why_last = ("error", job.get("exit_why")) if exit_bad else ("ok" if last else None, None)
    elif job["kind"] == "launchd" and exit_bad and result in ("ok", "zero"):
        # 失敗の回を外から見たあとで、同じ定時が手で走り直して ok/zero を書いた（週1の定時は次の予定まで
        # 終了コードが1のまま残る）。書いた回の方が新しいときだけ、その結果を採る
        seen_at = _iso(st.get("cursor"))
        if last and seen_at and last > seen_at:
            exit_bad = False
    j = {**job, "plan": plan, "last_run_at": last, "last_result": result, "last_why": why_last, "exit_bad": exit_bad,
         "first_seen": _iso(st.get("first_seen")), "resumed_at": resumed_at, "observed_gap_min": obs,
         "zero_ok": bool(o.get("zero_ok")), "never_woke_days": o.get("never_woke_days")}
    if o.get("watch") is False:
        j.update({"watch": False, "why": o.get("why")})
    state, why = judge_job(j, days, now, judge)
    d = days.setdefault(today, {"runs": 0, "fails": 0})
    if state != "white" and RANK[state] > RANK.get(d.get("worst") or "white", 0):
        d["worst"] = state
    due = None
    if plan.known and not plan.daemon:
        due, _ = deadline(plan, last or j["first_seen"] or now, judge, obs)
    iv = plan.interval_min(now) if plan.known and not plan.daemon else None
    return {
        "job_id": job["job_id"], "day": today, "source": "collector",
        "room": job.get("room"), "owner": job.get("owner"), "kind": job["kind"], "label": job.get("label"),
        "interval_min": int(round(iv)) if iv else None,
        "runs": int(d.get("runs") or 0), "woke": d.get("woke"), "fails": int(d.get("fails") or 0), "seen": d.get("seen"),
        "last_run_at": last.isoformat() if last else None, "last_result": result,
        "next_due_at": due.isoformat() if due else None,
        "state": state, "streak_days": streak(days, today, state),
        "ref": st.get("last_ref"), "note": (why or "")[:120], "updated_at": now.isoformat(),
    }


def unverified(row: dict[str, Any], now: datetime, why: str) -> dict[str, Any]:
    """確認先にアクセスできなかった回の行。🟢🟡だった物は「確かめられていない」＝⚪にし、連続日数も切る。
    ⚫🔴は直ったと確かめられるまでそのまま残す。"""
    out = {**row, "day": now.astimezone(JST).date().isoformat(), "updated_at": now.isoformat()}
    if str(row.get("note") or "").startswith(why):
        return out  # 続けて読めなかった回は、最初の回の書き方のまま
    if row.get("state") in ("green", "yellow", "white"):
        was = MARK.get(row.get("state") or "white", "")
        out.update({"state": "white", "streak_days": 0, "note": f"{why}（確かめられていない・前回は{was}）"[:120]})
    else:
        out["note"] = f"{why}（前回の値）{row.get('note') or ''}"[:120]
    return out


def external_jobs(ext_cfg: list[dict[str, Any]], written_ids: set[str], jobs_state: dict[str, Any], fresh: set[str]) -> list[dict[str, Any]]:
    """外のサービスで動く定時。書き込み口で書かれた事のある定時は日次として見る。書かれていない設定の行は ⚪。
    「ext:banto-朝」のように設定の id と頭がそろった job_id は、室・持ち主を引き継ぎ、設定の行（⚪の置き場）は出さない。"""
    def written(jid: str) -> bool:
        return jid in fresh or (jobs_state.get(jid) or {}).get("last_from") == "writer"

    ids = sorted(j for j in written_ids if j.startswith("ext:") and written(j))
    out = []
    for x in ext_cfg:
        kids = [j for j in ids if j != x["id"] and j.startswith(x["id"] + "-")]
        base = {"kind": "ext", "room": x.get("room"), "owner": x.get("owner"), "events": []}
        for j in kids:
            out.append({**base, "job_id": j, "label": f"{x.get('label') or x['id']}（{j[len(x['id']) + 1:]}）", "plan": Plan(every_min=1440)})
        if x["id"] in ids:
            out.append({**base, "job_id": x["id"], "label": x.get("label"), "plan": Plan(every_min=1440)})
        elif not kids:
            out.append({**base, "job_id": x["id"], "label": x.get("label"), "plan": Plan(), "watch": False,
                        "why": x.get("why") or "外のサービスの中で動く"})
    known = {o["job_id"] for o in out}
    for j in ids:
        if j not in known:  # 設定に無い外の定時（持ち主未定で出す）
            out.append({"kind": "ext", "room": None, "owner": None, "events": [], "job_id": j, "label": j[4:], "plan": Plan(every_min=1440)})
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, int]:
    out = {k: 0 for k in MARK}
    for r in rows:
        out[r["state"]] += 1
    return out


def night_line(rows: list[dict[str, Any]]) -> str:
    """夜の総まとめ用の1行。⚫🔴が無ければ空。"""
    parts = []
    for st in ("black", "red"):
        hit = [r for r in rows if r["state"] == st]
        if hit:
            names = "・".join(str(r.get("label") or r["job_id"])[:30] for r in hit[:3])
            parts.append(f"{MARK[st]}{len(hit)}本（{names}{' ほか' if len(hit) > 3 else ''}）")
    return ("定時の見張り: " + " ".join(parts)) if parts else ""


def ops_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """315 の事前チェックが読む形（status が ok 以外＝異常）。"""
    m = {"black": "stopped", "red": "failed"}
    return [{"id": r["job_id"], "label": f"{r.get('room') or '室未定'} {r.get('label')}", "status": m.get(r["state"], "ok"),
             "why": r.get("note"), "state": r["state"], "last": r.get("last_run_at")} for r in rows]


# ------------------------------------------------------------------ 入口

def state_dir(repo: Path = REPO) -> Path:
    return repo / ".jarvis_state" / "schedule_watch"


def load_json(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_spool(p: Path) -> list[dict[str, Any]]:
    out = []
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def run(cfg: dict[str, Any], *, apply: bool, now: datetime | None = None, repo: Path = REPO,
        collectors: dict[str, Callable[..., list[dict[str, Any]]]] | None = None,
        writer_rows: Callable[[str], list[dict[str, Any]]] | None = None,
        push: Callable[[list[dict[str, Any]], dict[str, Any]], None] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    now = now or datetime.now(UTC)
    sd = state_dir(repo)
    state = load_json(sd / "state.json", {"jobs": {}})
    jobs_state: dict[str, Any] = state.setdefault("jobs", {})
    col = cfg.get("collect") or {}
    prev_at = _iso(state.get("collected_at"))
    resumed = _iso(state.get("resumed_at"))
    if prev_at is None or (now - prev_at).total_seconds() / 60 > float(col.get("resume_gap_min", 90)):
        resumed = now
    errors: dict[str, str] = {}
    gha_at = _iso(state.get("gha_at"))
    # GitHub は呼びすぎない。間の回は予定だけ読み、前回までの記録で判定し直す
    gha_fetch = not (gha_at and (now - gha_at).total_seconds() / 60 < float(col.get("gha_min_interval_min", 55)))
    collectors = collectors if collectors is not None else {
        "orca": lambda: collect_orca(cfg),
        "gha": lambda: collect_gha(cfg, repo, fetch=gha_fetch),
        "launchd": lambda: collect_launchd(cfg, jobs_state, now),
    }
    jobs: list[dict[str, Any]] = []
    _LAST.clear()
    for kind, fn in collectors.items():
        try:
            jobs.extend(fn())
            if kind == "gha" and gha_fetch:
                state["gha_at"] = now.isoformat()
        except Exception as e:  # 1種類の失敗で他を止めない。例外の本文は短く切る
            errors[kind] = f"{type(e).__name__}: {e}"[:120]
    ext_cfg = list(cfg.get("external") or [])

    # 書き込み口の行（Supabase）と Mac の控え
    since = (now.astimezone(JST).date() - timedelta(days=3)).isoformat()
    wrows: list[dict[str, Any]] = []
    try:
        wrows = (writer_rows or fetch_writer_rows)(since)
    except Exception as e:
        errors["writer"] = f"{type(e).__name__}: {e}"[:120]
    spool_p = sd / "heartbeat_spool.jsonl"
    spooled = read_spool(spool_p)
    sp_rows: dict[tuple[str, str], dict[str, Any]] = {}
    for b in spooled:
        try:
            k = (b["job_id"], b["day"])
            sp_rows[k] = hb.merge_beat(sp_rows.get(k) or next((w for w in wrows if (w["job_id"], str(w["day"])) == k), None), b)
        except (KeyError, TypeError, ValueError):
            continue
    wrows = [w for w in wrows if (w["job_id"], str(w["day"])) not in sp_rows] + list(sp_rows.values())
    wby: dict[str, list[dict[str, Any]]] = {}
    for w in wrows:
        wby.setdefault(w["job_id"], []).append(w)

    jobs.extend(external_jobs(ext_cfg, set(wby) | set(jobs_state), jobs_state, set(wby)))

    keep = int(col.get("keep_days", 35))
    rows = []
    seen_ids = set()
    unreadable = {k for k in errors if k in ("orca", "gha", "launchd")}
    for job in jobs:
        st = jobs_state.setdefault(job["job_id"], {})
        st["meta"] = {k: job.get(k) for k in ("kind", "label", "room", "owner")}
        fold(job, st, keep, now)
        if job["kind"] == "gha":
            # GitHub を呼ばない回でも「GitHub にまだ無い」を覚えておく（呼んだ回の結果で付け外しする）
            if gha_fetch:
                st["absent_why"] = job.get("why") if job.get("watch") is False else None
            elif st.get("absent_why"):
                job = {**job, "watch": False, "why": st["absent_why"]}
        if job["job_id"] in wby:
            apply_writer(st, wby[job["job_id"]])
        row = build_row(job, st, now, cfg, resumed)
        if job.get("fetch_failed") and job.get("watch") is not False:
            row = unverified(row, now, "今回は確認先を読めなかった")
        rows.append(row)
        seen_ids.add(job["job_id"])
    # 収集できなかった種類は、前回の行を残すが、確かめられていないので 🟢 には数えない
    for row in state.get("rows") or []:
        if row["job_id"] not in seen_ids and row.get("kind") in unreadable:
            rows.append(unverified(row, now, "収集できず"))
    rows.sort(key=lambda r: (r.get("room") or "999", -RANK[r["state"]], str(r.get("label"))))

    meta = {"collected_at": now.isoformat(), "counts": summarize(rows), "total": len(rows),
            "errors": dict(errors),
            "unassigned": sum(1 for r in rows if not r.get("room")), "night_line": night_line(rows)}
    # 画面用: 室の名前と、日ごとの数（KPI カードの小さな推移。35日分）
    meta["rooms"] = cfg.get("rooms") or {}
    daily = state.setdefault("daily", {})
    daily[now.astimezone(JST).date().isoformat()] = meta["counts"]
    for k in sorted(daily)[:-int(col.get("keep_days", 35))]:
        daily.pop(k)
    meta["daily"] = daily
    meta["oneshot_overdue"] = overdue_oneshots(_LAST["autos"], _LAST.get("ran_ids") or set(), now) if "autos" in _LAST else None
    if apply:
        state.update({"collected_at": now.isoformat(), "resumed_at": resumed.isoformat() if resumed else None, "rows": rows})
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (sd.parent / "schedule_watch.json").write_text(json.dumps(
            {"checked_at": now.astimezone(JST).isoformat(timespec="seconds"), "counts": meta["counts"], "errors": meta["errors"],
             "rows": ops_rows(rows)}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (sd.parent / "schedule_watch_night.txt").write_text(meta["night_line"] + ("\n" if meta["night_line"] else ""), encoding="utf-8")
        try:
            (push or push_supabase)(rows + [w for w in sp_rows.values()], meta)
            if spooled:
                spool_p.unlink(missing_ok=True)
            meta["pushed"] = True
        except Exception as e:
            meta["pushed"] = False
            meta["errors"]["supabase"] = f"{type(e).__name__}: {e}"[:120]
    return rows, meta


def fetch_writer_rows(since_day: str) -> list[dict[str, Any]]:
    hb.load_env()
    return hb.rest("GET", f"{hb.TABLE}?select=job_id,day,runs,fails,seen,last_run_at,last_result,note&source=eq.writer&day=gte.{since_day}") or []


def push_supabase(rows: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    hb.load_env()
    cols = ("job_id", "day", "source", "room", "owner", "kind", "label", "interval_min", "runs", "woke", "fails", "seen",
            "last_run_at", "last_result", "next_due_at", "state", "streak_days", "ref", "note", "updated_at")
    hb.upsert_rows([{c: r.get(c) for c in cols} for r in rows])
    hb.rest("POST", "sync_meta?on_conflict=key",
            {"key": SYNC_KEY, "value": json.dumps(meta, ensure_ascii=False), "updated_at": meta["collected_at"]},
            prefer="resolution=merge-duplicates,return=minimal")


def render(rows: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    c = meta["counts"]
    out = [f"定時の見張り 全{meta['total']}本: " + " ".join(f"{MARK[k]}{c[k]}" for k in ("green", "yellow", "red", "black", "white"))]
    for k, v in meta["errors"].items():
        out.append(f"  収集できず {k}: {v}")
    for r in rows:
        t = _iso(r.get("last_run_at"))
        last = t.astimezone(JST).strftime("%m/%d %H:%M") if t else "—"
        out.append(f"{MARK[r['state']]} {r.get('room') or '---'} {r['job_id']:40} 最終 {last:11} 連続{r.get('streak_days') or 0}日 {r.get('note') or ''}")
    return "\n".join(out)


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    import yaml

    def expand(value: Any) -> Any:
        if isinstance(value, str):
            def replace(match: re.Match[str]) -> str:
                key = match.group(1)
                configured = personal_value(key)
                if not configured:
                    raise ValueError(f"未設定: {key}（config/personal.example.env 参照）")
                return configured
            return re.sub(r"\$\{([A-Z][A-Z0-9_]*)\}", replace, value)
        if isinstance(value, dict):
            return {expand(k): expand(v) for k, v in value.items()}
        if isinstance(value, list):
            return [expand(v) for v in value]
        return value

    return expand(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="集めて判定する")
    r.add_argument("--apply", action="store_true", help="状態ファイルと Supabase へ書く")
    r.add_argument("--quiet", action="store_true", help="一覧を出さず、数だけ")
    sub.add_parser("night-line", help="夜の総まとめ用の1行（⚫🔴が無ければ何も出さない）")
    args = ap.parse_args(argv)
    if args.cmd == "night-line":
        p = REPO / ".jarvis_state" / "schedule_watch_night.txt"
        line = p.read_text(encoding="utf-8").strip() if p.is_file() else ""
        if line:
            print(line)
        return 0
    if os.environ.get("JARVIS_SCHEDULE_WATCH_DISABLE") == "1":
        print("定時の見張り: disabled")
        return 0
    rows, meta = run(load_config(), apply=args.apply)
    text = render(rows, meta)
    print(text.splitlines()[0] if args.quiet else text)
    if args.quiet:
        for k, v in meta["errors"].items():
            print(f"  収集できず {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
