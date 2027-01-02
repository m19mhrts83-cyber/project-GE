#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ミッションの対応表（番号・テーマ・元スレッド・アイテム・状態）を sync_meta の mission_index へ写す（アイテム865・AI を呼ばない）。

一緒に、前からの判断の行のうち操作の答え（マージしてよい、など）の ID を decision_marks へ写す。元の行は変えない。

正本は Mac の中の JSON（テーマ名を含むので公開リポに置かない）。形の見本は --example。
読む側: ダッシュボードの /missions と、寿限無の判断の照会（jugemu_decision_lookup）。

  python3 scripts/jarvis_mission_index.py            # 形を確かめ、締めたのに結論の行が無い物を出す（書かない）
  python3 scripts/jarvis_mission_index.py --apply    # 確かめてから写す
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_owner_decision_log as odl  # noqa: E402

META_KEY = "mission_index"
MARKS_KEY = "decision_marks"
DEFAULT_FILE = Path(os.environ.get("JARVIS_MISSION_INDEX_FILE") or Path.home() / ".orca/bots/001/memory/mission_index.json")
STATES = ("open", "partly", "concluded", "dropped")
_MISSION_KEYS = {"no", "title", "aliases", "thread", "items", "state", "open_note", "restricted", "docs"}
_ISSUE_KEYS = {"no", "sort", "label", "review_on", "note", "area"}
EXAMPLE = {
    "v": 1,
    "missions": [
        {"no": "901", "title": "付せんの色", "aliases": [], "thread": "1700000001.000001", "items": [11], "state": "concluded",
         "docs": [{"label": "まとめ"}]},
        {"no": "902", "title": "題と状態だけを出す件", "thread": "1700000002.000002", "items": [12], "state": "open", "restricted": True},
    ],
    "issues": {"1700000001.000001:11:p1": {"no": "901", "sort": 1, "label": "試行中", "review_on": "2027-01-12", "note": "何の話かの補足"}},
}


def problems(index: Any) -> list[str]:
    """形の誤り。空なら正しい。"""
    if not isinstance(index, dict) or index.get("v") != 1 or not isinstance(index.get("missions"), list) or not index["missions"]:
        return ["v=1 と missions（1件以上）が要る"]
    out: list[str] = []
    seen: dict[str, set] = {"no": set(), "thread": set(), "item": set()}
    for n, m in enumerate(index["missions"]):
        if not isinstance(m, dict):
            out.append(f"missions[{n}] の形が違う")
            continue
        no = str(m.get("no") or "")
        if not re.fullmatch(r"\d{3}", no):
            out.append(f"missions[{n}]: no は3桁の数字")
        if not isinstance(m.get("title"), str) or not m["title"].strip():
            out.append(f"{no}: title が無い")
        if m.get("state") not in STATES:
            out.append(f"{no}: state は {'・'.join(STATES)} のどれか")
        if not re.fullmatch(r"\d{10}\.\d{6}", str(m.get("thread") or "")):
            out.append(f"{no}: thread は親スレッドの ts（例 1700000001.000001）")
        if set(m) - _MISSION_KEYS:
            out.append(f"{no}: 知らない項目 {sorted(set(m) - _MISSION_KEYS)}")
        items = m.get("items", [])
        if not isinstance(items, list) or not all(type(i) is int and i > 0 for i in items):
            out.append(f"{no}: items は番号の並び")
            items = []
        if "restricted" in m and not isinstance(m["restricted"], bool):
            out.append(f"{no}: restricted は true か false")
        # 本人限定の件は、アイテムが無いと判断の行を見分けられない。余分な中身も持たせない
        if m.get("restricted") and (not items or m.get("open_note") or m.get("docs") or m.get("aliases")):
            out.append(f"{no}: restricted の件は items が要り、open_note・docs・aliases は書かない")
        for kind, vals in (("no", [no]), ("thread", [m.get("thread")]), ("item", items)):
            for v in vals:
                if v in seen[kind]:
                    out.append(f"{no}: {kind} {v} が重なっている")
                seen[kind].add(v)
    issues = index.get("issues", {})
    if not isinstance(issues, dict):
        return out + ["issues の形が違う"]
    hidden = {m.get("thread") for m in index["missions"] if isinstance(m, dict) and m.get("restricted")}
    for k, v in issues.items():
        if not odl._MISSION_KEY.fullmatch(k) or k.split(":")[0] not in seen["thread"]:
            out.append(f"issues: 鍵 {k} の親スレッドが missions に無い")
        elif k.split(":")[0] in hidden:
            out.append("issues: restricted の件の論点は書かない")
        if not isinstance(v, dict) or set(v) - _ISSUE_KEYS:
            out.append(f"issues[{k}] の形が違う")
        elif v.get("review_on"):
            try:
                date.fromisoformat(v["review_on"])
            except (TypeError, ValueError):
                out.append(f"issues[{k}]: review_on は YYYY-MM-DD")
    return out


