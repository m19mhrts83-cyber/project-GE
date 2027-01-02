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
import unicodedata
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


DUP_WINDOW = timedelta(minutes=30)


def _norm_reason(t: str | None) -> str:
    """理由文の比較用: 空白・句読点・記号を落とす（言葉そのものは変えない）。"""
    return re.sub(r"[\W_]+", "", t or "")


# IMP-010: 理由が空でも、発言そのもの（final_text）が同じなら二重とみる。
# 「はい」「OK」「了解」のような短い返事は、別々の判断でも同じ文になるので対象にしない。
# 正規化後の長さがこの値未満の発言は比較しない（本番の二重5組は最短でも15字）。
MIN_TEXT_LEN = 8


def _norm_text(t: str | None) -> str:
    """発言の比較用: 全角半角(NFKC)・大文字小文字・空白・改行・句読点・記号の違いを落とす。"""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", t or "")).casefold()


def _parse_dt(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def is_bot_twin(row: dict, existing: dict) -> bool:
    """足そうとする行 row が、ボットがその場で書いた既存行 existing と同じ判断なら True。

    条件: 同じ社員（ボット）・時刻±30分・理由文が正規化して一致。
    理由が空の時は、発言（final_text）が正規化して一致（短い返事は除く）。
    ファイルの判断表から入った行（entry=from_file）は時刻が日付だけ（正午固定）なので、同じ日（JST）で見る。
    抽出で入った行（payload.extracted）は二重防止キーで見るので対象外。
    """
    ex_pl = existing.get("payload") or {}
    if ex_pl.get("extracted"):
        return False
    emp = row.get("employee")
    if not emp or emp != existing.get("employee"):
        return False
    r1, r2 = _norm_reason(row.get("note")), _norm_reason(existing.get("note"))
    if r1:
        if r1 != r2:
            return False
    else:
        # 理由が空: 発言の言葉が同じ（短い返事は除く）時だけ二重とみる。社員名が空の形は上で除外済み。
        f1, f2 = _norm_text(row.get("final_text")), _norm_text(existing.get("final_text"))
        if len(f1) < MIN_TEXT_LEN or f1 != f2:
            return False
    t1, t2 = _parse_dt(row.get("decided_at")), _parse_dt(existing.get("decided_at"))
    if t1 is None or t2 is None:
        return False
    if ex_pl.get("entry") == "from_file":
        return t1.astimezone(JST).date() == t2.astimezone(JST).date()
    return abs(t1 - t2) <= DUP_WINDOW


def split_bot_twins(rows: list[dict], existing: list[dict]) -> tuple[list[dict], list[dict]]:
    """(足す行, 既にある（ボットが同じ判断を書いていた）行) に分ける。既存行には触らない。"""
    keep: list[dict] = []
    twins: list[dict] = []
    for r in rows:
        (twins if any(is_bot_twin(r, e) for e in existing) else keep).append(r)
    return keep, twins


def fetch_nearby(sb, rows: list[dict]) -> list[dict]:
    """rows の社員・時期に近い既存行を読む（読むだけ）。読めない時は例外を上げる。"""
    times = [t for t in (_parse_dt(r.get("decided_at")) for r in rows) if t]
    emps = sorted({r["employee"] for r in rows if r.get("employee")})
    if not times or not emps:
        return []
    lo, hi = min(times) - timedelta(days=1), max(times) + timedelta(days=1)
    res = (sb.table("owner_decisions").select("employee,note,final_text,decided_at,payload")
           .in_("employee", emps).gte("decided_at", lo.isoformat()).lte("decided_at", hi.isoformat()).execute())
    return list(getattr(res, "data", None) or [])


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
    twins: list[dict] = []
    if sb is not None and rows:
        try:
            rows, twins = split_bot_twins(rows, fetch_nearby(sb, rows))
        except Exception as exc:  # noqa: BLE001 — 読めなければ二重チェックなしで続ける（足す側に倒す）
            print(f"二重チェックを読めない（{type(exc).__name__}）。この回は二重チェックなしで進める", file=sys.stderr)
    res = insert_new_rows(sb, rows, apply=args.apply) if sb is not None else {
        "candidates": len(rows), "already": 0, "new": len(rows), "inserted": 0}
    write_candidates(base / f"{day}.candidates.md", day, cands)
    by_surface: dict[str, int] = {}
    for r in rows:
        by_surface[r["surface"]] = by_surface.get(r["surface"], 0) + 1
    mode = "apply" if args.apply else "dry-run"
    print(f"[{mode}] {day}: 発言 {len(utter.get('utterances') or [])}・判断 {len(rows)}"
          f"（{'・'.join(f'{k} {v}' for k, v in sorted(by_surface.items())) or 'なし'}）"
          f"・既にある {res['already']}・既にある（二重）{len(twins)}件・書いた {res['inserted']}・候補へ {len(cands)}")
    if not args.apply:
        for r in twins:
            print(f"  二重（ボットが記録済み）: {r['subject'][:30]} ← 「{r['final_text'][:50]}」")
        for r in rows[:30]:
            print(f"  {r['surface']} {KIND_JA.get(r['action'], r['action'])}: {r['subject'][:30]} ← 「{r['final_text'][:50]}」")
    print(f"候補一覧: {base / f'{day}.candidates.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
