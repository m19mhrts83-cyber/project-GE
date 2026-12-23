#!/usr/bin/env python3
"""KPI タブ「仕事の流れ」（/kpi）: Orca のアイテムと Todoist の残タスクを週ごとの断面で数え、Supabase に貯める。

AI を呼ばない小さな集計（precheck 型）。Mac で毎日1回回す（Orca の数は Mac でしか取れない）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_work_flow.py            # 表示だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_work_flow.py --push     # metrics kpi_flow_week と sync_meta kpi_work_flow へ

週＝月曜始まり（JST）。各週について:
  イン   … その週に新しく増えた数
  アウト … その週に閉じた数。済み（done／完了）と取りやめ（cancel／Todoist では削除）を分けて持つ
  残数   … 週末時点の未完了（今週は今の数）
Orca: 全ボットのアイテム（orca bot list → bot item list --everyone --all）。作成日・閉じた日から過去の週も埋める。
Todoist: 今の残タスク（/tasks）と完了（/tasks/completed/by_completion_date）から埋める。
  削除（取りやめ）は活動ログ（/activities）にしか無く、今のプランでは直近7日ほどしか読めないため、
  毎日読んだ削除を非公開の state（.jarvis_state/kpi_work_flow_todoist.json・ID と日時だけ）に貯めて数える。
  貯め始める前の週の取りやめは「記録前」（null）。過去の週の残数は今の残り＋その後に済んだ物から逆算し、
  毎日の実測があればそちらを残す（open_method=observed）。
  数える口座は松野さんのトークン（TODOIST_API_TOKEN_OWNER・全プロジェクト）。jarvis_kpi_todoist_daily.py と同じ元にそろえた
  （2026-12-23・アイテム592。それまでは Jarvis 分身のトークンで共有プロジェクトだけを数えていて、残り・期日切れが食い違っていた）。
公開リポなので、題名・タスク名は保存しない（数とボット名だけ）。取れない物は error に理由を書き、0 と偽らない。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
STATE_PATH = REPO / ".jarvis_state" / "kpi_work_flow_todoist.json"
TODOIST_API = "https://api.todoist.com/api/v1"
METRIC = "kpi_flow_week"
SYNC_KEY = "kpi_work_flow"
WEEKS = 9  # 済んだ8週＋今週
ORCA_CLOSED = {"done": "done", "canceled": "canceled"}
KEEP_DAYS = 80


# ---------- 週 ----------

def week_start(dt: datetime) -> date:
    d = dt.astimezone(JST).date()
    return d - timedelta(days=d.weekday())


def week_list(now: datetime, n: int = WEEKS) -> list[date]:
    cur = week_start(now)
    return [cur - timedelta(days=7 * (n - 1 - i)) for i in range(n)]


def _bounds(ws: date, now: datetime) -> tuple[datetime, datetime]:
    start = datetime(ws.year, ws.month, ws.day, tzinfo=JST)
    return start, min(start + timedelta(days=7), now)


def _ms(dt: datetime) -> float:
    return dt.timestamp() * 1000


def _parse(ts: Any) -> datetime | None:
    if not ts:
        return None
    try:
        s = str(ts).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------- Orca ----------

def _orca_counts(items: list[dict[str, Any]], start: datetime, end: datetime) -> dict[str, int]:
    s, e = _ms(start), _ms(end)
    c = {"in": 0, "out_done": 0, "out_canceled": 0, "open_end": 0}
    for it in items:
        created = it.get("createdAt")
        if not isinstance(created, (int, float)):
            continue
        kind = ORCA_CLOSED.get(str(it.get("status")))
        closed = it.get("closedAt") if kind else None
        if not isinstance(closed, (int, float)):
            closed = it.get("updatedAt") if kind else None
        if s <= created < e:
            c["in"] += 1
        if kind and isinstance(closed, (int, float)) and s <= closed < e:
            c["out_done" if kind == "done" else "out_canceled"] += 1
        if created < e and not (kind and isinstance(closed, (int, float)) and closed < e):
            c["open_end"] += 1
    return c


def orca_weeks(items: list[dict[str, Any]], weeks: list[date], now: datetime) -> list[dict[str, Any]]:
    by_bot: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        name = str((it.get("owner") or {}).get("name") or (it.get("assignee") or {}).get("name") or "不明")
        by_bot.setdefault(name, []).append(it)
    first = min((it["createdAt"] for it in items if isinstance(it.get("createdAt"), (int, float))), default=None)
    rows = []
    for ws in weeks:
        start, end = _bounds(ws, now)
        if first is None or _ms(end) <= first:
            continue  # アイテムの仕組みが始まる前の週は出さない（0 と偽らない）
        row = {"week_start": ws.isoformat(), "partial": end < start + timedelta(days=7), "open_method": "reconstructed",
               **_orca_counts(items, start, end)}
        row["by_bot"] = {name: _orca_counts(its, start, end) for name, its in sorted(by_bot.items())}
        rows.append(row)
    if rows:
        rows[-1]["open_method"] = "observed"
    return rows


def _orca(args: list[str]) -> dict[str, Any]:
    import subprocess

    out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=90)
    d = json.loads(out.stdout or "{}")
    if not d.get("ok"):
        raise RuntimeError(str((d.get("error") or {}).get("message") or out.stderr)[:160])
    return d.get("result") or {}


def orca_items(max_pages: int = 20) -> list[dict[str, Any]]:
    """全ボットのアイテム（閉じた物も）。同じ uid は1つにまとめる。"""
    bots = [b.get("name") for b in (_orca(["bot", "list"]).get("bots") or []) if b.get("name")]
    if not bots:
        raise RuntimeError("orca bot list が空")
    seen: dict[str, dict[str, Any]] = {}
    for name in bots:
        cursor = None
        for _ in range(max_pages):
            args = ["bot", "item", "list", "--bot", name, "--everyone", "--all", "--limit", "100"]
            if cursor:
                args += ["--cursor", cursor]
            r = _orca(args)
            for it in r.get("items") or []:
                seen[str(it.get("uid") or f"{name}:{it.get('number')}")] = it
            cursor = r.get("nextCursor")
            if not cursor:
                break
    return list(seen.values())


# ---------- Todoist ----------

def _get(path: str, token: str, params: dict[str, Any]) -> dict[str, Any]:
    url = f"{TODOIST_API}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def _paged(fetch: Callable[[dict[str, Any]], dict[str, Any]], key: str, params: dict[str, Any], max_pages: int = 50) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = None
    for _ in range(max_pages):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        d = fetch(p)
        out += d.get(key) or []
        cursor = d.get("next_cursor")
        if not cursor:
            break
    return out


def todoist_fetch(token: str, weeks: list[date], now: datetime) -> dict[str, Any]:
    active = _paged(lambda p: _get("/tasks", token, p), "results", {"limit": 200})
    completed: list[dict[str, Any]] = []
    since = datetime(weeks[0].year, weeks[0].month, weeks[0].day, tzinfo=JST)
    while since < now:  # 1回の範囲は3か月まで。4週ずつ読む
        until = min(since + timedelta(days=28), now)
        completed += _paged(
            lambda p: _get("/tasks/completed/by_completion_date", token, p),
            "items",
            {"since": since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "until": until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 200},
        )
        since = until
    events: dict[str, list[dict[str, Any]]] = {}
    for ev in ("added", "deleted"):
        events[ev] = _paged(lambda p: _get("/activities", token, p), "results",
                            {"object_type": "item", "event_type": ev, "limit": 100})
    return {
        "active": [{"id": str(t.get("id")), "added_at": t.get("added_at"),
                    "recurring": bool((t.get("due") or {}).get("is_recurring")),
                    "due": str((t.get("due") or {}).get("date") or "")[:10]} for t in active],
        "completed": [{"id": str(t.get("id")), "added_at": t.get("added_at"), "completed_at": t.get("completed_at")}
                      for t in completed],
        "events": {ev: [{"id": str(e.get("id")), "object_id": str(e.get("object_id")), "at": e.get("event_date")}
                        for e in rows] for ev, rows in events.items()},
    }


def load_state(path: Path = STATE_PATH) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def todoist_token(env: dict[str, str] | None = None) -> tuple[str, str]:
    """数える口座をそろえる（アイテム592）。正は松野さんのトークン（全プロジェクトが見える・jarvis_kpi_todoist_daily.py と同じ）。
    無い時だけ Jarvis 分身のトークン（共有プロジェクトだけ見える）で数える。戻り値は (トークン, どの口座か)。"""
    e = os.environ if env is None else env
    owner = (e.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    if owner:
        return owner, "owner"
    return (e.get("TODOIST_API_TOKEN") or "").strip(), "jarvis"


def state_for_account(state: dict[str, Any], account: str) -> dict[str, Any]:
    """貯めた物は、数えた口座が同じ時だけ使う。口座が変わったら貯め直す（別の口座の残数・追加・削除を混ぜない）。
    口座の印が無い古い貯めは Jarvis 分身のトークンで数えた物。"""
    return state if (state.get("account") or "jarvis") == account else {}


def merge_state(state: dict[str, Any], events: dict[str, list[dict[str, Any]]], now: datetime) -> dict[str, Any]:
    """活動ログで読めた追加・削除を貯める（ID と日時だけ）。古い物は KEEP_DAYS で捨てる。"""
    st = {"tracked_from": state.get("tracked_from"), "added": dict(state.get("added") or {}),
          "deleted": dict(state.get("deleted") or {}), "observed_open": dict(state.get("observed_open") or {}),
          "account": state.get("account")}
    if not st["tracked_from"]:
        # 活動ログは直近7日ほど読める。読めた最古の日から数え始める（無ければ今）
        olds = [_parse(e["at"]) for rows in events.values() for e in rows if _parse(e["at"])]
        st["tracked_from"] = (min(olds) if olds else now).astimezone(JST).isoformat(timespec="seconds")
    for kind in ("added", "deleted"):
        for e in events.get(kind) or []:
            st[kind][e["id"]] = {"object_id": e["object_id"], "at": e["at"]}
    cut = now - timedelta(days=KEEP_DAYS)
    for kind in ("added", "deleted"):
        st[kind] = {k: v for k, v in st[kind].items() if (_parse(v.get("at")) or now) >= cut}
    st["observed_open"] = {k: v for k, v in st["observed_open"].items() if k >= (cut.date().isoformat())}
    return st


def todoist_weeks(data: dict[str, Any], state: dict[str, Any], weeks: list[date], now: datetime) -> list[dict[str, Any]]:
    active = data["active"]
    active_ids = {t["id"] for t in active}
    completed = [c for c in data["completed"] if c["id"] not in active_ids]  # 繰り返しの完了は今も残る
    recurring_done = [c for c in data["completed"] if c["id"] in active_ids]
    tracked = _parse(state.get("tracked_from"))
    tracked_week = week_start(tracked) if tracked else None
    if tracked and tracked.astimezone(JST).date() != tracked_week:
        tracked_week = tracked_week + timedelta(days=7)  # 週の途中から貯めた週は数えきれていない
    added_ev = [(v.get("object_id"), _parse(v.get("at"))) for v in (state.get("added") or {}).values()]
    deleted_ev = [_parse(v.get("at")) for v in (state.get("deleted") or {}).values()]
    observed = state.get("observed_open") or {}
    rows = []
    for ws in weeks:
        start, end = _bounds(ws, now)
        in_ids = {t["id"] for t in active + completed if (a := _parse(t.get("added_at"))) and start <= a < end}
        in_ids |= {oid for oid, at in added_ev if oid and at and start <= at < end}
        done = sum(1 for c in completed if (x := _parse(c.get("completed_at"))) and start <= x < end)
        rec = sum(1 for c in recurring_done if (x := _parse(c.get("completed_at"))) and start <= x < end)
        known = tracked_week is not None and ws >= tracked_week
        canceled = sum(1 for at in deleted_ev if at and start <= at < end) if known else None
        recon = sum(
            1 for t in active + completed
            if (a := _parse(t.get("added_at"))) and a < end
            and (t["id"] in active_ids or ((x := _parse(t.get("completed_at"))) and x >= end))
        )
        obs = observed.get(ws.isoformat())
        rows.append({
            "week_start": ws.isoformat(),
            "partial": end < start + timedelta(days=7),
            "in": len(in_ids),
            "out_done": done,
            "out_canceled": canceled,
            "recurring_done": rec,
            "open_end": int(obs["open"]) if obs else recon,
            "open_method": "observed" if obs else "reconstructed",
        })
    return rows


# ---------- まとめ ----------

def collect(now: datetime, sources: set[str], state_path: Path = STATE_PATH, save_state: bool = True) -> dict[str, Any]:
    weeks = week_list(now)
    rep: dict[str, Any] = {"generated_at": now.isoformat(timespec="seconds"), "weeks": [w.isoformat() for w in weeks]}
    if "orca" in sources:
        try:
            items = orca_items()
            rep["orca"] = {"ok": True, "items_seen": len(items), "rows": orca_weeks(items, weeks, now)}
        except Exception as e:  # Orca が動いていない等
            rep["orca"] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
    if "todoist" in sources:
        token, account = todoist_token()
        if not token:
            rep["todoist"] = {"ok": False, "error": "TODOIST_API_TOKEN_OWNER 未設定"}
        else:
            try:
                data = todoist_fetch(token, weeks, now)
                state = merge_state(state_for_account(load_state(state_path), account), data["events"], now)
                state["account"] = account
                state["observed_open"][weeks[-1].isoformat()] = {"open": len(data["active"]), "at": rep["generated_at"]}
                if save_state:
                    state_path.parent.mkdir(parents=True, exist_ok=True)
                    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
                today = now.astimezone(JST).date().isoformat()
                rep["todoist"] = {"ok": True, "active": len(data["active"]), "tracked_from": state["tracked_from"],
                                  # 期日切れ＝期日が今日より前の残タスク（アイテム457）。期日の無い物は数えない
                                  "overdue": sum(1 for t in data["active"] if t.get("due") and t["due"] < today),
                                  "rows": todoist_weeks(data, state, weeks, now)}
            except Exception as e:
                rep["todoist"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}
    return rep


def metric_rows(rep: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for entity in ("orca", "todoist"):
        src = rep.get(entity) or {}
        for r in src.get("rows") or []:
            out.append({"metric": METRIC, "entity": entity, "value": r["open_end"], "unit": "件",
                        "recorded_at": r["week_start"], "payload": {**r, "observed_at": rep["generated_at"]}})
    td = rep.get("todoist") or {}
    if td.get("ok") and isinstance(td.get("overdue"), int):
        out.append({"metric": "kpi_todoist_overdue", "entity": "todoist", "value": td["overdue"], "unit": "件",
                    "recorded_at": rep["generated_at"][:10], "payload": {"observed_at": rep["generated_at"], "active": td.get("active")}})
    return out


def summary_meta(rep: dict[str, Any]) -> dict[str, Any]:
    meta: dict[str, Any] = {"generated_at": rep["generated_at"]}
    for entity in ("orca", "todoist"):
        src = rep.get(entity)
        if src is None:
            continue
        meta[entity] = {k: v for k, v in src.items() if k != "rows"}
    return meta


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        # 読めなかった元は前の値を残す（sync_meta は元ごとに上書き）
        prev = sb.table("sync_meta").select("value").eq("key", SYNC_KEY).execute().data
        meta = json.loads(prev[0]["value"]) if prev and prev[0].get("value") else {}
        meta.update(summary_meta(rep))
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(meta, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        rows = metric_rows(rep)
        if rows:
            sb.table("metrics").upsert(rows, on_conflict="metric,entity,recorded_at").execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def brief(rep: dict[str, Any]) -> str:
    lines = []
    for entity, label in (("orca", "Orca アイテム"), ("todoist", "Todoist")):
        src = rep.get(entity)
        if src is None:
            continue
        if not src.get("ok"):
            lines.append(f"- {label}: 読めない（{src.get('error')}）")
            continue
        for r in src["rows"][-3:]:
            c = "記録前" if r["out_canceled"] is None else r["out_canceled"]
            lines.append(f"- {label} {r['week_start']}{'（途中）' if r['partial'] else ''}: イン {r['in']}・"
                         f"アウト 済 {r['out_done']}／取りやめ {c}・残 {r['open_end']}（{r['open_method']}）")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--source", choices=["all", "orca", "todoist"], default="all")
    ap.add_argument("--json", action="store_true", help="全部を JSON で出す")
    args = ap.parse_args(argv)
    sources = {"orca", "todoist"} if args.source == "all" else {args.source}
    rep = collect(datetime.now(JST), sources)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else brief(rep))
    if args.push:
        print(f"push {push(rep)}")
    return 0 if all((rep.get(s) or {}).get("ok") for s in sources) else 1


if __name__ == "__main__":
    raise SystemExit(main())
