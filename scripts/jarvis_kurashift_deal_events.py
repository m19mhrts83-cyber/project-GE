#!/usr/bin/env python3
"""kurashift_re_deal_events — 物件候補の判断履歴（best-effort insert）。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

EVENT_TYPES = frozenset(
    {
        "created",
        "status_change",
        "inquiry_sent",
        "inquiry_reply",
        "grok_applied",
        "grok_handoff_sent",
        "grok_handoff_ready",
        "review_confirm",
        "review_pass",
        "note",
        # 星取表（アイテム607）。書く時は scripts/jarvis_hoshitori.py
        "unei_consult_sent",
        "unei_reply",
        "viewing_done",
        "offer_made",
        "owner_said",
    }
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def insert_deal_event(
    sb: Any,
    *,
    deal_id: str,
    event_type: str,
    summary: str = "",
    actor: str = "jarvis",
    from_status: str | None = None,
    to_status: str | None = None,
    payload: dict[str, Any] | None = None,
    occurred_at: str | None = None,
) -> bool:
    """Insert event. Returns True on success. Failures are silent (table may not exist yet)."""
    if event_type not in EVENT_TYPES:
        return False
    row = {
        "deal_id": deal_id,
        "event_type": event_type,
        "actor": actor,
        "summary": (summary or "")[:500],
        "payload": payload or {},
        "occurred_at": occurred_at or now_iso(),
    }
    if from_status:
        row["from_status"] = from_status
    if to_status:
        row["to_status"] = to_status
    try:
        sb.table("kurashift_re_deal_events").insert(row).execute()
        return True
    except Exception:
        return False


def insert_created_event_once(
    sb: Any,
    *,
    deal_id: str,
    summary: str = "",
    actor: str = "jarvis",
    to_status: str | None = None,
    payload: dict[str, Any] | None = None,
) -> bool:
    """created を1件だけ書く。既に created があれば書かない（アイテム813）。

    自動で見送り（passed）として入れた案件にも created を残し、履歴の起点を揃える。
    既存の確認に失敗した時は二重を避けて書かない。
    """
    try:
        res = (
            sb.table("kurashift_re_deal_events")
            .select("id")
            .eq("deal_id", deal_id)
            .eq("event_type", "created")
            .limit(1)
            .execute()
        )
    except Exception:
        return False
    if res.data:
        return False
    return insert_deal_event(
        sb,
        deal_id=deal_id,
        event_type="created",
        summary=summary,
        actor=actor,
        to_status=to_status,
        payload=payload,
    )
