#!/usr/bin/env python3
"""監査の道具 段2（アイテム855）: Orca と Slack を読んで、段1が読める形のイベントにする。読むだけ。

  python3 scripts/jarvis_audit_collect.py --item 727 --out ~/.jarvis_state/audit/item-727.jsonl

読む物: orca bot item show（出来事）・orca orchestration worker-show（工兵の開始と完了）・orca automations runs・
        アイテムの本文に出てくる Slack スレッドの ts（SLACK_BOT_TOKEN がある時だけ conversations.replies）。
本番 DB は読まない（送信承認の表は段3）。残すのは ID・時刻・役・ハッシュだけで、本文は書き出さない。
読めなかった記録元は source の ok=false（収集停止）にして、空の結果と区別する。
親子（parent_key）の根拠は link_basis に残す: id＝記録の中の ID が一致／time＝時刻の前後からの推定。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_audit_events as au  # noqa: E402

JST = timezone(timedelta(hours=9))
ORCA_BIN = next((p for p in ["/Applications/Orca.app/Contents/Resources/bin/orca"] if Path(p).exists()), "orca")
SLACK_REF = re.compile(r"slack:T[A-Z0-9]+:(C[A-Z0-9]+):(\d{10}\.\d{6})")
SLACK_URL = re.compile(r"slack\.com/archives/(C[A-Z0-9]+)/p(\d{10})(\d{6})")
Runner = Callable[[list[str]], Any]
Slack = Callable[[str, str], "list[dict] | None"]


def orca_json(args: list[str]) -> Any:
    try:
        p = subprocess.run([ORCA_BIN, *args, "--json"], capture_output=True, text=True, timeout=120)
        d = json.loads(p.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    return d.get("result") if isinstance(d, dict) and d.get("ok") else None


def slack_replies(channel: str, ts: str) -> list[dict] | None:
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        return None
    out: list[dict] = []
    cursor = ""
    for _ in range(20):
        q = urllib.parse.urlencode({"channel": channel, "ts": ts, "limit": 200, "cursor": cursor})
        req = urllib.request.Request(f"https://slack.com/api/conversations.replies?{q}", headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
        except (OSError, json.JSONDecodeError):
            return None
        if not d.get("ok"):
            return None
        out += d.get("messages") or []
        cursor = (d.get("response_metadata") or {}).get("next_cursor") or ""
        if not cursor:
            return out
    return None  # 読み切れない時は、途中までを全部と扱わない


def digest(raw: Any) -> str:
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def when(v: Any) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) or re.fullmatch(r"\d{10}(\.\d+)?", str(v)):
        n = float(v)
        d = datetime.fromtimestamp(n / 1000 if n > 1e11 else n, tz=timezone.utc)
    else:
        try:
            d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
        d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return d.astimezone(JST).isoformat(timespec="milliseconds")


def collect(item: int, run: Runner = orca_json, slack: Slack = slack_replies, now: datetime | None = None) -> list[dict]:
    fetched = (now or datetime.now(JST)).astimezone(JST).isoformat(timespec="seconds")
    sources: dict[str, bool] = {}
    events: dict[str, dict] = {}

    def add(key: str, run_id: str, source: str, action: str, at: Any, raw: Any, parent: str | None = None, basis: str | None = None, **kw: Any) -> None:
        occurred = when(at)
        if not occurred:
            sources[source] = False  # 時刻の無い記録は「読めなかった」に数える
            return
        row = {"record": "event", "event_key": key, "id": f"item-{item}/{run_id}", "source": source, "action": action,
               "occurred_at": occurred, "fetched_at": fetched, "source_hash": digest(raw)}
        if parent:
            row.update(parent_key=parent, link_basis=basis)
        row.update({k: v for k, v in kw.items() if v is not None})
        events[key] = row

    first = run(["bot", "item", "show", str(item)])
    sources["orca_item"] = bool(first)
    raw_events: list[dict] = list((first or {}).get("events") or [])
    cur = (first or {}).get("nextCursor")
    for _ in range(100):
        if not cur:
            break
        page = run(["bot", "item", "show", str(item), "--after", cur])
        if page is None:
            sources["orca_item"] = False
            break
        raw_events += page.get("events") or []
        cur = page.get("nextCursor")
    if cur:
        sources["orca_item"] = False

    root = None
    linked: dict[str, str] = {}  # dispatch/automation の参照 → つないだ出来事
    threads: dict[tuple[str, str], str] = {}  # Slack のスレッド → 最初に言及した出来事
    needs_you: list[tuple[str, str, dict]] = []
    for e in raw_events:
        key = f"orca_item:{e.get('id')}"
        data = e.get("data") or {}
        actor = e.get("actor") if isinstance(e.get("actor"), str) else (e.get("actor") or {}).get("kind")
        add(key, "item", "orca_item", f"item_{e.get('kind')}", e.get("at"), e, root, "id" if root else None,
            actor_role=actor if actor in ("owner", "bot") else None, actor_confirmed=False)
        if key not in events:
            continue
        root = root or key
        for ref in data.get("links") or []:
            linked.setdefault(str(ref), key)
        text = json.dumps(data, ensure_ascii=False)
        for c, ts in SLACK_REF.findall(text):
            threads.setdefault((c, ts), key)
        for c, a, b in SLACK_URL.findall(text):
            threads.setdefault((c, f"{a}.{b}"), key)
        if e.get("kind") == "status" and data.get("to") == "needs_you":
            needs_you.append((key, events[key]["occurred_at"], e))

    done_keys: list[tuple[str, str, str]] = []  # (完了時刻, 出来事, dispatch)
    for ln in ((first or {}).get("item") or {}).get("links") or []:
        ref = ln.get("ref")
        if ln.get("kind") == "dispatch" and ref:
            d_id = ln.get("latest") or ref
            ws = run(["orchestration", "worker-show", "--dispatch", d_id, "--full"])
            sources["orca_worker"] = sources.get("orca_worker", True) and bool(ws)
            if not ws:
                continue
            d = ws.get("dispatch") or {}
            parent = linked.get(f"dispatch:{ref}") or root
            start = f"orca_worker:{d_id}:start"
            add(start, d_id, "orca_worker", "dispatch_start", d.get("dispatchedAt"), d, parent, "id")
            if d.get("completedAt"):
                done = f"orca_worker:{d_id}:done"
                add(done, d_id, "orca_worker", "dispatch_done", d.get("completedAt"), d, start, "id", result="done")
                if done in events:
                    done_keys.append((events[done]["occurred_at"], done, d_id))
        elif ln.get("kind") == "automation" and ref:
            res = run(["automations", "runs", "--id", ref, "--limit", "20"])
            sources["orca_automations"] = sources.get("orca_automations", True) and res is not None
            for r in (res or {}).get("runs") or []:
                add(f"orca_automations:{r.get('id')}", str(r.get("id")), "orca_automations", "run", r.get("startedAt"), r,
                    linked.get(f"automation:{ref}") or root, "id", result=r.get("status"))

    # 工兵の完了の後に最初に出た「本人の番」は、時刻の前後からの推定でつなぐ
    done_keys.sort()
    for i, (at, done, d_id) in enumerate(done_keys):
        until = done_keys[i + 1][0] if i + 1 < len(done_keys) else None
        hit = next((k for k, t, _ in needs_you if t >= at and (not until or t < until)), None)
        if hit:
            events[hit].update(parent_key=done, link_basis="time", id=f"item-{item}/{d_id}")

    for (channel, ts), mentioned_by in threads.items():
        msgs = slack(channel, ts)
        sources["slack"] = sources.get("slack", True) and msgs is not None
        top = f"slack:{channel}:{ts}"
        for m in sorted(msgs or [], key=lambda m: float(m.get("ts") or 0)):
            key = f"slack:{channel}:{m.get('ts')}"
            parent = top if key != top else mentioned_by
            add(key, f"slack_{ts}", "slack", "message", m.get("ts"), m, parent, "id",
                actor_role="bot" if m.get("bot_id") else None, actor_confirmed=False)

    rows = [{"record": "source", "source": n, "ok": ok, "read_at": fetched} for n, ok in sorted(sources.items())]
    rows += sorted(events.values(), key=lambda r: (r["occurred_at"], r["event_key"]))
    return [au.check_row(r, i) for i, r in enumerate(rows, 1)]


def trace(rows: list[dict]) -> dict:
    """全部の出来事が、親をたどって最初の出来事（アイテムを作った記録）まで戻れるか。"""
    events = {r["event_key"]: r for r in rows if r["record"] == "event"}
    roots = [k for k, r in events.items() if not r.get("parent_key")]
    lost = []
    for key in events:
        seen, cur = set(), key
        while events.get(cur, {}).get("parent_key") and cur not in seen:
            seen.add(cur)
            cur = events[cur]["parent_key"]
        if cur not in roots:
            lost.append(key)
    return {"events": len(events), "roots": roots, "unresolved": lost,
            "by_time_only": sorted(k for k, r in events.items() if r.get("link_basis") == "time")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="監査の道具 段2（Orca と Slack を読むだけ）")
    ap.add_argument("--item", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    rows = collect(args.item)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    args.out.chmod(0o600)
    t = trace(rows)
    down = [r["source"] for r in rows if r["record"] == "source" and not r["ok"]]
    print(f"出来事 {t['events']}件・根 {len(t['roots'])}件・戻れない {len(t['unresolved'])}件・時刻だけの推定 {len(t['by_time_only'])}件")
    print("記録元: " + ", ".join(f"{r['source']}={'読めた' if r['ok'] else '収集停止'}" for r in rows if r["record"] == "source"))
    return 1 if (down or t["unresolved"]) else 0


if __name__ == "__main__":
    sys.exit(main())
