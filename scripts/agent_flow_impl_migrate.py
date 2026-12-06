#!/usr/bin/env python3
"""flow.json の工程ごとの実装（implementation）を6つへ移し替える（2026-12-06 松野さん決定。AI は呼ばない）。

6つ: 未着手／器だけ／試運転／稼働／手動／未確認（正の表 apps/jarvis-dashboard/config/agent_stages.json）。
決まり（scripts/agent_stages.py の migrate_impl）:
  「実装済」で本番確認済みと読める物 → 稼働（工程の confirmed に「未確認」、run_state が 未検証／未実行 なら 試運転）
  「実装済（…本番未確認）」 → 試運転 ／「未実装(提案)」 → 未着手 ／「手動」系 → 手動 ／「一部」 → 器だけ
  読めない物と「未確認」 → 未確認（迷った物は一覧に出す）
元の文字は implementation_memo に残す（情報を落とさない）。legend.implementation も6つにそろえる。
JSON の書き方（字下げ・並び）は元のファイルに合わせ、変わる所だけ変える。

  python scripts/agent_flow_impl_migrate.py              # 書かずに内訳だけ
  python scripts/agent_flow_impl_migrate.py --write      # 書く
  python scripts/agent_flow_impl_migrate.py --skip 117   # 触らない社員（既定で 117: 別の工兵が作業中）
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from agent_stages import IMPL_KINDS, migrate_impl  # noqa: E402

HUB = ROOT / "docs" / "AIエージェントチーム"


def _indent_of(text: str) -> int | None:
    for line in text.splitlines()[1:3]:
        stripped = line.lstrip(" ")
        if stripped and len(line) != len(stripped):
            return len(line) - len(stripped)
    return None


def migrate_flow(flow: dict[str, Any]) -> list[dict[str, str]]:
    """flow を書き換え、変えた工程の一覧を返す。"""
    changes: list[dict[str, str]] = []
    for n in flow.get("nodes") or []:
        if not isinstance(n, dict) or "implementation" not in n:
            continue
        raw = n.get("implementation")
        raw_t = str(raw if raw is not None else "").strip()
        if raw_t in IMPL_KINDS:
            continue
        new, how = migrate_impl(raw_t, n)
        n["implementation"] = new
        if raw_t and raw_t != new and not n.get("implementation_memo"):
            n["implementation_memo"] = raw_t
        changes.append({"node": str(n.get("id") or ""), "before": raw_t, "after": new, "how": how})
    legend = flow.get("legend")
    if isinstance(legend, dict) and "implementation" in legend and list(legend["implementation"]) != list(IMPL_KINDS):
        legend["implementation"] = list(IMPL_KINDS)
    return changes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--skip", action="append", default=None, help="触らない社員番号（既定 117）")
    args = ap.parse_args()
    skip = set(args.skip if args.skip is not None else ["117"])

    tally: collections.Counter[tuple[str, str]] = collections.Counter()
    unclear: list[str] = []
    judged: list[str] = []
    files = 0
    for path in sorted(HUB.glob("*/*/flow.json")):
        aid = path.parent.name[:3]
        if aid in skip:
            continue
        text = path.read_text(encoding="utf-8")
        flow = json.loads(text)
        before_legend = json.dumps(flow.get("legend"), ensure_ascii=False)
        ch = migrate_flow(flow)
        if not ch and json.dumps(flow.get("legend"), ensure_ascii=False) == before_legend:
            continue
        files += 1
        for c in ch:
            key_before = c["before"] if c["before"] in ("未確認", "実装済", "手動", "一部", "未実装(提案)", "") else (
                c["before"].split("（")[0].split("(")[0] + "（…）"
            )
            tally[(key_before or "（空）", c["after"])] += 1
            if c["how"] == "unclear":
                unclear.append(f"{aid} {c['node']}: {c['before']!r} → 未確認")
            elif c["how"] == "run_state":
                judged.append(f"{aid} {c['node']}: {c['before']!r} → {c['after']}（工程の確認欄が本番未確認）")
        if args.write:
            out = json.dumps(flow, ensure_ascii=False, indent=_indent_of(text))
            path.write_text(out + ("\n" if text.endswith("\n") else ""), encoding="utf-8")

    print(f"{'書いた' if args.write else '書かずに見た'}: flow.json {files} 件（触らない: {', '.join(sorted(skip)) or 'なし'}）")
    print("前 → 後: 件数")
    for (b, a), n in sorted(tally.items(), key=lambda x: (-x[1], x[0])):
        print(f"  {b} → {a}: {n}")
    print(f"確認欄で試運転にした物: {len(judged)} 件")
    for line in judged:
        print("  " + line)
    print(f"迷って未確認にした物: {len(unclear)} 件")
    for line in unclear:
        print("  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
