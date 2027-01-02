#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""owner_decisions へ判断ログを書く（Python 経路・soft-fail）。

TS 側の apps/loopware/lib/decisionContract.ts（契約 v1）と同じ形に揃える:
入口は slack / loopware / dashboard / kurashift / script に寄せ（細かい名前は payload.source_detail）、
payload.v・idem_key・outcome を付け、同じ判断の二重記録を防ぐ。
失敗しても本線（Todoist 更新等）は止めない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

JST = timezone(timedelta(hours=9))

CONTRACT_VERSION = 1
SOURCES = ("slack", "loopware", "dashboard", "kurashift", "script")

# 採った／見送った／迷った／未判断…（decisionContract.ts の OUTCOME_OF と同じ）
_OUTCOME = {
    **dict.fromkeys(
        ["sent", "replied", "todo", "todoist", "adopt", "accept", "good", "rule_accept", "next_good",
         "create", "done", "answered", "close", "keep_to_action", "owner_close", "drop", "merge", "pick", "inquiry_draft", "deep_research"], "take"),
    **dict.fromkeys(["skipped", "reject", "wrong", "rule_reject", "next_wrong", "dismiss", "skip"], "ng"),
    "hesitated": "hesitate",
    "revise": "note",
    "left": "note",
    "undone": "note",  # 取り消し（KPI ボード）。判断の数には、元の押下もこの行も入れない
    "commit": "note",
    "unseen": "none",
    **dict.fromkeys(["snoozed", "reschedule", "rule_once", "defer"], "later"),
}


def outcome_of(action: str) -> str:
    return _OUTCOME.get(action, "note")


def _payload_str(row: dict, key: str):
    pl = row.get("payload")
    v = pl.get(key) if isinstance(pl, dict) else None
    return v if isinstance(v, str) and v else None


def without_undone(rows: list) -> list:
    """判断を数える前に通す（apps/*/lib/decisionContract.ts の withoutUndone と同じ決まり・アイテム592）。

    取り消しの行（action=undone・payload.undo_of＝元の操作 ID）と、取り消された押下（payload.op_id が指されている行）の
    両方を除く。操作 ID を持たない行（ほかの画面の判断）はそのまま残す。
    """
    ops = {u for r in rows if r.get("action") == "undone" for u in [r.get("undo_of") or _payload_str(r, "undo_of")] if u}
    out = []
    for r in rows:
        if r.get("action") == "undone":
            continue
        op = r.get("op") or _payload_str(r, "op_id")
        if op and op in ops:
            continue
        out.append(r)
    return out


