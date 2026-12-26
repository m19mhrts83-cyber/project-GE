#!/usr/bin/env python3
"""Jarvis: triage_items の pending（kind=mail）と Gmail の送信済み（SENT）を突き合わせ、返信済みの行を sent にする。

背景（2026-12-12・アイテム372）: Slack／Orca の承認カードで承認して返信を送っても、Dashboard の
triage_items は pending のまま残ることがある（画面の送信ボタンを通らない送信は status が変わらない）。
取り込み（jarvis_gha_gmail_triage.py）の後段で、admin の送信済みと照合して閉じる。

照合の決まり（自信が無い物は変えずにログだけ）:
  1. gmail_thread_id がある行: 同じスレッドに「受信より後」で、To/Cc に受信元（from_email）を含む送信済みがあれば sent（via=thread）
     転送（件名 Fwd:／転送:）の送信は数えない
  2. gmail_thread_id が null の行: 件名（Re:／Fwd: を除く）が同じ、かつ宛先に受信元（from_email）を含み、
     受信より後の送信済みが「ちょうど1スレッド」のときだけ sent（via=subject_to）。
     2スレッド以上・宛先違い・受信元が空なら何もせずログ（ambiguous）
  3. 閉じるのは status=pending の行だけ。draft_text や payload の他の値は消さない
  4. 閉じた行に、取込の経路が違う同じメールの pending の行（双子・jarvis_mail_twin.same_mail_twin）が
     あれば、それも sent にする（payload.slack_ma_twin_closed に閉じた行の id。2026-12-27・アイテム660）

  python scripts/jarvis_triage_sent_match.py --dry-run     # 本番の表は読むだけ・何も書かない
  python scripts/jarvis_triage_sent_match.py --push        # 一致した行を sent にする

Gmail は読み取りのみ（送信しない）。止める: JARVIS_TRIAGE_SENT_MATCH_DISABLE=1
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
LOG = "# sent_match"
_PREFIX_RE = re.compile(r"^\s*((re|fw|fwd|返信|転送)\s*[:：]\s*)+", re.I)
_ADDR_RE = re.compile(r"[\w.+\-']+@[\w\-]+(?:\.[\w\-]+)+")
SLACK = timedelta(0)  # 受信より前の自分の送信を「後」と数えない（received_at は分単位に切り捨て済み）
_FWD_RE = re.compile(r"^\s*(fw|fwd|転送)\s*[:：]", re.I)


def is_forward(subject: str) -> bool:
    """転送（Fwd:／転送:）の送信。Todoist 取り込み・税理士への転送などで返信とは数えない。"""
    return bool(_FWD_RE.match(subject or ""))


def norm_subject(subject: str) -> str:
    s = _PREFIX_RE.sub("", subject or "")
    return re.sub(r"[\s　]+", "", s).lower()


def addrs(text: str) -> set[str]:
    return {a.lower() for a in _ADDR_RE.findall(text or "")}


def parse_received(text: str | None) -> datetime | None:
    """triage_items.received_at（JST の「YYYY/MM/DD HH:MM」）→ aware datetime。"""
    m = re.match(r"\s*(\d{4})[/-](\d{1,2})[/-](\d{1,2})[ T](\d{1,2}):(\d{2})", str(text or ""))
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups())
    return datetime(y, mo, d, h, mi, tzinfo=JST)


def match_row(row: dict[str, Any], sent: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None, str]:
    """1 行を判定 → (結果, 一致した送信済み, 理由)。結果は matched / ambiguous / none。

    sent の要素: {id, thread_id, at(aware datetime), to(set), subject}
    """
    recv = parse_received(row.get("received_at"))
    if recv is None:
        return "none", None, "received_at を読めない"
    later = [s for s in sent if s["at"] >= recv - SLACK and not is_forward(s["subject"])]
    tid = str(row.get("gmail_thread_id") or "")
    if tid:
        in_thread = [s for s in later if s["thread_id"] == tid]
        if not in_thread:
            return "none", None, "同スレッドに送信済みなし"
        frm_t = addrs(str(row.get("from_email") or ""))
        # 同じスレッドでも、受信元に宛てた送信だけを返信と数える（第三者への共有・転送では閉じない）
        hits = sorted((s for s in in_thread if s["to"] & frm_t), key=lambda s: s["at"]) if frm_t else []
        if hits:
            return "matched", hits[0], "thread"
        return "ambiguous", None, "同スレッドに送信済みはあるが宛先に受信元がない（転送等の可能性）"

    subj = norm_subject(str(row.get("subject") or ""))
    frm = str(row.get("from_email") or "").strip().lower()
    frm_addrs = addrs(frm)
    if not subj or not frm_addrs:
        return "none", None, "thread_id が無く件名か受信元が空で照合できない"
    same_subj = [s for s in later if norm_subject(s["subject"]) == subj]
    if not same_subj:
        return "none", None, "同じ件名の送信済みなし"
    to_hit = [s for s in same_subj if s["to"] & frm_addrs]
    if not to_hit:
        return "ambiguous", None, "件名は同じだが宛先に受信元がない"
    threads = {s["thread_id"] for s in to_hit}
    if len(threads) != 1:
        return "ambiguous", None, f"同じ件名・宛先の送信済みが {len(threads)} スレッドある"
    return "matched", sorted(to_hit, key=lambda s: s["at"])[0], "subject_to"


def fetch_sent(service: Any, days: int, max_n: int = 300) -> list[dict[str, Any]]:
    """admin の送信済み（SENT）を新しい順に読む（読み取りのみ）。"""
    out: list[dict[str, Any]] = []
    page = None
    while len(out) < max_n:
        r = (
            service.users()
            .messages()
            .list(userId="me", labelIds=["SENT"], q=f"newer_than:{max(1, days)}d", maxResults=100, pageToken=page)
            .execute()
        )
        for m in r.get("messages") or []:
            full = (
                service.users()
                .messages()
                .get(userId="me", id=m["id"], format="metadata", metadataHeaders=["To", "Cc", "Subject"])
                .execute()
            )
            h = {x["name"].lower(): x["value"] for x in full.get("payload", {}).get("headers", [])}
            out.append(
                {
                    "id": full["id"],
                    "thread_id": full.get("threadId") or "",
                    "at": datetime.fromtimestamp(int(full.get("internalDate") or 0) / 1000, tz=timezone.utc).astimezone(JST),
                    "to": addrs(h.get("to", "")) | addrs(h.get("cc", "")),
                    "subject": h.get("subject", ""),
                }
            )
        page = r.get("nextPageToken")
        if not page:
            break
    return out


def fetch_pending(sb: Any, limit: int = 500) -> list[dict[str, Any]]:
    r = (
        sb.table("triage_items")
        .select("id,subject,received_at,from_email,gmail_thread_id,payload,account,lane,kind,original_body,gmail_message_id")
        .eq("status", "pending")
        .eq("kind", "mail")
        .eq("account", "admin")
        .limit(limit)
        .execute()
    )
    return list(r.data or [])


def run(rows: list[dict[str, Any]], sent: list[dict[str, Any]], *, sb: Any = None, push: bool = False) -> dict[str, int]:
    from jarvis_mail_twin import close_pending_twins

    stat = {"checked": len(rows), "matched": 0, "ambiguous": 0, "closed": 0, "twins_closed": 0}
    now = datetime.now(JST).isoformat(timespec="seconds")
    for row in rows:
        res, hit, why = match_row(row, sent)
        rid = row.get("id")
        if res == "ambiguous":
            stat["ambiguous"] += 1
            print(f"{LOG} ambiguous id={rid}: {why}（変えない）", file=sys.stderr)
            continue
        if res != "matched" or hit is None:
            continue
        stat["matched"] += 1
        print(f"{LOG} matched id={rid} via={why} sent_message={hit['id']} {'(dry-run)' if not push else ''}", file=sys.stderr)
        if not push or sb is None:
            continue
        payload = dict(row.get("payload") or {})
        payload.update({"sent_match_at": now, "sent_match_via": why, "sent_match_message_id": hit["id"]})
        upd = (
            sb.table("triage_items")
            .update({"status": "sent", "payload": payload, "updated_at": now})
            .eq("id", rid)
            .eq("status", "pending")  # 画面で先に閉じた行は触らない
            .execute()
        )
        if upd.data:
            stat["closed"] += 1
            # 同じメールの別の行（GHA / Mac の取込の双子）も「返信した」にする（アイテム660）
            stat["twins_closed"] += len(
                close_pending_twins(sb, row, status="sent", action="sent_match", source="sent_match", now=now)
            )
    return stat


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="読むだけ（既定）。一致をログに出す")
    ap.add_argument("--push", action="store_true", help="一致した行を sent にする")
    ap.add_argument("--days", type=int, default=14, help="送信済みを見る日数")
    args = ap.parse_args(argv)
    if os.environ.get("JARVIS_TRIAGE_SENT_MATCH_DISABLE") == "1":
        print(f"{LOG}: disabled")
        return 0
    if args.push and args.dry_run:
        ap.error("--push と --dry-run は同時に使えない")

    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_triage_gmail_read_catchup import gmail_service, sb_client

    sb = sb_client()
    rows = fetch_pending(sb)
    sent = fetch_sent(gmail_service("token_livingsupport.json"), args.days)
    stat = run(rows, sent, sb=sb, push=args.push)
    print(f"{LOG} {stat} sent_read={len(sent)} push={bool(args.push)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
