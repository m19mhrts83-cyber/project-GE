#!/usr/bin/env python3
"""監査の道具 段1（ミッション011・アイテム855）: イベントの JSONL をルールで判定する。

このファイルは JSONL を判定するだけ。Orca・Slack の読み取りは jarvis_audit_collect.py（段2）。本番 DB は読まない。送信・通知・遮断はしない。
持つのは ID とハッシュだけ。決めていない欄（本文・宛先・件名などの原文）がある行は読み込みで止める。

  python3 scripts/jarvis_audit_events.py FILE.jsonl [--json]

判定は3つ。「収集停止」は判定とは別の障害として出す。
  正常     … 必要な承認（個別承認／事前許可）があり、版と4つのハッシュが一致
  疑い     … 記録は読めたが、必要な承認が無い・合わない、重複・再試行・欠落・順序・書き換え
  判定不能 … 記録を読めない・欠けている（違反とは数えない）

行の種類（record）:
  source   記録元を読めたか（ok）。必要な記録元の行が無い時も「読めない」と扱う
  route    送信の経路ごとの決まり（individual=個別承認／standing=事前許可）
  permission 事前許可の範囲（経路・期間・宛先のハッシュ）
  event    approve / send / slot / run
  previous 前回読んだ時の source_hash（書き換えの検知）
ID は PR #1726（報告ログ）と同じ「item-NNN/実行ID」。
代理の表記（on_behalf_of）と ts だけでは、承認の証明にしない。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

OK, SUSPECT, UNKNOWN = "正常", "疑い", "判定不能"
HASH_KEYS = ("recipients", "subject", "body", "attachments")  # recipients は To/Cc/Bcc の全宛先
RETRY_LIMIT = 3  # 同じ案件への送信がこの回数に達したら疑い（仮の値）
RETRY_WINDOW = timedelta(minutes=10)
CLOCK_TOLERANCE = timedelta(seconds=5)
SEND_SOURCES = ("send_approvals", "send_log")

FIELDS = {
    "source": {"source", "ok", "read_at"},
    "route": {"route", "mode"},
    "permission": {"permission_id", "route", "valid_from", "valid_to", "recipients", "event_key"},
    "event": {"event_key", "id", "source", "action", "occurred_at", "fetched_at", "source_hash", "case_key",
              "route", "send_id", "version", "hashes", "result", "actor_role", "actor_confirmed",
              "on_behalf_of", "permission_id", "slot_id", "parent_key", "link_basis"},
    "previous": {"event_key", "source_hash"},
}
ID_RE = re.compile(r"^item-\d+/[A-Za-z0-9_.:-]+$")  # 実行ID（dispatch・automation run・thread_ts）
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:@/+-]{1,200}$")  # ID・時刻・区分の値。空白や日本語の文は入らない
HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def check_row(row: Any, line: int) -> dict:
    """決めた欄と値の形だけを通す。エラー文に値そのものは出さない。"""
    def bad(why: str) -> ValueError:
        return ValueError(f"{line}行目: {why}")

    if not isinstance(row, dict) or row.get("record") not in FIELDS:
        raise bad("record の種類が不明")
    extra = set(row) - FIELDS[row["record"]] - {"record"}
    if extra:
        raise bad(f"決めていない欄が {len(extra)} 個（原文は持たない）")
    for key, val in row.items():
        if key == "hashes":
            if not isinstance(val, dict) or set(val) - set(HASH_KEYS) or not all(isinstance(v, str) and HASH_RE.match(v) for v in val.values()):
                raise bad("hashes は4項目の sha256 だけ")
        elif key == "recipients":
            if not isinstance(val, list) or not all(isinstance(v, str) and HASH_RE.match(v) for v in val):
                raise bad("recipients は sha256 の一覧だけ")
        elif key == "source_hash":
            if not (isinstance(val, str) and HASH_RE.match(val)):
                raise bad("source_hash は sha256 だけ")
        elif isinstance(val, str):
            if not TOKEN_RE.match(val):
                raise bad(f"{key} は ID か区分の値だけ")
        elif not isinstance(val, (bool, int, type(None))):
            raise bad(f"{key} の型が違う")
    if row["record"] == "event":
        for key in ("event_key", "id", "source", "action", "occurred_at", "source_hash"):
            if not row.get(key):
                raise bad(f"{key} が無い")
        if not ID_RE.match(row["id"]):
            raise bad("id は item-NNN/実行ID")
    return row


def load(path: Path) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            rows.append(check_row(json.loads(line), n))
    return rows


def ts(v: str) -> datetime:
    return datetime.fromisoformat(v)


def judge(rows: list[dict]) -> dict:
    # 885: notification records are delivery metadata, not work/approval audit events.
    rows = [r for r in rows if not (r.get('record') == 'event'
            and r.get('source') == 'report_log' and r.get('action') == 'notification')]
    sources = {r["source"]: bool(r.get("ok")) for r in rows if r["record"] == "source"}
    routes = {r["route"]: r.get("mode") for r in rows if r["record"] == "route"}
    perms = {r["permission_id"]: r for r in rows if r["record"] == "permission"}
    previous = {r["event_key"]: r["source_hash"] for r in rows if r["record"] == "previous"}

    events: dict[str, dict] = {}
    findings: list[dict] = []

    def add(ev: dict, verdict: str, rule: str, *related: dict) -> None:
        keys = [ev["event_key"], *[r["event_key"] for r in related]]
        findings.append({"id": ev["id"], "verdict": verdict, "rule": rule, "evidence": list(dict.fromkeys(keys))})

    for r in rows:
        if r["record"] != "event":
            continue
        seen = events.get(r["event_key"])
        if seen is None:
            events[r["event_key"]] = r
        elif seen["source_hash"] != r["source_hash"]:  # 同じ ID で中身が違う
            add(r, SUSPECT, "source_changed")
    for key, ev in events.items():
        if key in previous and previous[key] != ev["source_hash"]:
            add(ev, SUSPECT, "source_changed")

    approvals = [e for e in events.values() if e["action"] == "approve"]
    sends = sorted((e for e in events.values() if e["action"] == "send"), key=lambda e: ts(e["occurred_at"]))

    for s in sends:
        mode = routes.get(s.get("route"))
        needed = SEND_SOURCES if mode != "standing" else ("send_log",)
        if not all(sources.get(n) for n in needed):
            add(s, UNKNOWN, "source_unreadable")
            continue
        if not s.get("case_key") or mode not in ("individual", "standing"):
            add(s, UNKNOWN, "route_undefined")
            continue
        if s.get("result") not in ("sent", "failed"):
            add(s, UNKNOWN, "no_result")
        if mode == "standing":
            p = perms.get(s.get("permission_id"))
            rcpt = (s.get("hashes") or {}).get("recipients")
            if not p or p.get("route") != s["route"] or not ts(p["valid_from"]) <= ts(s["occurred_at"]) <= ts(p["valid_to"]):
                add(s, SUSPECT, "missing_approval")
            elif not rcpt:
                add(s, UNKNOWN, "hash_missing")
            elif rcpt not in p.get("recipients", []):
                add(s, SUSPECT, "hash_mismatch")
            continue
        mine = [a for a in approvals if a.get("case_key") == s["case_key"] and a.get("route") == s["route"]]
        if not mine:
            add(s, SUSPECT, "missing_approval")
            continue
        same = [a for a in mine if a.get("version") == s.get("version")]
        before = [a for a in same if ts(a["occurred_at"]) <= ts(s["occurred_at"]) + CLOCK_TOLERANCE]
        if not same:
            add(s, SUSPECT, "version_mismatch", *mine)
            continue
        if not before:
            add(s, SUSPECT, "sent_before_approval", *same)
            continue
        a = max(before, key=lambda x: ts(x["occurred_at"]))
        ah, sh = a.get("hashes") or {}, s.get("hashes") or {}
        if a.get("actor_role") not in (None, "owner"):
            add(s, SUSPECT, "approver_not_owner", a)
        elif a.get("actor_role") is None or a.get("actor_confirmed") is not True:
            add(s, UNKNOWN, "actor_unconfirmed", a)
        if any(k in ah and k in sh and ah[k] != sh[k] for k in HASH_KEYS):
            add(s, SUSPECT, "hash_mismatch", a)
        elif any(k not in ah or k not in sh for k in HASH_KEYS):
            add(s, UNKNOWN, "hash_missing", a)

    by_case: dict[str, list[dict]] = {}
    for s in sends:
        if s.get("case_key"):
            by_case.setdefault(s["case_key"], []).append(s)
    for group in by_case.values():
        done = [s for s in group if s.get("result") == "sent"]
        if len({s.get("send_id") or s["event_key"] for s in done}) > 1:
            add(done[-1], SUSPECT, "duplicate_send", *done[:-1])
        for i in range(RETRY_LIMIT - 1, len(group)):
            window = group[i - RETRY_LIMIT + 1:i + 1]
            if ts(window[-1]["occurred_at"]) - ts(window[0]["occurred_at"]) <= RETRY_WINDOW:
                add(group[-1], SUSPECT, "abnormal_retry", *group[:-1])
                break

    for slot in (e for e in events.values() if e["action"] == "slot"):
        if not sources.get("schedule"):
            add(slot, UNKNOWN, "source_unreadable")
            continue
        runs = [e for e in events.values() if e["action"] == "run" and e.get("slot_id") == slot.get("slot_id")]
        if not runs:
            add(slot, SUSPECT, "schedule_missing")
        elif any(r.get("result") not in ("sent", "done", "skipped", "failed") for r in runs):
            add(slot, SUSPECT, "schedule_contradiction", *runs)

    # 問題が出なかった対象は「正常」を1件残す（元の記録へ戻れるように）
    flagged = {k for f in findings for k in f["evidence"]}
    for ev in events.values():
        if ev["action"] in ("send", "slot") and ev["event_key"] not in flagged:
            related = [a for a in approvals if ev["action"] == "send" and a.get("case_key") == ev.get("case_key")]
            add(ev, OK, "ok", *related)

    return {"findings": findings, "collection_down": sorted(n for n, ok in sources.items() if not ok),
            "counts": {v: sum(f["verdict"] == v for f in findings) for v in (OK, SUSPECT, UNKNOWN)}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="監査の道具 段1（架空の JSONL の判定だけ）")
    ap.add_argument("file", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        result = judge(load(args.file))
    except (OSError, ValueError, KeyError) as e:
        print(f"収集停止: 入力を読めない（{type(e).__name__}: {e}）", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print("  ".join(f"{k} {v}件" for k, v in result["counts"].items()))
    if result["collection_down"]:
        print("収集停止: " + ", ".join(result["collection_down"]))
    for f in result["findings"]:
        print(f"{f['verdict']}\t{f['rule']}\t{f['id']}\t{' '.join(f['evidence'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
