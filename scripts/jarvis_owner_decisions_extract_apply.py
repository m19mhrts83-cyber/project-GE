#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日次の判断まとめ（AI 1回）の結果を確かめて owner_decisions に足す（この道具は AI を呼ばない）。

流れ（docs/AIエージェントチーム/70_松野さんの発言から判断を拾う_20261208.md）:
  1. jarvis_owner_utterances_collect.py が前日の松野さんの発言を YYYY-MM-DD.json に集める
  2. Orca の定時実行（Sonnet・1回）がそれを読み、判断らしい物を YYYY-MM-DD.extract.json に書く
  3. この道具が中身を確かめて足す。迷う物（candidates）と、確かめに通らない物は入れずに候補一覧へ

確かめ（どれか1つでも外れたら入れない）:
  - uid がその日の発言にある
  - quote が発言の本文の連続した一部（空白の違いだけ許す）＝本人の言葉そのまま
  - kind が decision / approval / rejection / correction / standing_rule のどれか
  - reason_quote は本文の一部の時だけ note に入れる（無い・合わない時は空。補作しない）
  - ai_proposal はスレッドの親（ボットの投稿）の一部の時だけ入れる
足す行: surface = slack（Slack）／orca_chat（Orca のボットのチャット）、source=owner、final_text=quote、
  payload.extracted=true・link・where・utterance_uid、二重防止キー extract:<uid>:<quote の sha1 頭10字>

使い方:
  python3 scripts/jarvis_owner_decisions_extract_apply.py --date 2026-12-07            # dry-run
  python3 scripts/jarvis_owner_decisions_extract_apply.py --date 2026-12-07 --apply
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_owner_decision_log import (  # noqa: E402
    _load_env_file, contract_row, insert_new_rows, supabase_client,
)

JST = timezone(timedelta(hours=9))
OUT_DIR = Path.home() / ".local/share/jarvis/owner-utterances"
KINDS = {"decision", "approval", "rejection", "correction", "standing_rule"}
KIND_JA = {"decision": "決定", "approval": "了承", "rejection": "却下", "correction": "訂正", "standing_rule": "次回からの基準"}


def _squash(t: str) -> str:
    return re.sub(r"\s+", "", t or "")


def is_verbatim(part: str | None, whole: str | None) -> bool:
    p = _squash(part or "")
    return bool(p) and p in _squash(whole or "")


def check_item(it: dict, utt: dict | None) -> str | None:
    """入れてよければ None、だめなら理由。"""
    if utt is None:
        return "uid がその日の発言に無い"
    if it.get("kind") not in KINDS:
        return f"kind が不明（{it.get('kind')}）"
    if not is_verbatim(it.get("quote"), utt.get("text")):
        return "quote が本人の言葉そのままでない"
    if not (it.get("subject") or "").strip():
        return "subject が空"
    return None


def build_row(it: dict, utt: dict) -> dict[str, Any]:
    quote = str(it["quote"]).strip()
    reason = it.get("reason_quote")
    reason = str(reason).strip() if reason and is_verbatim(reason, utt.get("text")) else None
    proposal = it.get("ai_proposal")
    proposal = str(proposal).strip() if proposal and is_verbatim(proposal, utt.get("thread_parent")) else None
    surface = "slack" if utt["source"] == "slack" else "orca_chat"
    scope = it.get("scope") if it.get("scope") in ("once", "standing") else None
    if it["kind"] == "standing_rule" and not scope:
        scope = "standing"
    payload: dict[str, Any] = {
        "extracted": True,
        "kind": it["kind"],
        "link": utt.get("link"),
        "where": utt.get("where"),
        "utterance_uid": utt["uid"],
        "utterance_at": utt.get("at"),
    }
    if scope:
        payload["scope"] = scope
    if len(_squash(quote)) < len(_squash(utt.get("text") or "")):
        payload["partial_quote"] = True
    digest = hashlib.sha1(quote.encode("utf-8")).hexdigest()[:10]
    return contract_row(
        surface=surface, action=it["kind"], source="owner",
        target_type="slack_message" if surface == "slack" else "orca_chat",
        target_id=(utt.get("ts") or utt["uid"]) if surface == "slack" else utt["uid"],
        employee=None if surface == "slack" else utt.get("where"),
        subject=str(it["subject"]).strip(), ai_proposal=proposal, final_text=quote, note=reason,
        payload=payload, idem_key=f"extract:{utt['uid']}:{digest}", decided_at=utt.get("at"),
    )


