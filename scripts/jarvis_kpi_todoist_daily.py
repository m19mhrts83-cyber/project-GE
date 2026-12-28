#!/usr/bin/env python3
"""KPI タブ「Todoist の件数」（/kpi・アイテム591）: 残り・新規・処置（完了／削除・誰が閉じたか）・期日切れ・30日動きなしを日ごとに数える。

読むだけ（Todoist API v1 の GET だけ。完了・削除・書き換えはしない）。AI を呼ばない小さな集計（precheck 型）。
朝の Mac 更新（jarvis_morning_mac_refresh.py）で毎日1回回す。新しい有料 API・GHA シークレットは足さない。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_todoist_daily.py            # 表示だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_todoist_daily.py --push     # metrics kpi_todoist_day と sync_meta kpi_todoist_daily へ

数え方（トークン＝松野さんの TODOIST_API_TOKEN_OWNER。全プロジェクトを見られる）:
  残り   … 開いているタスク（サブタスク含む）。今日の値は API の実数。過去の日は「今の実数 − その後の新規 ＋ その後の処置」で
           さかのぼった「その日の終わり」の値（タスクのプロジェクト間の移動は反映されない近似）。朝に見た実数は observed_remaining に残す
           （朝5時台の実数は前の日の終わりの値と同じ物なので、その日の残りとして残すと1日ずれる）。今日の行は途中の値（partial）
  新規   … activity の added（その日に入った数）
  戻し   … uncompleted（完了から開き直した数）。残りの増減＝新規 ＋ 戻し − 処置
  処置   … completed（完了）と deleted（削除）を分ける。誰が閉じたか＝
           owner（松野さん本人の画面・アプリ＝client が Todoist の公式アプリ）／ai_owner（松野さんの権限で動くスクリプトと AI の連携アプリ）／ai_jarvis（Jarvis 分身のトークン）
  期日切れ … 期日が今日（JST）より前の開いているタスク。30日動きなし … updated_at が30日より前（今日の値だけ。過去は取れないので null）
公開リポなので、タスクの題名・説明・人名・物件名・金額は読んでも保存しない（数とプロジェクト名だけ）。読めない時は error に理由を書き、0 と偽らない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
METRIC = "kpi_todoist_day"
SYNC_KEY = "kpi_todoist_daily"
DAYS = 30
STALE_DAYS = 30
API = "https://api.todoist.com/api/v1"
EVENT_TYPES = ("added", "completed", "deleted", "uncompleted")
# 本人の画面・アプリの印（activity の extra_data.client。例「Todoist v12294 (macOS)」）。
# スクリプトや AI の連携アプリは名前が増えていくので、そちらを並べずに公式アプリの側で見分ける
OWNER_CLIENT = re.compile(r"^\s*todoist\b", re.I)

Getter = Callable[[str], Any]


def make_getter(token: str) -> Getter:
    def get(path: str) -> Any:
        req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Todoist HTTP {e.code} {path.split('?')[0]}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Todoist 接続失敗 {type(e.reason).__name__}") from None

    return get


def paginate(get: Getter, path: str, stop: Callable[[list[dict[str, Any]]], bool] | None = None, max_pages: int = 60) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur = None
    for _ in range(max_pages):
        d = get(path + (("&" if "?" in path else "?") + "cursor=" + urllib.parse.quote(cur) if cur else ""))
        page = d.get("results") or []
        out.extend(page)
        cur = d.get("next_cursor")
        if not cur or (stop and stop(page)):
            break
    return out


def jst_day(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(JST).date().isoformat()


def day_list(now: datetime, n: int = DAYS) -> list[str]:
    today = now.astimezone(JST).date()
    return [(today - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def who_closed(ev: dict[str, Any], owner_uid: str) -> str:
    """owner / ai_owner / ai_jarvis。client が無い時だけ owner（画面）扱い。"""
    if str(ev.get("initiator_id") or "") != owner_uid:
        return "ai_jarvis"
    client = str((ev.get("extra_data") or {}).get("client") or "")
    return "owner" if not client.strip() or OWNER_CLIENT.search(client) else "ai_owner"


def fetch_events(get: Getter, since_day: str) -> list[dict[str, Any]]:
    evs: list[dict[str, Any]] = []
    for et in EVENT_TYPES:
        # 新しい順に返る。取りたい最初の日より古い event が出たら止める
        evs.extend(paginate(get, f"/activities?object_type=item&event_type={et}&limit=100",
                            stop=lambda page: bool(page) and jst_day(min(e["event_date"] for e in page)) < since_day))
    return evs


def build(now: datetime, tasks: list[dict[str, Any]], projects: dict[str, str], events: list[dict[str, Any]], owner_uid: str) -> dict[str, Any]:
    days = day_list(now)
    idx = {d: i for i, d in enumerate(days)}
    today = days[-1]
    zero = lambda: {"owner": 0, "ai_owner": 0, "ai_jarvis": 0}  # noqa: E731
    rows = [{"day": d, "added": 0, "completed": zero(), "deleted": zero(), "uncompleted": 0} for d in days]
    after: dict[str, list[dict[str, Any]]] = {}  # 日 → その日の event（さかのぼり用に全期間の後ろ側が要る）
    for e in events:
        d = jst_day(e["event_date"])
        after.setdefault(d, []).append(e)
        i = idx.get(d)
        if i is None:
            continue
        et = e["event_type"]
        if et == "added":
            rows[i]["added"] += 1
        elif et in ("completed", "deleted"):
            rows[i][et][who_closed(e, owner_uid)] += 1
        elif et == "uncompleted":
            rows[i]["uncompleted"] += 1

    def pname(pid: Any) -> str:
        return projects.get(str(pid), "不明")

    cur_by: dict[str, int] = {}
    for t in tasks:
        cur_by[pname(t.get("project_id"))] = cur_by.get(pname(t.get("project_id")), 0) + 1
    total = len(tasks)
    overdue = 0
    stale = 0
    cutoff = now - timedelta(days=STALE_DAYS)
    for t in tasks:
        due = ((t.get("due") or {}).get("date") or "")[:10]
        if due and due < today:
            overdue += 1
        up = t.get("updated_at")
        if up and datetime.fromisoformat(up.replace("Z", "+00:00")) < cutoff:
            stale += 1

    # さかのぼり: その日の終わりの残り＝今の実数 − それより後の新規 ＋ それより後の処置（完了・削除）− それより後の戻し
    run_total = total
    run_by = dict(cur_by)
    for i in range(len(days) - 1, -1, -1):
        d = days[i]
        rows[i]["remaining"] = run_total
        rows[i]["by_project"] = dict(sorted(run_by.items()))
        for e in after.get(d, []):
            sign = {"added": -1, "completed": 1, "deleted": 1, "uncompleted": -1}[e["event_type"]]
            run_total += sign
            p = pname(e.get("parent_project_id"))
            run_by[p] = run_by.get(p, 0) + sign
        run_by = {k: v for k, v in run_by.items() if v}
    for r in rows:
        r["observed"] = r["day"] == today
        r["partial"] = r["day"] == today  # 今日はまだ途中（朝の集計の時点まで）
        r["observed_remaining"] = total if r["day"] == today else None
        r["overdue"] = overdue if r["day"] == today else None
        r["stale30"] = stale if r["day"] == today else None
    return {"generated_at": now.isoformat(timespec="seconds"), "days": [days[0], today], "rows": rows,
            "today": {"remaining": total, "overdue": overdue, "stale30": stale}}


def collect(now: datetime, get: Getter | None = None) -> dict[str, Any]:
    rep: dict[str, Any] = {"generated_at": now.isoformat(timespec="seconds")}
    tok = (os.environ.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    if get is None and not tok:
        rep.update(ok=False, error="TODOIST_API_TOKEN_OWNER 未設定")
        return rep
    try:
        g = get or make_getter(tok)
        owner_uid = str(g("/user").get("id") or "")
        projects = {str(p["id"]): str(p.get("name") or "") for p in paginate(g, "/projects?limit=200")}
        tasks = paginate(g, "/tasks?limit=200")
        events = fetch_events(g, day_list(now)[0])
        rep.update(ok=True, **build(now, tasks, projects, events, owner_uid))
    except Exception as e:
        rep.update(ok=False, error=f"{type(e).__name__}: {e}"[:200])
    return rep


def merge_observed(rep: dict[str, Any], existing: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """過去の日で、前に実数で見た値（observed）があれば observed_remaining・期日切れ・30日動きなしとして残す。
    残り（remaining）はどの過去の日も「その日の終わり」の値にそろえる。流れ（新規・戻し・処置）と一緒に毎回 activity から作り直す。"""
    out = []
    for r in rep["rows"]:
        old = existing.get(r["day"])
        p = {**r, "observed_at": rep["generated_at"]}
        if old and old.get("observed") and not r["observed"]:
            for k in ("overdue", "stale30"):
                p[k] = old.get(k)
            if old.get("observed_remaining") is not None:
                p["observed_remaining"], p["observed_at"] = old["observed_remaining"], old.get("observed_at")
            else:  # 2026-12-29 より前の形: remaining に見た時の実数が入っていて、見た時刻は残っていない
                p["observed_remaining"], p["observed_at"] = old.get("remaining"), None
            p["observed"] = True
        p["backfilled"] = not p["observed"]
        out.append(p)
    return out


def summary_meta(rep: dict[str, Any]) -> dict[str, Any]:
    return {"generated_at": rep["generated_at"], "days": rep.get("days"), "ok": True, "today": rep.get("today")}


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        if not rep.get("ok"):
            prev = sb.table("sync_meta").select("value").eq("key", SYNC_KEY).execute().data
            meta = json.loads(prev[0]["value"]) if prev and prev[0].get("value") else {}
            meta["last_error"] = {"at": rep["generated_at"], "error": rep.get("error")}
        else:
            meta = summary_meta(rep)
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(meta, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        if rep.get("ok"):
            old = sb.table("metrics").select("recorded_at,payload").eq("metric", METRIC).eq("entity", "todoist").gte("recorded_at", rep["days"][0]).limit(100).execute().data or []
            existing = {str(o["recorded_at"])[:10]: (o.get("payload") or {}) for o in old}
            rows = [{"metric": METRIC, "entity": "todoist", "value": p["remaining"], "unit": "件", "recorded_at": p["day"], "payload": p}
                    for p in merge_observed(rep, existing)]
            sb.table("metrics").upsert(rows, on_conflict="metric,entity,recorded_at").execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def brief(rep: dict[str, Any]) -> str:
    if not rep.get("ok"):
        return f"- Todoist: 読めない（{rep.get('error')}）"
    rows = rep["rows"]
    t = rows[-1]
    n = lambda c: sum(c.values())  # noqa: E731
    w = rows[-7:]
    added7 = sum(r["added"] for r in w)
    back7 = sum(r["uncompleted"] for r in w)
    done7 = sum(n(r["completed"]) + n(r["deleted"]) for r in w)
    return (f"- 今日（今まで）: 残り {t['remaining']}・新規 {t['added']}・完了 {n(t['completed'])}・削除 {n(t['deleted'])}"
            f"・期日切れ {t['overdue']}・30日動きなし {t['stale30']}\n"
            f"- 直近7日: 新規 {added7}・戻し {back7}・処置 {done7}（新規＋戻し−処置 {added7 + back7 - done7:+d}）")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true", help="全部を JSON で出す（プロジェクト名と数だけ）")
    args = ap.parse_args(argv)
    rep = collect(datetime.now(JST))
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else brief(rep))
    if args.push:
        print(f"push {push(rep)}")
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
