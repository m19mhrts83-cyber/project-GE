#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orca アイテムの「松野さんの答え」を owner_decisions（判断ログ）へ足す（AI を呼ばない）。

拾うもの: アイテムの活動のうち actor.kind == "owner" の commented
  - ボタン回答（data.answers あり）… ai_proposal = 答えた問い（ボットの comment 本文）
  - 自由記述（data.plain）          … ai_proposal は空（直前の問いを勝手に当てない）
  - 見送り（data.skipped）          … action = skip
1行 = surface=orca_item・source=owner・target_type=item・target_id=<番号>・final_text=答え。
二重防止: idem_key = orca_item:<番号>:<コメント時刻ms>（既にある行は足さない・既存行は変えない）。

使い方:
  python3 scripts/jarvis_orca_item_decisions_sync.py                    # dry-run（既定）
  python3 scripts/jarvis_orca_item_decisions_sync.py --apply            # 書く（30分おきの launchd）
  python3 scripts/jarvis_orca_item_decisions_sync.py --since 2026-11-26 --apply   # 埋め戻し
状態: ~/.local/share/jarvis/orca-item-decisions/state.json（最後に見た時刻だけ。秘密は置かない）
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_owner_decision_log import (  # noqa: E402
    _load_env_file, contract_row, insert_new_rows, supabase_client,
)

JST = timezone(timedelta(hours=9))
SURFACE = "orca_item"
STATE_PATH = Path.home() / ".local/share/jarvis/orca-item-decisions/state.json"
BACKFILL_FROM = "2026-11-26"
OVERLAP_MS = 2 * 3600 * 1000  # 前回より2時間さかのぼって見る（取りこぼし防止。二重は idem_key で防ぐ）

Runner = Callable[[list[str]], Any]


def orca_json(args: list[str]) -> Any:
    out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=60)
    try:
        body = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        raise RuntimeError(f"orca {' '.join(args[:3])}: JSON でない出力") from None
    if not body.get("ok"):
        msg = (body.get("error") or {}).get("message") or out.stderr.strip()[:200]
        raise RuntimeError(f"orca {' '.join(args[:3])}: {msg}")
    return body["result"]


def list_item_numbers(run: Runner, since_ms: int) -> dict[int, dict]:
    """全ボットの全アイテムから、since_ms 以降に動いたものを集める（新しい順に並ぶのでそこで止める）。"""
    items: dict[int, dict] = {}
    for bot in run(["bot", "list"])["bots"]:
        cursor = None
        while True:
            args = ["bot", "item", "list", "--bot", bot["name"], "--everyone", "--all", "--limit", "100"]
            if cursor:
                args += ["--cursor", cursor]
            page = run(args)
            stop = False
            for it in page.get("items") or []:
                if int(it.get("lastActivityAt") or it.get("updatedAt") or 0) < since_ms:
                    stop = True
                    continue
                items.setdefault(int(it["number"]), it)
            cursor = page.get("nextCursor")
            if stop or not cursor:
                break
    return items


