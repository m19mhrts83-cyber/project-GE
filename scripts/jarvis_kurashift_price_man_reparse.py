#!/usr/bin/env python3
"""kurashift_re_deals.price_man の先頭桁落ち（「1,090万」→90万）を見つけ、直す案を出す。

既定は dry-run（読むだけ・件数だけ表示。物件名・金額は出さない）。
--apply は本人了承のあとだけ使う（本番データを書き換える）。

対象の条件（すべて満たす行だけ）:
  - summary_json.snippet があり、旧式 (\\d{2,5})万 の読みが保存値と一致する（メール取込で入った値）
  - 新式 parse_price_man の読みが旧式と違う
  - Grok / 117 の調査価格（summary_json.grok.price_man）が無い（調査値は上書きしない）
書き換え時は summary_json.price_man_reparse に旧値・理由・日時を残す（取消用）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_price_man_reparse.py            # dry-run
  python3 scripts/jarvis_kurashift_price_man_reparse.py --apply    # 了承後のみ
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jarvis_kurashift_property_mail_match import parse_price_man  # noqa: E402

OLD_PRICE = re.compile(r"(\d{2,5})\s*万")
TABLE = "kurashift_re_deals"


def plan_fix(deal: dict[str, Any]) -> float | None:
    """直すべき行なら新しい price_man、対象外なら None。"""
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    snip = str(sj.get("snippet") or "")
    stored = deal.get("price_man")
    if not snip or stored in (None, ""):
        return None
    g = sj.get("grok") if isinstance(sj.get("grok"), dict) else {}
    if g.get("price_man") not in (None, ""):
        return None
    try:
        stored_f = float(stored)
    except (TypeError, ValueError):
        return None
    om = OLD_PRICE.search(snip)
    if not om or abs(float(om.group(1)) - stored_f) > 1e-6:
        return None
    new = parse_price_man(snip)
    if new is None or abs(new - stored_f) < 1e-6:
        return None
    return new


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="本番の price_man を書き換える（本人了承後のみ）")
    args = ap.parse_args()

    from jarvis_property_gate_lib import sb_client

    sb = sb_client()
    rows: list[dict[str, Any]] = []
    off = 0
    while True:
        chunk = (
            sb.table(TABLE)
            .select("id, price_man, status, summary_json")
            .range(off, off + 999)
            .execute()
            .data
            or []
        )
        rows += chunk
        if len(chunk) < 1000:
            break
        off += 1000

    c: collections.Counter[str] = collections.Counter()
    fixes: list[tuple[dict[str, Any], float]] = []
    for d in rows:
        new = plan_fix(d)
        if new is None:
            continue
        fixes.append((d, new))
        c[f"status={d.get('status')}"] += 1
        if float(d["price_man"]) <= 500 < new:
            c["crosses_500"] += 1
    print(f"scanned={len(rows)} to_fix={len(fixes)} {dict(c)}")
    if not args.apply:
        print("dry-run（書き換えなし）。--apply は本人了承後のみ。")
        return 0
    now = datetime.now(timezone.utc).isoformat()
    done = 0
    for d, new in fixes:
        sj = dict(d.get("summary_json") or {})
        sj["price_man_reparse"] = {"old": d["price_man"], "new": new, "at": now, "reason": "comma_leading_digit_drop_20261211"}
        sb.table(TABLE).update({"price_man": new, "summary_json": sj}).eq("id", d["id"]).execute()
        done += 1
    print(f"applied={done}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
