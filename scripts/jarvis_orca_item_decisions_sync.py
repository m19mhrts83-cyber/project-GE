#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orca アイテムの「松野さんの答え」を owner_decisions（判断ログ）へ足す（AI を呼ばない）。

拾うもの: アイテムの活動のうち actor.kind == "owner" の commented
  - ボタン回答（data.answers あり）… ai_proposal = 答えた問い（ボットの comment 本文）
  - 自由記述（data.plain）          … ai_proposal は空（直前の問いを勝手に当てない）
  - 「その他」に文で答えたもの（ラベルに無い答え）も自由記述。自由記述は本文をそのまま final_text と note に残し、
    payload.kind=free_text（ボタンは kind=button・note は空）
  - 見送り（data.skipped だけ）     … action = skip
  - 問いが複数で一部だけ答えた（data.skipped に残りの問いが入る） … action = answer。
    final_text は答えた分だけで、答えていない問いは payload.unanswered（見送りにしない・判断デスクの行も閉じない）
1行 = surface=orca_item・source=owner・target_type=item・target_id=<番号>・final_text=答え。
二重防止: idem_key = orca_item:<番号>:<コメント時刻ms>（既にある行は足さない・既存行は変えない）。

使い方:
  python3 scripts/jarvis_orca_item_decisions_sync.py                    # dry-run（既定）
  python3 scripts/jarvis_orca_item_decisions_sync.py --apply            # 書く（30分おきの launchd）
  python3 scripts/jarvis_orca_item_decisions_sync.py --since 2026-11-26 --apply   # 埋め戻し
  python3 scripts/jarvis_orca_item_decisions_sync.py --mark-free-text [--apply]   # 自由記述の既存行の kind を free_text に（元は kind_v1）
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
    _load_env_file, answer_kind, contract_row, existing_idem_keys, insert_new_rows, supabase_client,
)
import watch_ask_lib  # noqa: E402
import watch_ask_triage  # noqa: E402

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


def _option_labels(asked: dict | None) -> set[str]:
    data = (asked or {}).get("data") or {}
    labels: set[str] = set()
    ask = data.get("ask") or {}
    for q in ask.get("questions") or []:
        for o in q.get("options") or []:
            if isinstance(o, dict) and o.get("label"):
                labels.add(str(o["label"]).strip())
    for d in data.get("decisions") or []:  # 古い形（decisions[].replies[].label）
        for o in (d or {}).get("replies") or []:
            if isinstance(o, dict) and o.get("label"):
                labels.add(str(o["label"]).strip())
    return labels


def is_partial_answer(data: dict) -> bool:
    """data.skipped があっても「問い → 答え」の行があれば、一部の問いには答えている。"""
    skipped = data.get("skipped")
    if not isinstance(skipped, list) or not skipped or not data.get("answers"):
        return False
    unanswered = {str(q).strip() for q in skipped}
    return any(
        "→" in ln and ln.rsplit("→", 1)[0].strip() not in unanswered
        for ln in str(data.get("text") or "").splitlines()
    )


def is_free_text(data: dict, asked: dict | None) -> bool:
    """ボタン（選択肢のラベル）でなく、松野さんが文で書いた答えなら True。

    ボタンの答えは「ラベル」か、複数問なら「問い → ラベル」の行の並びで届く。
    1行でもラベルに無い答えがあれば自由記述（「その他」）とみなす。問いが読めず判定できない時も自由記述。
    """
    if data.get("plain") or not data.get("answers"):
        return True
    if data.get("skipped") and not is_partial_answer(data):
        return False
    labels = _option_labels(asked)
    if not labels:
        return True
    lines = [ln.strip() for ln in str(data.get("text") or "").splitlines() if ln.strip()]
    if not lines:
        return False
    for ln in lines:
        ans = ln.rsplit("→", 1)[-1].strip() if "→" in ln else ln
        if ans not in labels:
            return True
    return False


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
        partial = is_partial_answer(data)
        if data.get("skipped") and not partial:
            action = "skip"
        elif data.get("answers"):
            action = "answer"
        else:
            action = "comment"
        free = is_free_text(data, asked)
        payload: dict[str, Any] = {
            "item_number": number,
            "event_id": e.get("id"),
            "kind": "free_text" if free else "button",
            "item_status": item.get("status"),
        }
        if data.get("answers"):
            payload["answers_event"] = data.get("answers")
        if data.get("decisions"):
            payload["picks"] = data.get("decisions")
        if data.get("askedInConversation"):
            payload["asked_in_conversation"] = True
        if data.get("skipped"):
            payload["unanswered" if partial else "skipped"] = data.get("skipped")
        if action == "answer" and answer_kind(text):
            payload["answer_kind"] = answer_kind(text)
        if data.get("images"):
            payload["images"] = len(data.get("images") or [])
        rows.append(contract_row(
            surface=SURFACE, action=action, source="owner",
            target_type="item", target_id=str(number), employee=bot,
            subject=item.get("title"), ai_proposal=question, final_text=text,
            # 自由記述（「その他」・ボタン以外の文）は理由や次回からの基準が入りやすいので、本文をそのまま note にも残す。
            # ボタンの答えは理由を持たないので空（補作しない）
            note=text if free else None,
            payload=payload, idem_key=f"{SURFACE}:{number}:{at}",
            decided_at=datetime.fromtimestamp(at / 1000, JST).isoformat(),
        ))
    return rows


