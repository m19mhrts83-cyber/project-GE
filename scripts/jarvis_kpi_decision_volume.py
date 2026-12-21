#!/usr/bin/env python3
"""KPI タブ「判断の量」（/kpi・アイテム580）: Orca アイテムでボットが松野さんに聞いた数・答えた数・待ち・おすすめ通りの率を日ごとに数える。

AI を呼ばない小さな集計（precheck 型）。Orca の数は Mac でしか取れないので、朝の Mac 更新（jarvis_morning_mac_refresh.py）で毎日1回回す。
手で書く台帳は増やさない。元は Orca アイテムの活動（ボットの問い＝data.ask、松野さんの答え＝data.answers）だけ。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_decision_volume.py            # 表示だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_decision_volume.py --push     # metrics kpi_decision_ask_day と sync_meta kpi_decision_volume へ

数え方（1つの問い＝ボタン付きの ask 1回。中に質問が複数あってもアイテムの「聞いた」は1回）:
  聞いた       … その日にボットが出した ask
  答えた       … その日に松野さんが答えた ask（ボタン・「その他」の文・見送りを含む）。答えるまでの時間は ask から答えまで
                 答えの紐付け（data.answers）が無い時は、次の ask より前の松野さんのコメントを答えとみなす
  置き換わった … 答える前に同じアイテムで次の ask が出た（待ちにも答えにも数えない）
  待ち（今）   … 今 Needs you のアイテム数。一番古い待ちの日数はそのアイテムの答えていない ask（無ければ最後に動いた時）から
おすすめ通りの率（30日）: ask の質問ごと。recommended がある質問に、ボタン（picks か選択肢のラベル）で答えた物だけを分母にする。
  「その他」の文・見送り・おすすめ無しは分母に入れない（率を作らない）。ボット別と問いの種類別（文言の決まった型だけ・下の KIND_RULES）。
公開リポなので、題名・問いの文・答えの文は保存しない（数とボット名と種類の名前だけ）。読めない時は error に理由を書き、0 と偽らない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
METRIC = "kpi_decision_ask_day"
SYNC_KEY = "kpi_decision_volume"
DAYS = 30
CLOSED = {"done", "canceled"}
DAY_MS = 86_400_000

Runner = Callable[[list[str]], dict[str, Any]]

# 問いの種類（任せる候補を出す単位）。文言の型だけで分ける。どれにも当たらなければ「その他」。上から順に当てる
KIND_RULES: list[tuple[str, str]] = [
    ("本番に上げる", r"本番|運用へ|定時を有効|試運転"),
    ("マージ・PR", r"マージ|merge|PR\s*#?\d|プルリク"),
    ("お金・契約", r"支払|振込|購入|契約|課金|申込|予算"),
    ("送る・返す", r"送信|送り|送って|投稿|返信|メール|返しますか|渡し"),
    ("消す・止める・閉じる", r"close|閉じ|クローズ|片付け|消し|消す|削除|止め|解除|アーカイブ|外し|外す"),
    ("作る・足す", r"作りますか|作って|作る|足し|足す|追加|新しく|移し|移す|入れ"),
    ("済んだかの確認", r"できましたか|済みましたか|ありますか|済みですか|終わりましたか|せましたか"),
    ("いつやるか", r"いつ"),
    ("この形でよいか", r"でよいですか|でいいですか|てよいですか|このまま|この形|この見た目"),
    ("進め方・次の手", r"進め|次に|次は|どちら|どれ|どの|どう|順番|優先"),
]


def ask_kind(prompt: str) -> str:
    for name, pat in KIND_RULES:
        if re.search(pat, prompt or "", re.I):
            return name
    return "その他"


# ---------- Orca ----------

def orca_json(args: list[str]) -> dict[str, Any]:
    out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=90)
    try:
        d = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        raise RuntimeError(f"orca {' '.join(args[:3])}: JSON でない出力") from None
    if not d.get("ok"):
        raise RuntimeError(str((d.get("error") or {}).get("message") or out.stderr)[:160])
    return d.get("result") or {}


def list_items(run: Runner, since_ms: int, max_pages: int = 20) -> dict[int, dict[str, Any]]:
    """全ボットのアイテムのうち、since_ms 以降に動いた物と、閉じていない物（古い待ちを落とさない）。"""
    bots = [b.get("name") for b in (run(["bot", "list"]).get("bots") or []) if b.get("name")]
    if not bots:
        raise RuntimeError("orca bot list が空")
    items: dict[int, dict[str, Any]] = {}
    for name in bots:
        cursor = None
        for _ in range(max_pages):
            args = ["bot", "item", "list", "--bot", name, "--everyone", "--all", "--limit", "100"]
            if cursor:
                args += ["--cursor", cursor]
            r = run(args)
            for it in r.get("items") or []:
                last = int(it.get("lastActivityAt") or it.get("updatedAt") or 0)
                if last >= since_ms or it.get("status") not in CLOSED:
                    items.setdefault(int(it["number"]), it)
            cursor = r.get("nextCursor")
            if not cursor:
                break
    return items


def item_events(run: Runner, number: int, max_pages: int = 40) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """1アイテムの活動を全部（show は1回50件まで。nextCursor を --after に渡して続きを読む）。"""
    r = run(["bot", "item", "show", str(number)])
    item = r.get("item") or {}
    events = list(r.get("events") or [])
    cur = r.get("nextCursor")
    for _ in range(max_pages):
        if not cur:
            break
        r = run(["bot", "item", "show", str(number), "--after", str(cur)])
        events.extend(r.get("events") or [])
        cur = r.get("nextCursor")
    return item, events


# ---------- 問いと答え ----------

def _is_ask(e: dict[str, Any]) -> bool:
    return e.get("kind") == "commented" and (e.get("actor") or {}).get("kind") == "bot" and bool((e.get("data") or {}).get("ask"))


def _is_owner_comment(e: dict[str, Any]) -> bool:
    return e.get("kind") == "commented" and (e.get("actor") or {}).get("kind") == "owner"


def _picks(answer: dict[str, Any], questions: list[dict[str, Any]]) -> list[int | None]:
    """質問ごとに選んだ選択肢の番号。ボタン以外（文・見送り・読めない）は None。"""
    d = answer.get("data") or {}
    n = len(questions)
    if d.get("skipped") or d.get("plain"):
        return [None] * n
    decs = d.get("decisions")
    if isinstance(decs, list) and len(decs) == n:
        out: list[int | None] = []
        for x in decs:
            p = (x or {}).get("picks") if isinstance(x, dict) else None
            out.append(p[0] if isinstance(p, list) and len(p) == 1 and isinstance(p[0], int) else None)
        return out
    text = str(d.get("text") or "").strip()
    labels = [[str((o or {}).get("label") or "").strip() for o in (q.get("options") or [])] for q in questions]
    if n == 1:
        return [labels[0].index(text) if text in labels[0] else None]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    out = [None] * n
    for i, q in enumerate(questions):
        prompt = str(q.get("prompt") or "").strip()
        for ln in lines:
            if "→" not in ln:
                continue
            left, ans = (s.strip() for s in ln.rsplit("→", 1))
            left = re.sub(r"^\d+\.\s*", "", left)
            if left == prompt and ans in labels[i]:
                out[i] = labels[i].index(ans)
    return out


def item_asks(item: dict[str, Any], events: list[dict[str, Any]], now_ms: int) -> list[dict[str, Any]]:
    """1アイテムの ask ごとに、出した時刻・答え・おすすめ通りかを返す（文は持たない）。"""
    events = sorted(events, key=lambda e: int(e.get("at") or 0))
    by_answers: dict[str, dict[str, Any]] = {}
    for e in events:
        if _is_owner_comment(e) and (e.get("data") or {}).get("answers"):
            by_answers.setdefault(str(e["data"]["answers"]), e)
    bot = ((item.get("owner") or {}).get("name")) or "?"
    closed = item.get("status") in CLOSED
    asks_idx = [i for i, e in enumerate(events) if _is_ask(e)]
    out = []
    for k, i in enumerate(asks_idx):
        e = events[i]
        at = int(e.get("at") or 0)
        questions = [q for q in ((e.get("data") or {}).get("ask") or {}).get("questions") or [] if isinstance(q, dict)]
        nxt = asks_idx[k + 1] if k + 1 < len(asks_idx) else len(events)
        ans = by_answers.get(str(e.get("id")))
        if ans is None:  # 紐付けの無い答え: 次の ask より前の松野さんのコメント
            ans = next((x for x in events[i + 1:nxt] if _is_owner_comment(x) and not (x.get("data") or {}).get("answers")), None)
        if ans is not None:
            state = "answered"
        elif k + 1 < len(asks_idx):
            state = "superseded"
        elif closed:
            state = "closed"
        else:
            state = "pending"
        picks = _picks(ans, questions) if ans is not None else [None] * len(questions)
        qs = []
        for q, p in zip(questions, picks):
            rec = q.get("recommended")
            qs.append({
                "kind": ask_kind(str(q.get("prompt") or "")),
                "rec": rec if isinstance(rec, int) else None,
                "pick": p,
            })
        ad = (ans or {}).get("data") or {}
        out.append({
            "item": int(item.get("number") or 0),
            "bot": bot,
            "at": at,
            "state": state,
            "answered_at": int(ans.get("at") or 0) if ans else None,
            "answer_kind": None if ans is None else ("skip" if ad.get("skipped") else ("button" if any(p is not None for p in picks) else "text")),
            "questions": qs,
        })
    return out


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, JST).date().isoformat()


def day_list(now: datetime, n: int = DAYS) -> list[str]:
    today = now.astimezone(JST).date()
    return [(today - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def daily_rows(asks: list[dict[str, Any]], days: list[str]) -> list[dict[str, Any]]:
    idx = {d: i for i, d in enumerate(days)}
    rows = [{"day": d, "asked": 0, "questions": 0, "answered": 0, "answered_button": 0, "answered_text": 0, "skipped": 0,
             "superseded": 0, "latency_h": [], "rec_n": 0, "rec_hit": 0} for d in days]
    for a in asks:
        i = idx.get(_day(a["at"]))
        if i is not None:
            rows[i]["asked"] += 1
            rows[i]["questions"] += len(a["questions"])
            if a["state"] == "superseded":
                rows[i]["superseded"] += 1
        if a["state"] == "answered" and a["answered_at"]:
            j = idx.get(_day(a["answered_at"]))
            if j is None:
                continue
            r = rows[j]
            r["answered"] += 1
            r[{"button": "answered_button", "text": "answered_text", "skip": "skipped"}[a["answer_kind"]]] += 1
            r["latency_h"].append(max(0.0, (a["answered_at"] - a["at"]) / 3_600_000))
            for q in a["questions"]:
                if q["rec"] is not None and q["pick"] is not None:
                    r["rec_n"] += 1
                    r["rec_hit"] += int(q["pick"] == q["rec"])
    for r in rows:
        lat = sorted(round(x, 1) for x in r["latency_h"])
        r["latency_h"] = lat  # 7日の中央値を画面で正しく出すため、時間の数だけ残す（文は持たない）
        r["latency_median_h"] = round(median(lat), 1) if lat else None
    return rows


def rec_groups(asks: list[dict[str, Any]], since_ms: int) -> dict[str, list[dict[str, Any]]]:
    """おすすめ通りに選ばれた率（ボット別・種類別）。答えた日が since_ms 以降の物だけ。"""
    groups: dict[str, dict[str, dict[str, int]]] = {"bot": {}, "kind": {}}
    for a in asks:
        if a["state"] != "answered" or not a["answered_at"] or a["answered_at"] < since_ms:
            continue
        for q in a["questions"]:
            if q["rec"] is None or q["pick"] is None:
                continue
            for g, key in (("bot", a["bot"]), ("kind", q["kind"])):
                s = groups[g].setdefault(key, {"n": 0, "hit": 0})
                s["n"] += 1
                s["hit"] += int(q["pick"] == q["rec"])
    return {g: sorted(({"key": k, **v} for k, v in m.items()), key=lambda x: (-x["n"], x["key"])) for g, m in groups.items()}


def pending_now(items: dict[int, dict[str, Any]], asks: list[dict[str, Any]], now_ms: int) -> dict[str, Any]:
    """今の待ち＝Needs you のアイテム。待ちの起点はそのアイテムの答えていない最後の ask（無ければ最後に動いた時）。"""
    last_pending: dict[int, int] = {}
    for a in asks:
        if a["state"] == "pending":
            last_pending[a["item"]] = max(last_pending.get(a["item"], 0), a["at"])
    days = []
    for n, it in items.items():
        if it.get("status") != "needs_you":
            continue
        start = last_pending.get(n) or int(it.get("lastActivityAt") or it.get("updatedAt") or it.get("createdAt") or now_ms)
        days.append(round(max(0.0, (now_ms - start) / DAY_MS), 1))
    days.sort()
    return {"n": len(days), "oldest_days": days[-1] if days else None, "over3": sum(1 for d in days if d > 3),
            "pending_asks": sum(1 for a in asks if a["state"] == "pending")}


def collect(now: datetime, run: Runner = orca_json, workers: int = 6) -> dict[str, Any]:
    days = day_list(now)
    now_ms = int(now.timestamp() * 1000)
    since_ms = int(datetime.fromisoformat(f"{days[0]}T00:00:00+09:00").timestamp() * 1000)
    rep: dict[str, Any] = {"generated_at": now.isoformat(timespec="seconds"), "days": [days[0], days[-1]]}
    try:
        items = list_items(run, since_ms)
        with ThreadPoolExecutor(max(1, workers)) as ex:
            shown = list(ex.map(lambda n: item_events(run, n), sorted(items)))
        asks: list[dict[str, Any]] = []
        for (item, events), n in zip(shown, sorted(items)):
            asks.extend(item_asks(item or items[n], events, now_ms))
        rep["orca"] = {
            "ok": True,
            "items_seen": len(items),
            "asks_seen": len(asks),
            "rows": daily_rows(asks, days),
            "pending": pending_now(items, asks, now_ms),
            "rec30": rec_groups(asks, since_ms),
        }
    except Exception as e:  # Orca が動いていない等
        rep["orca"] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
    return rep


# ---------- 送る ----------

def metric_rows(rep: dict[str, Any]) -> list[dict[str, Any]]:
    src = rep.get("orca") or {}
    return [{"metric": METRIC, "entity": "orca", "value": r["asked"], "unit": "件", "recorded_at": r["day"],
             "payload": {**r, "observed_at": rep["generated_at"]}} for r in src.get("rows") or []]


def summary_meta(rep: dict[str, Any]) -> dict[str, Any]:
    src = rep.get("orca") or {}
    return {"generated_at": rep["generated_at"], "days": rep.get("days"),
            "orca": {k: v for k, v in src.items() if k != "rows"}}


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        if not (rep.get("orca") or {}).get("ok"):
            # 読めなかった日は前の集計を残し、読めなかったことだけ書く
            prev = sb.table("sync_meta").select("value").eq("key", SYNC_KEY).execute().data
            meta = json.loads(prev[0]["value"]) if prev and prev[0].get("value") else {}
            meta["last_error"] = {"at": rep["generated_at"], "error": (rep.get("orca") or {}).get("error")}
        else:
            meta = summary_meta(rep)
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
    src = rep.get("orca") or {}
    if not src.get("ok"):
        return f"- Orca: 読めない（{src.get('error')}）"
    rows = src["rows"][-7:]
    s = lambda k: sum(r[k] for r in rows)  # noqa: E731
    lat = [x for r in rows for x in r["latency_h"]]
    p = src["pending"]
    lines = [
        f"- 直近7日: 聞いた {s('asked')}・答えた {s('answered')}（ボタン {s('answered_button')}・文 {s('answered_text')}・見送り {s('skipped')}）"
        f"・置き換わり {s('superseded')}・答えるまで（中央値）{round(median(lat), 1) if lat else '—'}時間",
        f"- 今の待ち: Needs you {p['n']}件・一番古い {p['oldest_days']}日・3日超 {p['over3']}件",
    ]
    for g, label in (("kind", "種類"), ("bot", "ボット")):
        top = [x for x in src["rec30"][g] if x["n"] >= 5][:5]
        lines.append(f"- おすすめ通り（30日・{label}）: " + "、".join(f"{x['key']} {x['hit']}/{x['n']}" for x in top))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true", help="全部を JSON で出す")
    args = ap.parse_args(argv)
    rep = collect(datetime.now(JST))
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else brief(rep))
    if args.push:
        print(f"push {push(rep)}")
    return 0 if (rep.get("orca") or {}).get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
