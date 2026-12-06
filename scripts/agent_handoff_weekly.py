#!/usr/bin/env python3
"""4者の交代（代行）の週次振り返り（AI なし・ルールだけ）。

agent_handoffs（試しの行 is_test は除く）を読み、
  - 週ごとの交代の回数（直近8週）
  - 今週の理由の多い順（数字は N にまとめる：「残量18%」と「残量12%」は同じ「残量N%」）
  - 同じ理由の繰り返し（今週3回以上、または2週続けて出た理由）
  - 改善の候補 1〜3行
  - S1（[Grok調査]）取込の到着: 日ごとの曜日・初件・最終件・件数と、
    代行の切り替え時刻の候補（過去4週で一番遅い初件＋30分）。元は kurashift_re_deals の created_at。
    行の無い日は届いた時刻を不明のまま（推測で埋めない）
を作り、sync_meta `agent_handoff_weekly` と metrics（agent_handoffs_weekly）に写す。画面は /agent-handoffs。

  python3 scripts/agent_handoff_weekly.py            # 表示だけ
  python3 scripts/agent_handoff_weekly.py --push     # Supabase へ写す（土曜の 314 週次 runner に相乗り）

起動は launchd/weekly_review_314_runner.sh（土 9:00）。専用のスケジューラは作らない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_handoff_log import load_env  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
SYNC_KEY = "agent_handoff_weekly"
WEEKS = 8
REPEAT_IN_WEEK = 3


def reason_key(reason: str | None) -> str:
    s = (reason or "").strip()
    if not s:
        return "（理由なし）"
    s = re.sub(r"[0-9０-９]+(\.[0-9]+)?", "N", s)
    return re.sub(r"\s+", " ", s)[:60]


def week_label(dt: datetime) -> str:
    y, w, _ = dt.astimezone(JST).isocalendar()
    return f"{y}-W{w:02d}"


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def summarize(rows: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """rows は agent_handoffs の行（kind=handoff・is_test=false に絞ってから渡してよいし、混ぜてもよい）。"""
    handoffs = [r for r in rows if r.get("kind", "handoff") == "handoff" and not r.get("is_test")]
    this_week = week_label(now)
    labels = [week_label(now - timedelta(weeks=i)) for i in range(WEEKS)][::-1]
    prev_week = labels[-2] if len(labels) >= 2 else None

    by_week: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in handoffs:
        by_week[week_label(_parse(r["happened_at"]))].append(r)

    cur = by_week.get(this_week, [])
    reasons = Counter(reason_key(r.get("reason")) for r in cur)
    prev_reasons = Counter(reason_key(r.get("reason")) for r in by_week.get(prev_week or "", []))
    pairs = Counter(f"{r.get('from_agent')}→{r.get('to_agent')}" for r in cur)
    tasks = Counter(r.get("task") or "-" for r in cur)
    failed = [r for r in cur if r.get("result") in ("failed", "partial")]

    repeats = []
    for rk, n in reasons.most_common():
        if n >= REPEAT_IN_WEEK or prev_reasons.get(rk):
            repeats.append({"reason": rk, "this_week": n, "prev_week": prev_reasons.get(rk, 0)})

    suggestions: list[str] = []
    for rp in repeats[:2]:
        who = Counter(r.get("from_agent") for r in cur if reason_key(r.get("reason")) == rp["reason"]).most_common(1)
        name = who[0][0] if who else "?"
        when = "2週続けて" if rp["prev_week"] else f"今週{rp['this_week']}回"
        suggestions.append(f"「{rp['reason']}」で{name}の交代が{when}。{name}の当番・枠の使い方を見直す候補")
    if failed and len(suggestions) < 3:
        t = Counter(r.get("task") or "-" for r in failed).most_common(1)[0][0]
        suggestions.append(f"代わった仕事が{len(failed)}件うまくいかなかった（多いのは {t}）。代わりの手順か代わる者を決め直す候補")
    if not suggestions:
        suggestions.append("交代は0件。今の割り振りのままでよい" if not cur
                           else f"交代{len(cur)}件、繰り返しなし。今の割り振りのままでよい")

    return {
        "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "week": this_week,
        "weeks": [{"week": w, "count": len(by_week.get(w, []))} for w in labels],
        "this_week": {
            "count": len(cur),
            "reasons": [{"reason": k, "count": n} for k, n in reasons.most_common(10)],
            "pairs": [{"pair": k, "count": n} for k, n in pairs.most_common(10)],
            "tasks": [{"task": k, "count": n} for k, n in tasks.most_common(10)],
            "failed": len(failed),
        },
        "repeats": repeats,
        "suggestions": suggestions[:3],
        "note": "ルールだけで集計（AI なし）。改善の候補は案で、決めるのは大佐と松野さん。",
    }


WEEKDAYS = "月火水木金土日"
S1_DAYS = 28
S1_MARGIN_MIN = 30


def s1_arrivals(created_ats: list[str], now: datetime, days: int = S1_DAYS) -> list[dict[str, Any]]:
    """新しい日が先頭。行の無い日も入れ、first/last は None（不明）。"""
    by: dict[str, list[datetime]] = defaultdict(list)
    for s in created_ats:
        try:
            t = _parse(s).astimezone(JST)
        except (ValueError, AttributeError):
            continue
        by[t.date().isoformat()].append(t)
    out = []
    today = now.astimezone(JST).date()
    for i in range(days):
        d = today - timedelta(days=i)
        ts = sorted(by.get(d.isoformat(), []))
        out.append({"date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()], "count": len(ts),
                    "first": ts[0].strftime("%H:%M") if ts else None,
                    "last": ts[-1].strftime("%H:%M") if ts else None})
    return out


def s1_switch_candidate(days: list[dict[str, Any]]) -> dict[str, Any] | None:
    got = [d for d in days if d["first"]]
    if not got:
        return None
    best = max(got, key=lambda d: d["first"])
    h, m = map(int, best["first"].split(":"))
    total = min(h * 60 + m + S1_MARGIN_MIN, 23 * 60 + 59)
    return {"latest_first": best["first"], "latest_date": best["date"],
            "candidate": f"{total // 60:02d}:{total % 60:02d}", "days_with_arrival": len(got), "days": len(days)}


def _rest(path: str, *, method: str = "GET", body: Any = None, prefer: str | None = None) -> Any:
    url = os.environ["JARVIS_SUPABASE_URL"].strip().rstrip("/")
    key = os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"].strip()
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(f"{url}/rest/v1/{path}", method=method, headers=headers,
                                 data=None if body is None else json.dumps(body, ensure_ascii=False).encode())
    with urllib.request.urlopen(req, timeout=30) as res:
        raw = res.read().decode("utf-8")
    return json.loads(raw) if raw else None


def fetch(now: datetime) -> list[dict[str, Any]]:
    since = (now - timedelta(weeks=WEEKS + 1)).astimezone(timezone.utc).isoformat(timespec="seconds")
    q = urllib.parse.urlencode({
        "select": "happened_at,kind,task,from_agent,to_agent,model,reason,result,is_test",
        "kind": "eq.handoff", "is_test": "eq.false", "happened_at": f"gte.{since}",
        "order": "happened_at.desc", "limit": "2000",
    })
    return _rest(f"agent_handoffs?{q}") or []


def fetch_s1(now: datetime) -> list[str]:
    since = (now - timedelta(days=S1_DAYS + 1)).astimezone(timezone.utc).isoformat(timespec="seconds")
    q = urllib.parse.urlencode({"select": "created_at", "title": "like.*[Grok調査]*",
                                "created_at": f"gte.{since}", "order": "created_at.desc", "limit": "2000"})
    return [r["created_at"] for r in (_rest(f"kurashift_re_deals?{q}") or [])]


def push(rep: dict[str, Any]) -> None:
    _rest("sync_meta?on_conflict=key", method="POST", prefer="resolution=merge-duplicates",
          body={"key": SYNC_KEY, "value": json.dumps(rep, ensure_ascii=False), "updated_at": rep["generated_at"]})
    day = datetime.fromisoformat(rep["generated_at"]).astimezone(JST).date().isoformat()
    _rest("metrics?on_conflict=metric,entity,recorded_at", method="POST", prefer="resolution=merge-duplicates",
          body={"metric": "agent_handoffs_weekly", "entity": "all", "value": float(rep["this_week"]["count"]),
                "unit": "count", "recorded_at": day,
                "payload": {"week": rep["week"], "failed": rep["this_week"]["failed"]}})


def render(rep: dict[str, Any]) -> str:
    tw = rep["this_week"]
    lines = [f"交代の振り返り {rep['week']}：{tw['count']}件（うまくいかなかった {tw['failed']}件）"]
    for r in tw["reasons"][:3]:
        lines.append(f"- 理由 {r['reason']}：{r['count']}件")
    lines += [f"→ {s}" for s in rep["suggestions"]]
    s1 = rep.get("s1_arrival") or {}
    c = s1.get("candidate")
    if s1.get("error"):
        lines.append("S1 取込の到着: 読めなかった（不明）")
    elif c:
        lines.append(f"S1 取込の切り替え時刻の候補 {c['candidate']}（過去4週で一番遅い初件 {c['latest_first']}・{c['latest_date']} ＋30分）")
    else:
        lines.append("S1 取込: 過去4週に届いた日が無い（候補なし）")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    load_env()
    if not (os.environ.get("JARVIS_SUPABASE_URL") and os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")):
        print("# skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    try:
        rep = summarize(fetch(now), now)
        try:
            days = s1_arrivals(fetch_s1(now), now)
            rep["s1_arrival"] = {"days": days, "candidate": s1_switch_candidate(days),
                                 "source": "kurashift_re_deals.created_at（[Grok調査]）"}
        except Exception as e:  # noqa: BLE001 — 読めない時は不明と残す
            rep["s1_arrival"] = {"error": f"{type(e).__name__}"}
        if args.push:
            push(rep)
    except Exception as e:  # noqa: BLE001
        print(f"# agent_handoff_weekly failed: {type(e).__name__}: {e}"[:300], file=sys.stderr)
        return 1
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
