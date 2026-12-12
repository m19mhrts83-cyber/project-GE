"""答えが記録されたら、対応する判断デスクの行（triage_items の pending）を「回答済み」にする（2026-12-12）。

判断デスクの「5 回答済み」と同じ記録にそろえる:
  triage_items.status = done（Jarvis では「済み」で閉じる）＋ payload.loopware_action.action = answered
  owner_decisions の行は action = answered（判断済み＝採った側）。トリガーが action=done で残した行を answered に直す。
外へ何かを送る動き（Gmail 既読・Slack・Todoist）は足さない。

紐付け（1つに決まった時だけ閉じる）:
  - DM を送る時に --triage-id <triage_items.id> を渡す（繰り返し可）。台帳 sent.jsonl の triage_ids に残る。
  - ボタン・返信の答え … その DM（ask）の triage_ids がちょうど 1 つの時だけ
  - アイテムの答え（orca_item） … そのアイテムに送った DM すべての triage_ids の合わせがちょうど 1 つの時だけ
  - 0 個（紐付け無し）・2 個以上（候補が割れる）は閉じない。行はそのまま残す
  - 閉じるのは status が pending の行だけ（他の状態・消去はしない）。読めない時も閉じない
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

TRIAGE_ID_RE = re.compile(r"^[a-zA-Z0-9_.:-]{6,80}$")  # apps/loopware/lib/deskCore.ts の ID_RE と同じ
SOURCE = "watch_ask_sync"


def valid_ids(raw: Any) -> list[str]:
    """形の合う triage id だけを、順を保って重複なしで。"""
    out: list[str] = []
    for x in raw if isinstance(raw, (list, tuple)) else []:
        s = str(x).strip()
        if TRIAGE_ID_RE.match(s) and s not in out:
            out.append(s)
    return out


def candidates_for_ask(ask: Mapping[str, Any] | None) -> list[str]:
    return valid_ids((ask or {}).get("triage_ids"))


def candidates_for_item(asks: Mapping[str, Mapping[str, Any]], item: str) -> list[str]:
    """そのアイテムに送った DM すべての triage_ids の合わせ（重複は 1 つに数える）。"""
    out: list[str] = []
    for a in asks.values():
        if str(a.get("item")) != str(item):
            continue
        for t in candidates_for_ask(a):
            if t not in out:
                out.append(t)
    return out


def resolve(cands: list[str]) -> str | None:
    """候補がちょうど 1 つの時だけその id。それ以外（無い・2つ以上）は None。"""
    return cands[0] if len(cands) == 1 else None


class TriageDb:
    """triage_items / owner_decisions を service_role で読み書きする（PostgREST）。"""

    def __init__(self, env: Mapping[str, str] | None = None, opener: Any = None) -> None:
        e = os.environ if env is None else env
        self.url = (e.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
        self.key = (e.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not self.url or not self.key:
            raise RuntimeError("no_supabase_env")
        self.opener = opener or urllib.request.urlopen

    def _req(self, method: str, table: str, query: dict[str, str], body: Any = None) -> list[dict[str, Any]]:
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self.url}/rest/v1/{table}?{urllib.parse.urlencode(query)}", data=data, headers=headers, method=method
        )
        with self.opener(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8") or "[]"
        out = json.loads(raw)
        return out if isinstance(out, list) else []

    def get_triage(self, tid: str) -> dict[str, Any] | None:
        rows = self._req("GET", "triage_items", {"select": "id,status,payload", "id": f"eq.{tid}"})
        return rows[0] if rows else None

    def close_if_pending(self, tid: str, payload: dict[str, Any], at_iso: str) -> bool:
        """pending の時だけ done にする（その間に他で動いていたら 0 行＝閉じない）。"""
        rows = self._req(
            "PATCH",
            "triage_items",
            {"id": f"eq.{tid}", "status": "eq.pending"},
            {"status": "done", "payload": payload, "updated_at": at_iso},
        )
        return bool(rows)

    def answered_log(self, tid: str, since_iso: str, extra: dict[str, Any]) -> bool:
        """トリガーが残した action=done の最新行（since 以降）を answered に直し、payload に経路を足す。"""
        rows = self._req(
            "GET",
            "owner_decisions",
            {
                "select": "id,payload",
                "target_type": "eq.triage_item",
                "target_id": f"eq.{tid}",
                "action": "eq.done",
                "decided_at": f"gte.{since_iso}",
                "order": "decided_at.desc",
                "limit": "1",
            },
        )
        if not rows:
            return False
        pl = dict(rows[0].get("payload") or {})
        pl.update(extra)
        self._req("PATCH", "owner_decisions", {"id": f"eq.{rows[0]['id']}"}, {"action": "answered", "payload": pl})
        return True


def close_answered(
    db: Any, tid: str, *, via: str, item: str | None = None, now: datetime | None = None
) -> tuple[str, str]:
    """1 行を「回答済み」にする。返り値 (結果, 説明)。結果: closed / not_pending / not_found / error。"""
    now = now or datetime.now(timezone.utc)
    try:
        row = db.get_triage(tid)
        if not row:
            return "not_found", f"判断デスクの行 {tid} が無い"
        status = str(row.get("status") or "pending")
        if status != "pending":
            return "not_pending", f"{tid} はもう {status}（そのまま）"
        payload = dict(row.get("payload") or {})
        at = now.isoformat(timespec="seconds")
        info: dict[str, Any] = {"action": "answered", "at": at, "source": SOURCE, "via": via}
        if item:
            info["item"] = str(item)
        payload["loopware_action"] = info
        if not db.close_if_pending(tid, payload, at):
            return "not_pending", f"{tid} はその間に動いた（そのまま）"
        try:  # 判断ログの行を answered に（見つからなくても閉じた事実は変わらない）
            db.answered_log(tid, (now - timedelta(minutes=2)).isoformat(timespec="seconds"), {"answered_via": via, **({"item": str(item)} if item else {})})
        except Exception as e:  # noqa: BLE001
            return "closed", f"{tid} を回答済みにした（判断ログの直しは失敗：{type(e).__name__}）"
        return "closed", f"{tid} を回答済みにした"
    except Exception as e:  # noqa: BLE001  読めない時は閉じない
        return "error", f"{tid} は読めず閉じない（{type(e).__name__}）"


def close_for_candidates(
    cands: list[str], *, via: str, item: str | None = None, db: Any = None, env: Mapping[str, str] | None = None
) -> tuple[str, str]:
    """候補が 1 つに決まる時だけ閉じる。決まらない時は何もしない。"""
    tid = resolve(cands)
    if tid is None:
        return ("no_link", "紐付け無し") if not cands else ("ambiguous", f"候補が {len(cands)} 件で決まらず閉じない")
    if db is None:
        try:
            db = TriageDb(env)
        except RuntimeError:
            return "error", "Supabase の設定が無く閉じない"
    return close_answered(db, tid, via=via, item=item)
