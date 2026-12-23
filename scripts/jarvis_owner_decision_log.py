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


def cli_row(args: argparse.Namespace, *, now: float | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"entry": "cli"}
    if args.scope:
        payload["scope"] = SCOPE_ALIASES.get(args.scope, args.scope)
    if args.origin:
        payload["origin"] = args.origin[:300]
    idem = args.idem_key or None
    if not idem:
        digest = hashlib.sha1(f"{args.subject}\n{args.final_text}".encode("utf-8")).hexdigest()[:12]
        day = (datetime.fromtimestamp(now or time.time(), JST)).date().isoformat()
        idem = f"{args.surface}:{args.employee or '-'}:{day}:{digest}"
    return contract_row(
        surface=args.surface, action=args.action, source=args.source,
        target_type=args.target_type, target_id=args.target_id or "-",
        employee=args.employee, subject=args.subject, note=_blank(args.reason),
        ai_proposal=_blank(args.ai_proposal), final_text=args.final_text,
        payload=payload, idem_key=idem, decided_at=args.decided_at, now=now,
    )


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
    a.add_argument("--action", default="decide")
    a.add_argument("--employee", required=True, help="受けたボット名（例 001DX・AI教育_ジョナサン）")
    a.add_argument("--subject", required=True, help="事項")
    a.add_argument("--final-text", required=True, help="松野さんの言葉そのまま")
    a.add_argument("--ai-proposal", default=None, help="AI案（無ければ省く）")
    a.add_argument("--reason", default=None, help="本人が述べた理由だけ。無ければ省く（補作しない）")
    a.add_argument("--scope", default=None, help="once（今回だけ） / standing（次回基準）")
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
    _load_env_file()

    if args.cmd == "add":
        row = cli_row(args)
        if args.dry_run:
            print(json.dumps(row, ensure_ascii=False, indent=1))
            return 0
        sb = supabase_client()
        if sb is None:
            print("owner_decisions: supabase env missing", file=sys.stderr)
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