def show_all(run: Runner, number: int, max_pages: int = 40) -> dict[str, Any]:
    """アイテム1つの活動を全部読む。show は1回に50件までで、続きは nextCursor を --after に渡す。
    最初の50件だけだと、活動の多いアイテムの後半の答えを取りこぼしていた（12/21 アイテム580 の棚卸しで約6%）。"""
    res = run(["bot", "item", "show", str(number)])
    events = list(res.get("events") or [])
    cur = res.get("nextCursor")
    for _ in range(max_pages):
        if not cur:
            break
        more = run(["bot", "item", "show", str(number), "--after", str(cur)])
        events.extend(more.get("events") or [])
        cur = more.get("nextCursor")
    return {**res, "events": events, "nextCursor": None}


def collect(run: Runner, since_ms: int, workers: int = 6) -> tuple[list[dict[str, Any]], int]:
    items = list_item_numbers(run, since_ms)

    def show(n: int):
        return n, show_all(run, n)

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


def close_answered_desk_rows(new_rows: list[dict[str, Any]], asks: dict[str, Any], closer: Any = None) -> list[tuple[str, str, str]]:
    """今回新しく記録した「答え」（action=answer）のアイテムに、判断デスクの行の紐付けがちょうど 1 つあれば「回答済み」にする。
    紐付けは DM を送る時の --triage-id（台帳）。無い・2 つ以上は閉じない。見送り・ただのコメント・問いが残る答えは数えない。
    返り値は (アイテム番号, 結果, 説明) の列（紐付け無しは入れない）。"""
    closer = closer or watch_ask_triage.close_for_candidates
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for r in new_rows:
        if r.get("action") != "answer" or (r.get("payload") or {}).get("unanswered"):
            continue
        n = str(r.get("target_id"))
        if n in seen:
            continue
        seen.add(n)
        res, msg = closer(watch_ask_triage.candidates_for_item(asks, n), via="item", item=n)
        if res != "no_link":
            out.append((n, res, msg))
    return out


def sync(*, since: str | None, apply: bool, run: Runner = orca_json, verbose: bool = False,
         ledger: Any = None, closer: Any = None) -> dict[str, Any]:
    """見張り（jarvis_record_health_watch）からも呼ぶ本体。"""
    state = load_state()
    started = int(time.time() * 1000)
    since_ms = since_ms_for(since, state)
    rows, n_items = collect(run, since_ms)
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("supabase env missing")
    have = existing_idem_keys(sb, [r["payload"]["idem_key"] for r in rows])
    new_rows = [r for r in rows if r["payload"]["idem_key"] not in have]
    res = insert_new_rows(sb, rows, apply=apply)
    if apply and new_rows:
        try:
            asks = (ledger or watch_ask_lib.Ledger()).asks()
            res["desk_closed"] = [x for x in close_answered_desk_rows(new_rows, asks, closer)]
        except Exception as exc:  # noqa: BLE001  判断ログの取り込みは止めない
            res["desk_closed"] = [("-", "error", f"{type(exc).__name__}")]
    res.update({"items_scanned": n_items, "since": datetime.fromtimestamp(since_ms / 1000, JST).isoformat()})
    if verbose:
        res["rows"] = rows
    if apply and not since:
        state["last_run_ms"] = started
        state["last_result"] = {k: v for k, v in res.items() if k != "rows"}
        save_state(state)
    return res


