#!/usr/bin/env python3
"""物件の「段階」（kurashift_re_deals.stage）を書く唯一の場所（依頼デッキ 第2弾・アイテム492）。

段階の順: candidate → inquiry → replied → researching → viewing → offer → loan → closing
          passed（見送り）はいつでも可。
- 同じ段階への set は何もしない（冪等）。
- 後戻り・passed へはいつでも可。順の2つ以上先への飛び級は note 必須。
- 履歴は kurashift_re_deal_stage_events（正本）。stage / stage_updated_at は最新の写し。
- 既存の status / inquiry_status は触らない。
- 他の台本からは safe_set_stage(...) を呼ぶ（失敗しても本来の処理を止めず、ログに1行だけ出す）。

使い方:
  python3 scripts/jarvis_deal_stage.py set --deal <id> --to <stage> --actor <bot> [--run-id R] [--decision-id D] [--note N]
  python3 scripts/jarvis_deal_stage.py get --deal <id>
  python3 scripts/jarvis_deal_stage.py backfill [--dry-run]

鍵は JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（値は出さない）。物件名・金額はログに出さない。

段階の通知（アイテム501・004ワムウを起こす）: 環境変数 DEAL_STAGE_WEBHOOK_URL があれば、set が実際に
段階を変えた時だけ（冪等の何もしない set・backfill では呼ばない）その URL へ JSON を POST する:
{"deal_id","from","to","actor","note","run_id","decision_id"}（物件名・金額は入れない）。呼ぶのは to が
viewing/offer/loan/closing の時と、それらの段階から passed へ移った時だけ。タイムアウト5秒、失敗しても
set は成功のまま stderr に1行（URL は出さない）。safe_set_stage 経由でも同じ。値は .env.jarvis_private に
置き（JARVIS_SUPABASE_URL と同じく source して読む）、Orca の自動化カードの Copy URL を松野さんが入れる。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

STAGES = (
    "candidate",
    "inquiry",
    "replied",
    "researching",
    "viewing",
    "offer",
    "loan",
    "closing",
    "passed",
)
FORWARD = STAGES[:-1]  # passed を除く前進の列
STAGE_LABEL = {
    "candidate": "候補",
    "inquiry": "問い合わせ中",
    "replied": "返事あり",
    "researching": "調べ中",
    "viewing": "内見",
    "offer": "買付",
    "loan": "融資",
    "closing": "決済",
    "passed": "見送り",
}

# 第1弾の仮決め（request_deck_export.py の DEAL_INQUIRY）と同じ表
INQUIRY_TO_STAGE = {
    "awaiting_first_inquiry": "candidate",
    "awaiting_grok": "researching",
    "awaiting_reply": "inquiry",
    "sent": "inquiry",
    "sending": "inquiry",
    "has_reply": "replied",
}
ACTIVE_INQUIRY = ("awaiting_reply", "has_reply", "awaiting_grok", "awaiting_first_inquiry")
# 「動いていない」物件の status（段階を埋めない）
INACTIVE_STATUS = ("archived",)


# 004ワムウを起こす段階（アイテム501）。passed はこれらの段階から移った時だけ
WEBHOOK_STAGES = ("viewing", "offer", "loan", "closing")
WEBHOOK_TIMEOUT = 5


class StageError(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- 判定（純関数）


def needs_note(from_stage: str | None, to_stage: str) -> bool:
    """飛び級（順の2つ以上先へ）か。passed への移動・後戻り・同段階・初回(null→任意)は不要。"""
    if to_stage == "passed" or from_stage is None or from_stage == "passed":
        # passed から復帰は「後戻り」扱いではなく再開。note は推奨だが必須にはしない
        return False
    if from_stage not in FORWARD or to_stage not in FORWARD:
        return False
    return FORWARD.index(to_stage) - FORWARD.index(from_stage) >= 2


def backfill_stage(row: dict[str, Any]) -> str | None:
    """stage が null の行に入れる段階。埋めない行は None。"""
    status = row.get("status")
    if status == "passed":
        return "passed"
    if status in INACTIVE_STATUS:
        return None
    inquiry = row.get("inquiry_status")
    if inquiry in INQUIRY_TO_STAGE:
        return INQUIRY_TO_STAGE[inquiry]
    if row.get("owner_handed_on"):
        return "candidate"
    # 動いていない物件（問い合わせ前で引き渡しも無い。viewing 等の status だけの行も含む）は埋めない
    return None


def should_notify(from_stage: str | None, to_stage: str) -> bool:
    """段階の通知を送るか（変化があった前提で呼ぶ）。"""
    if to_stage in WEBHOOK_STAGES:
        return True
    return to_stage == "passed" and from_stage in WEBHOOK_STAGES


def _notify(payload: dict[str, Any]) -> bool:
    """DEAL_STAGE_WEBHOOK_URL へ POST。URL 無しは何もしない。失敗は呑んで stderr に1行（URL は出さない）。"""
    url = (os.environ.get("DEAL_STAGE_WEBHOOK_URL") or "").strip()
    if not url:
        return False
    try:
        req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT) as res:  # noqa: S310 (本人設定の URL)
            res.read()
        return True
    except Exception as e:  # noqa: BLE001 通知の失敗で set を失敗にしない
        detail = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
        print(f"# deal_stage 通知できず（{payload.get('from')}→{payload.get('to')}）: {detail}", file=sys.stderr)
        return False


# ---------------------------------------------------------------- Supabase（REST・依存なし）


def _conf() -> tuple[str, str]:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        raise StageError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が無い")
    return url, key


def _rest(method: str, path: str, params: dict[str, str] | None = None, body: Any = None,
          prefer: str | None = None) -> Any:
    url, key = _conf()
    q = f"?{urllib.parse.urlencode(params, safe='(),.*')}" if params else ""
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(f"{url}/rest/v1/{path}{q}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:  # noqa: S310 (固定の https)
            raw = res.read()
    except urllib.error.HTTPError as e:
        raise StageError(f"HTTP {e.code} {path}") from None  # 本文は出さない
    return json.loads(raw) if raw else None


def _get_deal(deal_id: str) -> dict[str, Any] | None:
    rows = _rest("GET", "kurashift_re_deals",
                 {"select": "id,stage,stage_updated_at,status,inquiry_status,owner_handed_on", "id": f"eq.{deal_id}"})
    return rows[0] if rows else None


def set_stage(deal_id: str, to_stage: str, *, actor: str, run_id: str | None = None,
              decision_id: str | None = None, note: str | None = None,
              current: dict[str, Any] | None = None, notify: bool = True) -> dict[str, Any]:
    """段階を変える。戻り値は {"changed": bool, "from": ..., "to": ...}。規則違反は StageError。

    notify=False で段階の通知（DEAL_STAGE_WEBHOOK_URL）を送らない（backfill 用）。"""
    if to_stage not in STAGES:
        raise StageError(f"不明な段階: {to_stage}")
    if not actor:
        raise StageError("actor が必要")
    deal = current if current is not None else _get_deal(deal_id)
    if deal is None:
        raise StageError("deal が見つからない")
    from_stage = deal.get("stage")
    if from_stage == to_stage:
        return {"changed": False, "from": from_stage, "to": to_stage, "reason": "same"}
    if needs_note(from_stage, to_stage) and not (note or "").strip():
        raise StageError(f"飛び級（{from_stage}→{to_stage}）は --note が必要")
    ts = now_iso()
    # 履歴（正本）を先に書く。写しの更新が失敗しても履歴は残る
    _rest("POST", "kurashift_re_deal_stage_events", body={
        "deal_id": deal_id, "from_stage": from_stage, "to_stage": to_stage, "actor": actor,
        "run_id": run_id, "decision_id": decision_id, "note": note,
    }, prefer="return=minimal")
    _rest("PATCH", "kurashift_re_deals", {"id": f"eq.{deal_id}"},
          {"stage": to_stage, "stage_updated_at": ts}, prefer="return=minimal")
    if notify and should_notify(from_stage, to_stage):
        _notify({"deal_id": deal_id, "from": from_stage, "to": to_stage, "actor": actor, "note": note,
                 "run_id": run_id, "decision_id": decision_id})
    return {"changed": True, "from": from_stage, "to": to_stage}


def safe_set_stage(deal_id: Any, to_stage: str, *, actor: str, only_if_null_or_before: bool = False,
                   **kw: Any) -> dict[str, Any] | None:
    """他の台本から呼ぶ入口。例外は呑んでログに1行だけ（本来の処理を止めない）。

    only_if_null_or_before=True: 今の段階が to_stage より先に進んでいたら何もしない
    （例: 返信取込で replied にする時、すでに内見・買付なら戻さない）。passed へは常に書く。
    """
    try:
        if not deal_id or os.environ.get("JARVIS_DEAL_STAGE_OFF") == "1":
            return None
        deal_id = str(deal_id)
        current = _get_deal(deal_id)
        cur = (current or {}).get("stage")
        if to_stage != "passed":
            if cur == "passed":
                return {"changed": False, "from": cur, "to": to_stage, "reason": "passed"}
            if only_if_null_or_before and cur in FORWARD and to_stage in FORWARD \
                    and FORWARD.index(cur) >= FORWARD.index(to_stage):
                return {"changed": False, "from": cur, "to": to_stage, "reason": "already_ahead"}
        # 自動の書き手が飛び級になる時は、理由（誰が自動で動かしたか）を残して通す
        if not kw.get("note") and needs_note(cur, to_stage):
            kw["note"] = f"auto:{actor}"
        return set_stage(deal_id, to_stage, actor=actor, current=current, **kw)
    except Exception as e:  # noqa: BLE001 失敗しても本来の処理を止めない
        print(f"# deal_stage 書けず（{to_stage}）: {type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
        return None


def get_stage(deal_id: str) -> dict[str, Any]:
    deal = _get_deal(deal_id)
    if deal is None:
        raise StageError("deal が見つからない")
    return {"id": deal_id, "stage": deal.get("stage"), "stage_updated_at": deal.get("stage_updated_at")}


def backfill(dry_run: bool = False) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    page = 1000  # PostgREST の1回の上限。id 順で offset 送りし、全件を先に集めてから書く
    while True:
        got = _rest("GET", "kurashift_re_deals", {
            "select": "id,status,inquiry_status,owner_handed_on", "stage": "is.null",
            "order": "id.asc", "limit": str(page), "offset": str(len(rows)),
        }) or []
        rows += got
        if len(got) < page:
            break
    counts: dict[str, int] = {}
    skipped = 0
    plan: list[tuple[str, str]] = []
    for r in rows:
        st = backfill_stage(r)
        if st is None:
            skipped += 1
            continue
        counts[st] = counts.get(st, 0) + 1
        plan.append((str(r["id"]), st))
    if not dry_run:
        for deal_id, st in plan:
            set_stage(deal_id, st, actor="backfill", note="backfill: 第1弾の仮決めの表から",
                      current={"stage": None}, notify=False)
    return {"dry_run": dry_run, "null_rows": len(rows), "filled": counts, "left_null": skipped}


# ---------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("--deal", required=True)
    s.add_argument("--to", required=True, choices=STAGES)
    s.add_argument("--actor", required=True)
    s.add_argument("--run-id")
    s.add_argument("--decision-id")
    s.add_argument("--note")
    g = sub.add_parser("get")
    g.add_argument("--deal", required=True)
    b = sub.add_parser("backfill")
    b.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    try:
        if a.cmd == "set":
            out = set_stage(a.deal, a.to, actor=a.actor, run_id=a.run_id, decision_id=a.decision_id, note=a.note)
        elif a.cmd == "get":
            out = get_stage(a.deal)
        else:
            out = backfill(a.dry_run)
    except StageError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