def coarse_source(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s in SOURCES:
        return s
    for prefix, to in (("slack", "slack"), ("loopware", "loopware"), ("dashboard", "dashboard"),
                       ("kurashift", "kurashift"), ("trade", "kurashift")):
        if s.startswith(prefix):
            return to
    return "script"


def contract_row(
    *,
    surface: str,
    action: str,
    source: str,
    target_type: str,
    target_id: str,
    employee: str | None = None,
    subject: str | None = None,
    note: str | None = None,
    ai_proposal: str | None = None,
    payload: dict[str, Any] | None = None,
    idem_key: str | None = None,
    now: float | None = None,
    final_text: str | None = None,
    decided_at: str | None = None,
) -> dict[str, Any]:
    """owner_decisions の1行（契約 v1）。ネットワーク不要。"""
    coarse = coarse_source(source)
    tid = (target_id or "-")[:200]
    minute = int((now if now is not None else time.time()) // 60)
    key = (idem_key or "").strip()[:200] or f"{coarse}:{surface}:{tid}:{action}:{minute}"
    pl: dict[str, Any] = dict(payload or {})
    pl["v"] = CONTRACT_VERSION
    pl["idem_key"] = key
    pl["outcome"] = outcome_of(action)
    if source and source != coarse:
        pl["source_detail"] = source[:60]
    row: dict[str, Any] = {
        "surface": surface,
        "action": action,
        "source": coarse,
        "employee": employee,
        "target_type": target_type,
        "target_id": tid,
        "subject": (subject or "")[:500] or None,
        "ai_proposal": (ai_proposal or "")[:4000] or None,
        "note": note,
        "payload": pl,
    }
    if final_text is not None:
        row["final_text"] = final_text[:8000]
    if decided_at:
        row["decided_at"] = decided_at
    return row


def log_owner_decision(
    *,
    surface: str,
    action: str,
    source: str,
    target_type: str,
    target_id: str,
    employee: str | None = None,
    subject: str | None = None,
    note: str | None = None,
    ai_proposal: str | None = None,
    payload: dict[str, Any] | None = None,
    idem_key: str | None = None,
    final_text: str | None = None,
    decided_at: str | None = None,
) -> bool:
    """Insert one row. Returns True if persisted (or already there), False on skip/soft-fail."""
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("owner_decisions soft-fail: supabase env missing", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        row = contract_row(
            surface=surface, action=action, source=source, target_type=target_type,
            target_id=target_id, employee=employee, subject=subject, note=note,
            ai_proposal=ai_proposal, payload=payload, idem_key=idem_key,
            final_text=final_text, decided_at=decided_at,
        )
        dup = (
            sb.table("owner_decisions").select("id")
            .eq("payload->>idem_key", row["payload"]["idem_key"]).limit(1).execute()
        )
        if getattr(dup, "data", None):
            return True
        res = sb.table("owner_decisions").insert(row).execute()
        if getattr(res, "data", None) is None and getattr(res, "error", None):
            print(f"owner_decisions soft-fail: {res.error}", file=sys.stderr)
            return False
        return True
    except Exception as e:  # noqa: BLE001 — soft-fail
        print(f"owner_decisions soft-fail: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# まとめて足す（既存行は変えない・idem_key がある行は飛ばす）
# ---------------------------------------------------------------------------

def supabase_client():
    """service_role の client。env が無ければ None（値は出さない）。"""
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    from supabase import create_client

    return create_client(url, key)


def existing_idem_keys(sb, keys: Iterable[str], chunk: int = 80) -> set[str]:
    keys = [k for k in dict.fromkeys(keys) if k]
    found: set[str] = set()
    for i in range(0, len(keys), chunk):
        part = keys[i:i + chunk]
        res = sb.table("owner_decisions").select("payload").in_("payload->>idem_key", part).execute()
        for row in getattr(res, "data", None) or []:
            k = ((row or {}).get("payload") or {}).get("idem_key")
            if k:
                found.add(k)
    return found


def insert_new_rows(sb, rows: list[dict[str, Any]], *, apply: bool) -> dict[str, int]:
    """rows のうち owner_decisions に無い idem_key だけ insert。apply=False なら数えるだけ。"""
    have = existing_idem_keys(sb, [r["payload"]["idem_key"] for r in rows]) if sb is not None else set()
    seen: set[str] = set()
    new: list[dict[str, Any]] = []
    for r in rows:
        k = r["payload"]["idem_key"]
        if k in have or k in seen:
            continue
        seen.add(k)
        new.append(r)
    if apply and new:
        for i in range(0, len(new), 100):
            sb.table("owner_decisions").insert(new[i:i + 100]).execute()
    return {"candidates": len(rows), "already": len(rows) - len(new), "new": len(new),
            "inserted": len(new) if apply else 0}


# ---------------------------------------------------------------------------
# CLI（全ボット共通の1行書き込み・ボット memory の判断表の取り込み）
# ---------------------------------------------------------------------------

SCOPE_ALIASES = {"once": "once", "今回だけ": "once", "standing": "standing", "基準": "standing", "次回も": "standing"}
# add で受けた古い書き方の読み替え。元の値は payload.scope_raw に残す
_CLI_SCOPE = {**SCOPE_ALIASES, "one_time": "once",
              **dict.fromkeys(["next_standard", "next", "次回基準", "always"], "standing")}
_EMPTY = {"", "-", "－", "―", "記載なし", "なし", "指定なし", "—"}


def _blank(v: str | None) -> str | None:
    v = (v or "").strip()
    return None if v in _EMPTY else v


def _scope(raw: str | None) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    for k, v in SCOPE_ALIASES.items():
        if raw.startswith(k):
            return v
    return None


def cli_scope(raw: str | None) -> tuple[dict[str, str], str | None]:
    """--scope から (payload に入れる分, 警告)。書き方が違っても判断は落とさず、分からない時は unknown で残す。"""
    s = (raw or "").strip()
    if not s:
        return {"scope": "unknown"}, "--scope が無いので unknown で書いた（再利用されない）。once か standing を付けて"
    if s in ("once", "standing"):
        return {"scope": s}, None
    if s in _CLI_SCOPE:
        return {"scope": _CLI_SCOPE[s], "scope_raw": s[:60]}, None
    return ({"scope": "unknown", "scope_raw": s[:60]},
            f"--scope の値「{s[:60]}」は分からないので unknown で書いた（再利用されない）。once か standing を付けて")


def valid_until_iso(raw: str) -> str:
    """期限。日付だけなら、その日の終わり（日本時間）まで。読めない形は ValueError。

    日付だけを残すと、読む側によって「その日の始まり」と「その日の終わり」に分かれるので、時刻まで書く。
    """
    s = (raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        d = date.fromisoformat(s)
        return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=JST).isoformat()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(:\d{2})?(Z|[+-]\d{2}:\d{2})", s)
    if not m:
        raise ValueError(f"期限が読めない（YYYY-MM-DD か、時差つきの ISO 時刻）: {s}")
    tz = "+00:00" if m.group(4) == "Z" else m.group(4)
    return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{m.group(3) or ':00'}{tz}").isoformat()


MISSION_KIND = "mission_conclusion"
# 論点の鍵＝親スレッドの ts:アイテム番号:論点（例 1700000000.000001:11:p1）
_MISSION_KEY = re.compile(r"\d{10}\.\d{6}:\d+:[a-z]\d+")


# その場の操作への了承（マージ・本番への適用など）。今の決定を選ぶ時に外すための印（payload.answer_kind）を付ける
_OP_VERB = r"(?:再?デプロイ|マージ|適用|反映|再起動|SQL|表の反映)(?:し|する)?|当て(?:る)?"
_OPERATION = re.compile(
    rf"(?:(?:[0-9]+[本件つ]とも|2つとも|全部|今すぐ|大佐が)\s*)?(?:{_OP_VERB})(?:(?:て|と|、|まで|進める|\s)*(?:{_OP_VERB}|登録し|登録する|実行))*(?:まで進める|てよい|てください|て)?")
_SHOW_AGAIN = re.compile(r"(?:もう一回|もう一度|再度|改めて|ブロックコードで).*(?:出|見せ|表示|出力|送っ|貼っ).*")
_KEEPS_RULE = re.compile(r"今後|以後|次回|毎回|いつも|次から|この種|同じ型")


def answer_kind(text: str | None) -> str | None:
    """中身の判断でない答えの印。operation＝マージしてよい、など／show_again＝もう一回出して、など。判断なら None。

    答えが2つ以上ある時は、全部が同じ種類の時だけ付ける（判断が混ざる行を落とさない）。今後の決まりが添えてあれば付けない。"""
    parts = [ln.rsplit("→", 1)[-1].strip() for ln in (text or "").splitlines() if ln.strip()]
    if not parts or any(_KEEPS_RULE.search(p) for p in parts):
        return None
    bare = [re.sub(r"\s*[（(][^（()）]*[)）]$", "", p).rstrip("。") for p in parts]
    if all(_OPERATION.fullmatch(p) for p in bare):
        return "operation"
    return "show_again" if all(len(p) <= 40 and _SHOW_AGAIN.fullmatch(p) for p in bare) else None


def valid_from_iso(raw: str) -> str:
    """使い始める日。日付だけなら、その日の始まり（日本時間）から。"""
    s = (raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        d = date.fromisoformat(s)
        return datetime(d.year, d.month, d.day, tzinfo=JST).isoformat()
    return valid_until_iso(s)


def conclusion_problem(args: argparse.Namespace) -> str | None:
    """ミッションの結論として足す時に足りない物。無ければ None（アイテム865）。"""
    if args.kind != MISSION_KIND:
        used = [n for n, v in (("--relayed-by", args.relayed_by), ("--prev-id", args.prev_id)) if v]
        return f"{'・'.join(used)} は --kind {MISSION_KIND} と一緒に使う" if used else None
    if args.target_type != "mission" or not _MISSION_KEY.fullmatch(args.target_id or ""):
        return "結論は --target-type mission --target-id <親スレッドのts>:<アイテム番号>:<論点 p1 など>"
    if cli_scope(args.scope)[0]["scope"] == "unknown":
        return "結論には --scope once か standing が要る"
    if not (args.relayed_by or "").strip():
        return "結論には --relayed-by（伝えた人。本人から直接なら なし）が要る"
    if (args.version > 1) != (args.prev_id is not None):
        return "2つ目からの版は --version 2（以上）と --prev-id <前の版の判断 ID> を一緒に渡す"
    return None


def cli_row(args: argparse.Namespace, *, now: float | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"entry": "cli", **cli_scope(args.scope)[0]}
    if getattr(args, "valid_until", None):
        payload["valid_until"] = valid_until_iso(args.valid_until)
    if _blank(getattr(args, "condition", None)):
        payload["condition"] = args.condition.strip()[:500]
    if getattr(args, "valid_from", None):
        payload["valid_from"] = valid_from_iso(args.valid_from)
    if args.origin:
        payload["origin"] = args.origin[:300]
    idem = args.idem_key or None
    if getattr(args, "kind", None) == MISSION_KIND:
        payload["kind"] = MISSION_KIND
        payload["relayed_by"] = args.relayed_by.strip()[:60]
        if args.prev_id:
            payload["prev_id"] = args.prev_id
        idem = idem or f"mission:{args.target_id}:v{args.version}"
    if not idem:
        digest = hashlib.sha1(f"{args.subject}\n{args.final_text}".encode("utf-8")).hexdigest()[:12]
        day = (datetime.fromtimestamp(now or time.time(), JST)).date().isoformat()
        idem = f"{args.surface}:{args.employee or '-'}:{day}:{digest}"
    row = contract_row(
        surface=args.surface, action=args.action, source=args.source,
        target_type=args.target_type, target_id=args.target_id or "-",
        employee=args.employee, subject=args.subject, note=_blank(args.reason),
        ai_proposal=_blank(args.ai_proposal), final_text=args.final_text,
        payload=payload, idem_key=idem, decided_at=args.decided_at, now=now,
    )
    if getattr(args, "review_on", None):
        row["review_on"] = args.review_on  # 見直し日の既存の列（jarvis_decisions_review_due.py が拾う）
    return row


# ---------------------------------------------------------------------------
# 取り消し（元の行は変えず、同じ件に action=revoke の行を足す）
# ---------------------------------------------------------------------------

_REVOKE_COLS = "id,decided_at,surface,action,target_type,target_id,subject,ai_proposal"


class RevokeError(ValueError):
    """取り消しの行を足せない。何も書いていない。"""


def _when(iso: str | None) -> datetime:
    """DB の時刻（小数秒の桁がまちまち）を読む。Python 3.9 でも通る形にそろえる。"""
    s = str(iso or "").strip().replace(" ", "T").replace("Z", "+00:00")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2})(?::?(\d{2}))?", s)
    if not m:
        raise RevokeError(f"時刻が読めない: {s}")
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    return datetime.fromisoformat(f"{m.group(1)}.{frac}{m.group(3)}:{m.group(4) or '00'}")


def fetch_revoke_target(sb, decision_id: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """取り消す元の行と、同じ件（同じ対象・同じ題目）の行。読むだけ。"""
    got = sb.table("owner_decisions").select(_REVOKE_COLS).eq("id", decision_id).limit(1).execute()
    rows = getattr(got, "data", None) or []
    if not rows:
        raise RevokeError(f"ID {decision_id} の判断が無い")
    o = rows[0]
    if not (o.get("subject") or "").strip():
        return o, []
    same = (sb.table("owner_decisions").select(_REVOKE_COLS).eq("target_type", o["target_type"])
            .eq("target_id", o["target_id"]).eq("subject", o["subject"])
            .order("id", desc=True).limit(200).execute())
    return o, getattr(same, "data", None) or []


def revoke_row(args: argparse.Namespace, original: dict[str, Any], same_case: list[dict[str, Any]],
               *, now: float | None = None) -> dict[str, Any]:
    """取り消しの行。入口・対象・題目・問いは元の行から写す（手で打つと別の件になるため）。"""
    oid = int(original["id"])
    if original.get("action") in ("revoke", "undone", "rule_revert"):
        raise RevokeError(f"ID {oid} は取り消しの行。取り消しの取り消しは、新しい判断として add で足す")
    if original.get("action") == "rule_accept":
        raise RevokeError(f"ID {oid} は採用済みの基準。取り消しは基準の画面から（rule_revert）")
    at = _when(args.decided_at) if args.decided_at else datetime.fromtimestamp(now or time.time(), JST)
    if at <= _when(original.get("decided_at")):
        raise RevokeError("取り消しの時刻が、元の判断より前")
    is_item = original.get("surface") == "orca_item"
    newer = [r for r in same_case
             if _when(r.get("decided_at")) > _when(original.get("decided_at"))
             and r.get("action") not in ("revoke", "comment")
             and (not is_item or (r.get("ai_proposal") or "") == (original.get("ai_proposal") or ""))]
    if newer:
        raise RevokeError(f"同じ件に新しい判断がある（ID {max(int(r['id']) for r in newer)}）。"
                          "古い方は置き換え済みなので、取り消すなら新しい方の ID を渡す")
    payload: dict[str, Any] = {"entry": "cli", "revokes": oid}
    if args.origin:
        payload["origin"] = args.origin[:300]
    row = contract_row(
        surface=original["surface"], action="revoke", source=args.source,
        target_type=original["target_type"], target_id=original["target_id"],
        employee=args.employee, note=_blank(args.reason), final_text=args.final_text,
        payload=payload, idem_key=args.idem_key or f"revoke:{oid}", decided_at=args.decided_at, now=now,
    )
    # 同じ件と分かるよう、切り詰めずにそのまま写す
    row["subject"], row["ai_proposal"] = original.get("subject"), original.get("ai_proposal")
    return row


def check_prev_version(sb, row: dict[str, Any], prev_id: int) -> None:
    """前の版と題目・対象が同じで、時刻が前でないか（同じ時刻は、記録だけを直す版。ID が後の方が今の版）。違うと上書きにならず、2つとも「今の決定」に見える。"""
    old, _ = fetch_revoke_target(sb, prev_id)
    if (old["target_type"], old["target_id"]) != (row["target_type"], row["target_id"]):
        raise RevokeError(f"ID {prev_id} は別の論点の行")
    if old.get("subject") != row["subject"]:
        raise RevokeError(f"題目が前の版と違う。同じ文にする: {old.get('subject')}")
    if row.get("decided_at") and _when(row["decided_at"]) < _when(old.get("decided_at")):
        raise RevokeError("決めた時刻が、前の版より前")


# ボット memory の判断表（markdown のテーブル）を読む
_COLS = {
    "date": ("日付", "date"),
    "subject": ("事項", "subject"),
    "ai_proposal": ("AI案", "ai案", "提案"),
    "final_text": ("松野さんの選択", "松野さんの言葉", "本人の選択", "答え", "選択", "判断"),
    "reason": ("述べた理由", "理由"),
    "target": ("対象",),
    "scope": ("今回だけ", "基準"),
    "origin": ("出どころ", "出典"),
}
_SKIP_FINAL = ("未回答", "未判断", "回答待ち")
_SKIP_SCOPE = ("提案", "検討中", "見送り")


def _bot_own_origin(origin: str) -> bool:
    """出どころが「ジョナサン判断」「大佐の返信」のようにボット側なら True（松野さんの判断ではない）。"""
    o = (origin or "").strip()
    if not o or any(w in o for w in ("松野", "回答", "チャット", "Home", "指摘", "依頼", "Slack", "通話")):
        return False
    return o.endswith("判断") or o.endswith("返信")


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _map_header(cells: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i, c in enumerate(cells):
        for key, names in _COLS.items():
            if key in out:
                continue
            if any(n in c for n in names):
                # 「基準／今回だけ」は scope。「AI案」より先に「提案」を拾わない
                if key == "ai_proposal" and ("今回" in c or "基準" in c):
                    continue
                if key == "final_text" and ("今回" in c or "基準" in c):
                    continue
                out[key] = i
                break
    return out


def _parse_date(raw: str, today: date) -> date | None:
    raw = raw.strip()
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", raw)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"(\d{1,2})/(\d{1,2})", raw)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        y = today.year if mo <= today.month else today.year - 1
        return date(y, mo, d)
    return None


def parse_decision_table(text: str, *, today: date | None = None,
                         include_unanswered: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """判断表の行を dict にする。戻り値 (rows, skipped の理由)。"""
    today = today or datetime.now(JST).date()
    rows: list[dict[str, Any]] = []
    skipped: list[str] = []
    header: dict[str, int] | None = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = _split_row(line)
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if header is None:
            h = _map_header(cells)
            if "subject" in h and "final_text" in h:
                header = h
            continue

        def get(key: str) -> str:
            i = header.get(key)  # type: ignore[union-attr]
            return cells[i] if i is not None and i < len(cells) else ""

        d = _parse_date(get("date"), today)
        subject, final = get("subject"), get("final_text")
        if not d or not _blank(subject) or not _blank(final):
            skipped.append(f"空・日付なし: {subject[:30]}")
            continue
        scope_raw = get("scope")
        if not include_unanswered and (final.startswith(_SKIP_FINAL) or scope_raw.startswith(_SKIP_SCOPE)):
            skipped.append(f"未回答・提案: {d.isoformat()} {subject[:30]}")
            continue
        origin = get("origin")
        if not include_unanswered and _bot_own_origin(origin):
            skipped.append(f"ボット自身の判断: {d.isoformat()} {subject[:30]}")
            continue
        m = re.search(r"アイテム\s*#?(\d+)", origin) or re.search(r"item[:#\s]*(\d+)", origin)
        rows.append({
            "date": d, "subject": subject, "final_text": final,
            "ai_proposal": _blank(get("ai_proposal")), "reason": _blank(get("reason")),
            "target": _blank(get("target")), "scope_raw": _blank(scope_raw), "scope": _scope(scope_raw),
            "origin": _blank(origin), "item": m.group(1) if m else None,
        })
    return rows, skipped


def file_rows(parsed: list[dict[str, Any]], *, employee: str, surface: str, path: str) -> list[dict[str, Any]]:
    out = []
    for p in parsed:
        digest = hashlib.sha1(f"{p['subject']}\n{p['final_text']}".encode("utf-8")).hexdigest()[:12]
        payload: dict[str, Any] = {"entry": "from_file", "file": Path(path).name}
        for k in ("scope", "scope_raw", "origin", "target"):
            if p.get(k):
                payload[k] = p[k]
        out.append(contract_row(
            surface=surface, action="decide", source="owner",
            target_type="item" if p["item"] else "memo", target_id=p["item"] or (p["target"] or "-"),
            employee=employee, subject=p["subject"], note=p["reason"], ai_proposal=p["ai_proposal"],
            final_text=p["final_text"], payload=payload,
            idem_key=f"file:{employee}:{p['date'].isoformat()}:{digest}",
            decided_at=datetime(p["date"].year, p["date"].month, p["date"].day, 12, 0, tzinfo=JST).isoformat(),
        ))
    return out


def _load_env_file() -> None:
    """~/git-repos/.env.jarvis_private を読む（値は出さない・既にある env は上書きしない）。"""
    for f in (Path.home() / "git-repos/.env.jarvis_private", Path(__file__).resolve().parents[1] / ".env.jarvis_private"):
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.replace("export ", "").strip()
            if k.startswith("JARVIS_SUPABASE_") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")
        return


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="owner_decisions に松野さんの判断を1行足す（AI を呼ばない）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="1件足す（同じターンで）")
    a.add_argument("--surface", default="orca_chat", help="orca_chat / orca_item / commute_voice / slack_feedback …")
    a.add_argument("--source", default="owner")
    a.add_argument("--action", default="decide", help="ふつうは省く。取り消しは revoke（--revoke-id と一緒に）")
    a.add_argument("--employee", required=True, help="受けたボット名（例 001DX・AI教育_ジョナサン）")
    a.add_argument("--subject", default=None, help="事項（必須。取り消しの時は元の行から写すので要らない）")
    a.add_argument("--final-text", required=True, help="松野さんの言葉そのまま")
    a.add_argument("--ai-proposal", default=None, help="AI案（無ければ省く）")
    a.add_argument("--reason", default=None, help="本人が述べた理由だけ。無ければ省く（補作しない）")
    a.add_argument("--scope", default=None, nargs="?",
                   help="once（今回だけ） / standing（次回基準）。無い時・ほかの値は unknown で書き、警告を出す（再利用されない）")
    a.add_argument("--valid-until", default=None,
                   help="期限。YYYY-MM-DD（その日の終わりまで・日本時間）か時差つき ISO 時刻。本人が言った時だけ")
    a.add_argument("--condition", default=None, help="条件。本人が言った時だけ（補作しない）")
    a.add_argument("--valid-from", default=None, help="使い始める日。書き方は --valid-until と同じ（日付だけなら、その日の始まりから）")
    a.add_argument("--review-on", default=None, help="見直し日 YYYY-MM-DD")
    a.add_argument("--kind", default=None, choices=[MISSION_KIND], help="ミッションを締める時の結論の行")
    a.add_argument("--relayed-by", default=None, help="結論を伝えた人（寿限無など）。本人から直接なら なし")
    a.add_argument("--version", type=int, default=1, help="結論の版。言葉が変わったら 2 から")
    a.add_argument("--prev-id", type=int, default=None, help="前の版の判断 ID（題目は前の版と同じにする）")
    a.add_argument("--revoke-id", type=int, default=None, help="取り消す判断の ID（--action revoke と一緒に）")
    a.add_argument("--target-type", default="chat")
    a.add_argument("--target-id", default=None, help="アイテム番号など")
    a.add_argument("--origin", default=None, help="出どころ（チャット名など）")
    a.add_argument("--decided-at", default=None, help="ISO 時刻（省略時は今）")
    a.add_argument("--idem-key", default=None)
    a.add_argument("--dry-run", action="store_true", help="書かずに行を表示")

    f = sub.add_parser("import", help="ボット memory の判断表（markdown）を取り込む")
    f.add_argument("--from-file", required=True)
    f.add_argument("--employee", required=True)
    f.add_argument("--surface", default="orca_chat")
    f.add_argument("--since", default=None, help="YYYY-MM-DD 以降だけ")
    f.add_argument("--include-unanswered", action="store_true", help="未回答・提案の行も入れる（ふつうは入れない）")
    f.add_argument("--apply", action="store_true", help="実際に書く（無ければ dry-run）")

    args = ap.parse_args(argv)
    revoking = args.cmd == "add" and args.action == "revoke"
    if args.cmd == "add":
        if revoking != (args.revoke_id is not None):
            ap.error("取り消しは --action revoke と --revoke-id <判断の ID> を一緒に渡す")
        if revoking and (args.valid_until or args.condition):
            ap.error("取り消しの行に --valid-until・--condition は付けられない")
        if revoking and (args.valid_from or args.review_on or args.kind):
            ap.error("取り消しの行に --valid-from・--review-on・--kind は付けられない")
        problem = None if revoking else conclusion_problem(args)
        if problem:
            ap.error(problem)
        if not revoking and not _blank(args.subject):
            ap.error("--subject（事項）が要る")
        try:
            if args.valid_until:
                valid_until_iso(args.valid_until)
            if args.valid_from:
                valid_from_iso(args.valid_from)
            if args.review_on:
                args.review_on = date.fromisoformat(args.review_on).isoformat()
        except ValueError as e:
            ap.error(str(e))
    _load_env_file()

    if args.cmd == "add":
        if revoking:
            sb = supabase_client()
            if sb is None:
                print("owner_decisions: supabase env missing", file=sys.stderr)
                return 2
            try:
                original, same = fetch_revoke_target(sb, args.revoke_id)
                row = revoke_row(args, original, same)
            except RevokeError as e:
                print(f"owner_decisions: 取り消しを足していない: {e}", file=sys.stderr)
                return 2
            if not (original.get("subject") or "").strip():
                print("注意: 元の行に題目が無い。読む側は payload.revokes の ID でだけ取り消しと分かる", file=sys.stderr)
        else:
            row = cli_row(args)
            warning = cli_scope(args.scope)[1]
            if warning:
                print(warning, file=sys.stderr)
        if args.dry_run:
            print(json.dumps(row, ensure_ascii=False, indent=1))
            return 0
        sb = supabase_client()
        if sb is None:
            print("owner_decisions: supabase env missing", file=sys.stderr)
            return 2
        if not revoking and args.prev_id:
            try:
                check_prev_version(sb, row, args.prev_id)
            except RevokeError as e:
                print(f"owner_decisions: 新しい版を足していない: {e}", file=sys.stderr)
                return 2
        r = insert_new_rows(sb, [row], apply=True)
        print("owner_decisions: 足した" if r["inserted"] else "owner_decisions: 同じ行が既にある（足さない）")
        return 0

    text = Path(args.from_file).expanduser().read_text(encoding="utf-8")
    parsed, skipped = parse_decision_table(text, include_unanswered=args.include_unanswered)
    if args.since:
        since = date.fromisoformat(args.since)
        parsed = [p for p in parsed if p["date"] >= since]
    rows = file_rows(parsed, employee=args.employee, surface=args.surface, path=args.from_file)
    sb = supabase_client()
    if sb is None and args.apply:
        print("owner_decisions: supabase env missing", file=sys.stderr)
        return 2
    r = insert_new_rows(sb, rows, apply=args.apply) if sb is not None else {
        "candidates": len(rows), "already": 0, "new": len(rows), "inserted": 0}
    mode = "apply" if args.apply else "dry-run"
    print(f"[{mode}] 表の行 {len(rows)}・既にある {r['already']}・新規 {r['new']}・書いた {r['inserted']}・飛ばした {len(skipped)}")
    if not args.apply:
        for p in parsed[:50]:
            print(f"  {p['date']} {p['subject'][:30]} → {p['final_text'][:40]}"
                  f"{' [item ' + p['item'] + ']' if p['item'] else ''}")
        for s in skipped[:20]:
            print(f"  飛ばす: {s}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