def decision_marks(rows: list[dict[str, Any]]) -> dict[str, str]:
    """行の ID → answer_kind の印。行に印がある物と、ミッションの結論は入れない。"""
    out = {}
    for r in rows:
        if r.get("target_type") == "mission" or (r.get("payload") or {}).get("answer_kind"):
            continue
        kind = odl.answer_kind(r.get("final_text"))
        if kind:
            out[str(r["id"])] = kind
    return out


def _all_decisions(sb) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        part = (sb.table("owner_decisions").select("id,target_type,target_id,final_text,payload").order("id")
                .range(len(out), len(out) + 999).execute().data or [])
        out += part
        if len(part) < 1000:
            return out


def _put(sb, key: str, obj: Any) -> bool:
    """写して読み直す。同じなら True。"""
    value = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    sb.table("sync_meta").upsert({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="key").execute()
    back = sb.table("sync_meta").select("value").eq("key", key).limit(1).execute().data or []
    return bool(back) and back[0]["value"] == value


def missing_conclusions(index: dict, target_ids: list[str]) -> list[str]:
    """締めた（concluded・partly）のに、結論の行が1つも無いミッションの番号。"""
    have = {t.split(":")[0] for t in target_ids}
    return [m["no"] for m in index["missions"] if m["state"] in ("concluded", "partly") and not m.get("restricted") and m["thread"] not in have]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ミッションの対応表を確かめ、sync_meta へ写す")
    ap.add_argument("--file", type=Path, default=DEFAULT_FILE)
    ap.add_argument("--apply", action="store_true", help="実際に写す（無ければ確かめるだけ）")
    ap.add_argument("--example", action="store_true", help="形の見本を出す")
    args = ap.parse_args(argv)
    if args.example:
        print(json.dumps(EXAMPLE, ensure_ascii=False, indent=1))
        return 0
    try:
        index = json.loads(args.file.expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"対応表が読めない: {type(e).__name__} {args.file}", file=sys.stderr)
        return 2
    bad = problems(index)
    if bad:
        print("対応表の形が違う（写していない）:\n" + "\n".join(f"- {b}" for b in bad), file=sys.stderr)
        return 2
    odl._load_env_file()
    sb = odl.supabase_client()
    if sb is None:
        print("supabase の env が無い", file=sys.stderr)
        return 2
    every = _all_decisions(sb)
    rows = [r for r in every if r["target_type"] == "mission"]
    marks = decision_marks(every)
    gone = missing_conclusions(index, [r["target_id"] for r in rows])
    print(f"ミッション {len(index['missions'])}件・論点の補足 {len(index.get('issues', {}))}件・結論の行 {len(rows)}件")
    print(f"締めたのに結論の行が無い: {'・'.join(gone) or 'なし'}")
    print(f"操作の答えの印: {len(marks)}件（判断ログ {len(every)}行）")
    if not args.apply:
        print("確かめただけ（写すには --apply）")
        return 0
    # 印が先。照会は両方そろうまで止まる
    if not (_put(sb, MARKS_KEY, {"v": 1, "marks": marks}) and _put(sb, META_KEY, index)):
        print("写した後の読み直しが合わない", file=sys.stderr)
        return 1
    print("写した（読み直し一致）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