def owner_answer_rows(item: dict, events: list[dict], since_ms: int) -> list[dict[str, Any]]:
    """1アイテムの活動から、松野さんの答えを owner_decisions の行にする。"""
    by_id = {e.get("id"): e for e in events}
    number = int(item["number"])
    bot = ((item.get("owner") or {}).get("name")) or None
    rows = []
    for e in events:
        if e.get("kind") != "commented" or (e.get("actor") or {}).get("kind") != "owner":
            continue
        at = int(e.get("at") or 0)
        if at < since_ms:
            continue
        data = e.get("data") or {}
        text = (data.get("text") or "").strip()
        if not text:
            continue
        asked = by_id.get(data.get("answers")) if data.get("answers") else None
        question = ((asked or {}).get("data") or {}).get("text") if asked else None
        if data.get("skipped"):
            action = "skip"
        elif data.get("answers"):
            action = "answer"
        else:
            action = "comment"
        payload: dict[str, Any] = {
            "item_number": number,
            "event_id": e.get("id"),
            "kind": "button" if data.get("answers") and not data.get("plain") else "free_text",
            "item_status": item.get("status"),
        }
        if data.get("answers"):
            payload["answers_event"] = data.get("answers")
        if data.get("decisions"):
            payload["picks"] = data.get("decisions")
        if data.get("askedInConversation"):
            payload["asked_in_conversation"] = True
        if data.get("skipped"):
            payload["skipped"] = data.get("skipped")
        if data.get("images"):
            payload["images"] = len(data.get("images") or [])
        rows.append(contract_row(
            surface=SURFACE, action=action, source="owner",
            target_type="item", target_id=str(number), employee=bot,
            subject=item.get("title"), ai_proposal=question, final_text=text,
            note=None,  # 理由は補作しない
            payload=payload, idem_key=f"{SURFACE}:{number}:{at}",
            decided_at=datetime.fromtimestamp(at / 1000, JST).isoformat(),
        ))
    return rows


def collect(run: Runner, since_ms: int, workers: int = 6) -> tuple[list[dict[str, Any]], int]:
    items = list_item_numbers(run, since_ms)

    def show(n: int):
        return n, run(["bot", "item", "show", str(n)])

    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max(1, workers)) as ex:
        for n, res in ex.map(show, sorted(items)):
            rows.extend(owner_answer_rows(res.get("item") or items[n], res.get("events") or [], since_ms))
    rows.sort(key=lambda r: r.get("decided_at") or "")
    return rows, len(items)


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_PATH)


def since_ms_for(arg_since: str | None, state: dict) -> int:
    if arg_since:
        d = date.fromisoformat(arg_since)
        return int(datetime(d.year, d.month, d.day, tzinfo=JST).timestamp() * 1000)
    last = int(state.get("last_run_ms") or 0)
    if last:
        return last - OVERLAP_MS
    d = date.fromisoformat(BACKFILL_FROM)
    return int(datetime(d.year, d.month, d.day, tzinfo=JST).timestamp() * 1000)


def sync(*, since: str | None, apply: bool, run: Runner = orca_json, verbose: bool = False) -> dict[str, Any]:
    """見張り（jarvis_record_health_watch）からも呼ぶ本体。"""
    state = load_state()
    started = int(time.time() * 1000)
    since_ms = since_ms_for(since, state)
    rows, n_items = collect(run, since_ms)
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("supabase env missing")
    res = insert_new_rows(sb, rows, apply=apply)
    res.update({"items_scanned": n_items, "since": datetime.fromtimestamp(since_ms / 1000, JST).isoformat()})
    if verbose:
        res["rows"] = rows
    if apply and not since:
        state["last_run_ms"] = started
        state["last_result"] = {k: v for k, v in res.items() if k != "rows"}
        save_state(state)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", default=None, help="YYYY-MM-DD 以降を見る（埋め戻し用。無ければ前回の続き）")
    ap.add_argument("--apply", action="store_true", help="owner_decisions に書く（無ければ dry-run）")
    ap.add_argument("--show", type=int, default=10, help="dry-run で表示する新規行の数")
    args = ap.parse_args(argv)
    _load_env_file()
    try:
        res = sync(since=args.since, apply=args.apply, verbose=not args.apply)
    except Exception as exc:  # noqa: BLE001
        print(f"orca_item 取り込み失敗: {exc}", file=sys.stderr)
        return 1
    mode = "apply" if args.apply else "dry-run"
    print(f"[{mode}] {res['since'][:16]} 以降・アイテム {res['items_scanned']} 件を見た・答え {res['candidates']} 件"
          f"・既にある {res['already']}・新規 {res['new']}・書いた {res['inserted']}")
    if not args.apply:
        for r in (res.get("rows") or [])[-args.show:]:
            print(f"  #{r['target_id']} {str(r.get('decided_at'))[:16]} {r['action']}: {(r.get('final_text') or '')[:50]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
