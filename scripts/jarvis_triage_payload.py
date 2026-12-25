"""triage_items を取り込み直す（upsert）時に、あとから付いた payload の印を残す。

upsert は payload を列ごと差し替える。取込側が作る payload には
slack_ma_posted_at（116 がカードを出した印）などが無いので、そのまま書くと
印が消え、同じ件が次の回にもう一度 #consult に出る（2026-12-26 朝）。
"""
from __future__ import annotations

from typing import Any


def keep_remote_payload(sb: Any, rows: list[dict[str, Any]], *, chunk: int = 80) -> None:
    """rows の payload に、DB にだけあるキーを足す（同じキーは取込側が勝つ）。

    読めない時は例外のまま返す。読めないまま upsert すると印が消えるので、呼ぶ側は書かない。
    """
    ids = sorted({str(r.get("id") or "") for r in rows if r.get("id")})
    remote: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), chunk):
        r = sb.table("triage_items").select("id,payload").in_("id", ids[i : i + chunk]).execute()
        for x in r.data or []:
            if isinstance(x.get("payload"), dict):
                remote[str(x.get("id"))] = x["payload"]
    for row in rows:
        old = remote.get(str(row.get("id") or ""))
        if old:
            row["payload"] = {**old, **(row.get("payload") or {})}
