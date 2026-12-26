"""取込の経路が違う同じメール（双子）の見分けと、片方を閉じた時の写し（116 メール要対応・アイテム660）。

GHA の Gmail 取込（gmail_message_id あり・差出人はアドレス）と、Mac の 5.やり取り.md 取込
（Gmail の id なし・差出人はパートナー名）は、同じメールでも id もハッシュも違う。
（id のハッシュが同じ双子は DB トリガー 20261109_triage_items_twins が扱う。ここはそれ以外）

同じメールとみなすのは、件名と受信の分が同じで、本文の先頭120字（空白を除く）が一致する時だけ。
両方に Gmail の id があれば id で決める。迷う時は別のメールとして扱う（閉じない・隠さない）。

TypeScript の写し: apps/jarvis-dashboard/lib/mailTwin.ts（直すときは両方直す）。
両方が同じ答えを出すことは apps/jarvis-dashboard/tests/fixtures/mailTwinCases.json で確かめる。

片方を返信・見送り・回答済みにした時は、pending の双子だけを同じ status にする。
- payload.twin_synced_from = 閉じた行の id（判断ログに二重に入れない印。DB トリガーと同じ意味）
- payload.slack_ma_twin_closed = {by, action, status, prev_status, at, source}（戻す時の根拠。
  Mac の再取込でも消えないよう slack_ma_ で始める）
戻し方: scripts/jarvis_mail_twin_reopen.py --by <閉じた行の id>（既定は読むだけ）
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

TWIN_BODY_PREFIX = 120
TWIN_BODY_MIN = 20
NO_SUBJECT = {"(件名なし)", "(no subject)", "件名なし"}
# 空白とみなす文字（TypeScript 側と同じ集合。Python の str.split と JS の \s は少し違うので明示する）
WS_CHARS = (
    "\t\n\v\f\r \x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_WS_RUN = re.compile(f"[{WS_CHARS}]+")
TWIN_SELECT = "id,status,kind,subject,received_at,original_body,gmail_message_id,payload"
JST = timezone(timedelta(hours=9))


def _strip(s: Any) -> str:
    return _WS_RUN.sub(" ", str(s or "")).strip(" ")


def twin_subject(row: dict[str, Any]) -> str:
    s = _strip(row.get("subject")).lower()
    return "" if s in NO_SUBJECT else s


def twin_received(row: dict[str, Any]) -> str:
    r = _strip(row.get("received_at"))
    return r[:16] if len(r) >= 16 else ""


def twin_body(row: dict[str, Any]) -> str:
    return _WS_RUN.sub("", str(row.get("original_body") or ""))


def twin_eligible(row: dict[str, Any]) -> bool:
    """双子を探してよい行か（メールで、件名・分・本文がある）。

    jarvis_mail_twin_reopen.py で戻した行（人が「別のメール」とした行）は、もう双子として扱わない。
    """
    if _strip(row.get("kind") or "mail").lower() != "mail":
        return False
    pl = row.get("payload")
    if isinstance(pl, dict) and pl.get("slack_ma_twin_reopened"):
        return False
    return bool(twin_subject(row) and twin_received(row) and len(twin_body(row)) >= TWIN_BODY_MIN)


def same_mail_twin(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """取込の経路が違う同じメールの2行か。迷う時は False。"""
    if str(a.get("id") or "") == str(b.get("id") or ""):
        return False
    if not (twin_eligible(a) and twin_eligible(b)):
        return False
    ga = _strip(a.get("gmail_message_id"))
    gb = _strip(b.get("gmail_message_id"))
    if ga and gb:
        return ga == gb
    if twin_subject(a) != twin_subject(b) or twin_received(a) != twin_received(b):
        return False
    ba, bb = twin_body(a), twin_body(b)
    n = min(TWIN_BODY_PREFIX, len(ba), len(bb))
    return n >= TWIN_BODY_MIN and ba[:n] == bb[:n]


def load_twin_rows(sb: Any, received_values: list[str], *, pending_only: bool = False) -> list[dict[str, Any]]:
    """受信日時が同じメール行（双子探しの母集団）。読めなければ例外のまま返す。"""
    vals = sorted({v for v in received_values if v})
    out: list[dict[str, Any]] = []
    for i in range(0, len(vals), 50):
        q = sb.table("triage_items").select(TWIN_SELECT).eq("kind", "mail").in_("received_at", vals[i : i + 50])
        if pending_only:
            q = q.eq("status", "pending")
        out.extend(q.limit(200).execute().data or [])
    return out


def twin_close_payload(
    payload: dict[str, Any] | None, *, by: str, action: str, status: str, source: str, at: str
) -> dict[str, Any]:
    out = dict(payload or {})
    out["twin_synced_from"] = by
    out["slack_ma_twin_closed"] = {
        "by": by,
        "action": action,
        "status": status,
        "prev_status": "pending",
        "at": at,
        "source": source,
        "rule": "same_mail_twin",
    }
    return out


def close_pending_twins(
    sb: Any, row: dict[str, Any], *, status: str, action: str, source: str, now: str | None = None
) -> list[str]:
    """row（いま閉じた行）の pending の双子を同じ status にする。閉じた id を返す。

    もう状態が変わった行は触らない（update にも status=pending の条件を付ける）。失敗しても例外は出さない。
    """
    if not twin_eligible(row):
        return []
    at = now or datetime.now(JST).isoformat(timespec="seconds")
    by = str(row.get("id") or "")
    closed: list[str] = []
    try:
        cands = load_twin_rows(sb, [str(row.get("received_at") or "")], pending_only=True)
    except Exception as e:  # noqa: BLE001 — 読めない時は閉じない
        print(f"# twin close skip by={by}: {e}", file=sys.stderr)
        return []
    for t in cands:
        tid = str(t.get("id") or "")
        if str(t.get("status") or "") != "pending" or not same_mail_twin(row, t):
            continue
        payload = twin_close_payload(
            t.get("payload") if isinstance(t.get("payload"), dict) else {},
            by=by,
            action=action,
            status=status,
            source=source,
            at=at,
        )
        try:
            r = (
                sb.table("triage_items")
                .update({"status": status, "payload": payload, "updated_at": at})
                .eq("id", tid)
                .eq("status", "pending")
                .execute()
            )
            if r.data:
                closed.append(tid)
                print(f"# twin closed id={tid} by={by} status={status}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"# twin close fail id={tid} by={by}: {e}", file=sys.stderr)
    return closed