def plan_free_text_marks(computed: list[dict[str, Any]], existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """既存 orca_item 行のうち、いま見分けると自由記述なのに kind が free_text でない物を直す案。
    #931 の埋め戻しは kind を「answers 付き＝button」で付けたため、「その他」の文の答えが button になっている。
    kind を free_text にし、元の値は payload.kind_v1 に残す（2026-12-08 大佐の判断・案A）。
    ほかの列（note など）と payload のほかのキーは変えない。"""
    free_keys = {r["payload"]["idem_key"] for r in computed if r["payload"].get("kind") == "free_text"}
    out = []
    for row in existing:
        pl = row.get("payload") or {}
        if pl.get("kind") == "free_text" or pl.get("idem_key") not in free_keys:
            continue
        new = {**pl, "kind": "free_text"}
        if pl.get("kind") and "kind_v1" not in pl:
            new["kind_v1"] = pl["kind"]
        out.append({"id": row["id"], "payload": new})
    return out


def mark_free_text(*, apply: bool, run: Runner = orca_json) -> dict[str, Any]:
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("supabase env missing")
    computed, n_items = collect(run, since_ms_for(BACKFILL_FROM, {}))
    existing: list[dict[str, Any]] = []
    start = 0
    while True:
        part = (sb.table("owner_decisions").select("id,payload").eq("surface", SURFACE)
                .order("id").range(start, start + 999).execute().data or [])
        existing.extend(part)
        if len(part) < 1000:
            break
        start += 1000
    no_kind = [r for r in existing if (r.get("payload") or {}).get("kind") != "free_text"]
    marks = plan_free_text_marks(computed, existing)
    if apply:
        for m in marks:
            sb.table("owner_decisions").update({"payload": m["payload"]}).eq("id", m["id"]).execute()
    return {"items_scanned": n_items, "rows": len(existing), "no_kind": len(no_kind),
            "free_text": len(marks), "updated": len(marks) if apply else 0}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", default=None, help="YYYY-MM-DD 以降を見る（埋め戻し用。無ければ前回の続き）")
    ap.add_argument("--apply", action="store_true", help="owner_decisions に書く（無ければ dry-run）")
    ap.add_argument("--show", type=int, default=10, help="dry-run で表示する新規行の数")
    ap.add_argument("--mark-free-text", action="store_true",
                    help="既存行のうち自由記述なのに kind が free_text でない物を直す（元の値は kind_v1・ほかの列は変えない）")
    args = ap.parse_args(argv)
    _load_env_file()
    if args.mark_free_text:
        try:
            res = mark_free_text(apply=args.apply)
        except Exception as exc:  # noqa: BLE001
            print(f"free_text の印付け失敗: {exc}", file=sys.stderr)
            return 1
        mode = "apply" if args.apply else "dry-run"
        print(f"[{mode}] orca_item {res['rows']} 行・kind が free_text でない {res['no_kind']}・うち自由記述（直す） {res['free_text']}"
              f"・書いた {res['updated']}（アイテム {res['items_scanned']} 件を見た）")
        return 0
    try:
        res = sync(since=args.since, apply=args.apply, verbose=not args.apply)
    except Exception as exc:  # noqa: BLE001
        print(f"orca_item 取り込み失敗: {exc}", file=sys.stderr)
        return 1
    mode = "apply" if args.apply else "dry-run"
    print(f"[{mode}] {res['since'][:16]} 以降・アイテム {res['items_scanned']} 件を見た・答え {res['candidates']} 件"
          f"・既にある {res['already']}・新規 {res['new']}・書いた {res['inserted']}")
    for n, r, msg in res.get("desk_closed") or []:
        print(f"  アイテム{n} の答え → 判断デスクの行: {msg}")
    if not args.apply:
        for r in (res.get("rows") or [])[-args.show:]:
            print(f"  #{r['target_id']} {str(r.get('decided_at'))[:16]} {r['action']}: {(r.get('final_text') or '')[:50]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