def plan(utter: dict, extract: dict) -> tuple[list[dict], list[dict]]:
    """(足す行, 候補一覧) を返す。"""
    by_uid = {u["uid"]: u for u in utter.get("utterances") or []}
    rows: list[dict] = []
    cands: list[dict] = []
    for it in extract.get("decisions") or []:
        utt = by_uid.get(str(it.get("uid") or ""))
        why = check_item(it, utt)
        if why:
            cands.append({"uid": it.get("uid"), "quote": it.get("quote"), "why": f"確かめに通らない: {why}",
                          "link": (utt or {}).get("link"), "where": (utt or {}).get("where")})
            continue
        rows.append(build_row(it, utt))  # type: ignore[arg-type]
    for c in extract.get("candidates") or []:
        utt = by_uid.get(str(c.get("uid") or "")) or {}
        cands.append({"uid": c.get("uid"), "quote": c.get("quote") or (utt.get("text") or "")[:200],
                      "why": c.get("why") or "迷う", "link": utt.get("link"), "where": utt.get("where")})
    return rows, cands


def write_candidates(path: Path, day: str, cands: list[dict]) -> None:
    lines = [f"# 判断の候補（迷う物・入れていない） {day}", "",
             "松野さんの確認が要る物。決まったら `jarvis_owner_decision_log.py add` で1行足す。", ""]
    for i, c in enumerate(cands, 1):
        q = re.sub(r"\s+", " ", str(c.get("quote") or ""))[:200]
        lines.append(f"{i}. 「{q}」（{c.get('where') or '?'}）")
        lines.append(f"   - 迷った点: {c.get('why')}")
        if c.get("link"):
            lines.append(f"   - 出どころ: {c.get('link')}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", default=None, help="YYYY-MM-DD（既定は前日 JST）")
    ap.add_argument("--dir", default=str(OUT_DIR))
    ap.add_argument("--apply", action="store_true", help="owner_decisions に書く（無ければ dry-run）")
    args = ap.parse_args(argv)
    day = args.date or (datetime.now(JST).date() - timedelta(days=1)).isoformat()
    date.fromisoformat(day)
    base = Path(args.dir).expanduser()
    try:
        utter = json.loads((base / f"{day}.json").read_text(encoding="utf-8"))
        extract = json.loads((base / f"{day}.extract.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"読めない: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    rows, cands = plan(utter, extract)
    _load_env_file()
    sb = supabase_client()
    if sb is None and args.apply:
        print("owner_decisions: supabase env missing", file=sys.stderr)
        return 2
    res = insert_new_rows(sb, rows, apply=args.apply) if sb is not None else {
        "candidates": len(rows), "already": 0, "new": len(rows), "inserted": 0}
    write_candidates(base / f"{day}.candidates.md", day, cands)
    by_surface: dict[str, int] = {}
    for r in rows:
        by_surface[r["surface"]] = by_surface.get(r["surface"], 0) + 1
    mode = "apply" if args.apply else "dry-run"
    print(f"[{mode}] {day}: 発言 {len(utter.get('utterances') or [])}・判断 {len(rows)}"
          f"（{'・'.join(f'{k} {v}' for k, v in sorted(by_surface.items())) or 'なし'}）"
          f"・既にある {res['already']}・書いた {res['inserted']}・候補へ {len(cands)}")
    if not args.apply:
        for r in rows[:30]:
            print(f"  {r['surface']} {KIND_JA.get(r['action'], r['action'])}: {r['subject'][:30]} ← 「{r['final_text'][:50]}」")
    print(f"候補一覧: {base / f'{day}.candidates.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
