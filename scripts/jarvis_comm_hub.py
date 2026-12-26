#!/usr/bin/env python3
"""コミュニケーション台帳（comm hub）— 共通ライブラリ＋CLI（Phase 0）。

設計: Claude Doc「コミュニケーション集約DB 設計案」（2026-11-03 松野さん承認）
migration: apps/jarvis-dashboard/supabase/migrations/20261104_comm_hub.sql

台帳は「書き足すだけ」。失敗しても既存の流れ（triage_items 等）は止めない。

  # 名簿（連絡先一覧.yaml → comm_parties）
  python scripts/jarvis_comm_hub.py sync-parties --dry-run
  python scripts/jarvis_comm_hub.py sync-parties --apply

  # 過去分（26_パートナー社への相談/*/5.やり取り.md → comm_items）
  python scripts/jarvis_comm_hub.py backfill-md --dry-run [--folder 102_ミニテック]
  python scripts/jarvis_comm_hub.py backfill-md --apply

  # 確認（分類で絞る＋日本語キーワード）
  python scripts/jarvis_comm_hub.py dedupe --dry-run   # 二重記載の整理（--apply で削除）
  python scripts/jarvis_comm_hub.py link-pending --dry-run   # /partner の未返信を台帳へつなぐ（--apply）
  python scripts/jarvis_comm_hub.py search --party partner:P102_ミニテック --query エアコン

  # メール（パートナー以外）: 要確認→inquiry、自分の送信→self（中身は jarvis_comm_hub_mail.py）
  python scripts/jarvis_comm_hub.py ingest-mail-triage --days 14 --apply
  python scripts/jarvis_comm_hub.py ingest-mail-sent --account admin --account estate --days 3 --apply
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

PARTNER_BASE_REL = "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
CONTACT_REL = f"{PARTNER_BASE_REL}/000_共通/連絡先一覧.yaml"
REPO_PARTNER_BASE = REPO / "215_kamiooya" / "C2_ルーティン作業" / "26_パートナー社への相談"

# フォルダ番号の百の位（連絡先一覧.yaml の採番ルール）→ comm_parties.kind
KIND_BY_HUNDREDS = {
    "1": "mgmt",
    "2": "repair",
    "3": "insurance",
    "5": "finance",
    "6": "tenant",
    "7": "learning",
    "8": "club",
    "9": "agency",
}

CHUNK = 200
BODY_MAX = 8000


# ------------------------------------------------------------------ parties


def party_id_for_folder(folder: str) -> str:
    return f"partner:{folder.strip()}"


def kind_for_folder(folder: str) -> str:
    m = re.match(r"^\D*(\d)", folder or "")
    return KIND_BY_HUNDREDS.get(m.group(1), "other") if m else "other"


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [str(v).strip()]


def party_row(p: dict[str, Any], *, now: str) -> dict[str, Any] | None:
    folder = str(p.get("folder") or "").strip()
    if not folder:
        return None
    chat_ids: dict[str, Any] = {}
    for k in (
        "chatwork_room_id",
        "chatwork_rooms",
        "line_group_chat_mid",
        "line_direct_chat_mid",
        "phones",
    ):
        v = p.get(k)
        if v not in (None, "", [], {}):
            chat_ids[k] = v
    return {
        "party_id": party_id_for_folder(folder),
        "kind": kind_for_folder(folder),
        "name": str(p.get("name") or folder).strip(),
        "partner_folder": folder,
        "emails": [e.lower() for e in _as_list(p.get("emails"))],
        "email_domains": [d.lower() for d in _as_list(p.get("email_domains"))],
        "chat_ids": chat_ids,
        # 2026-11-03 松野さん: 「必ず確認」は今の連絡先一覧すべて
        "must_check": True,
        "source": "contact_yaml",
        "active": True,
        "payload": {
            k: p.get(k)
            for k in ("contact", "line", "to_name_hints")
            if p.get(k) not in (None, "", [])
        },
        "synced_at": now,
    }


def load_contact_partners(path: Path | None = None) -> list[dict[str, Any]]:
    import yaml

    if path is None:
        path = resolve_contact_yaml()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    partners = data.get("partners") if isinstance(data, dict) else None
    return [p for p in (partners or []) if isinstance(p, dict)]


def resolve_contact_yaml() -> Path:
    """OneDrive（Graph → ローカル）→ リポジトリ内コピーの順。"""
    try:
        from jarvis_onedrive_graph import graph_configured, read_file

        if graph_configured():
            tmp = Path(tempfile.mkdtemp(prefix="comm_hub_")) / "連絡先一覧.yaml"
            tmp.write_bytes(read_file("onedrive", CONTACT_REL))
            return tmp
    except Exception as e:  # noqa: BLE001
        print(f"# contact graph skip: {e}", file=sys.stderr)
    local = Path.home() / "Library/CloudStorage/OneDrive-個人用" / CONTACT_REL
    if local.is_file():
        return local
    repo_copy = REPO_PARTNER_BASE / "000_共通" / "連絡先一覧.yaml"
    if repo_copy.is_file():
        return repo_copy
    raise SystemExit("連絡先一覧.yaml が見つかりません")


# ------------------------------------------------------------------ items


def _channel_of(raw: str) -> str:
    from jarvis_night_triage import chat_channel_kind, is_gmail_channel

    kind = chat_channel_kind(raw)
    if kind == "Chatwork":
        return "chatwork"
    if kind == "iMessage":
        return "imessage"
    if kind == "LINE":
        return "line"
    if is_gmail_channel(raw) or "Gmail" in (raw or ""):
        return "gmail"
    return "other"


def parse_occurred_at(s: str) -> datetime | None:
    s = (s or "").strip()
    for fmt, n in (("%Y/%m/%d %H:%M", 16), ("%Y/%m/%d", 10)):
        try:
            return datetime.strptime(s[:n], fmt).replace(tzinfo=JST)
        except ValueError:
            continue
    return None


def md_external_id(entry: dict[str, Any]) -> str:
    raw = "|".join(
        [
            str(entry.get("folder") or ""),
            str(entry.get("received_at") or ""),
            str(entry.get("channel") or ""),
            str(entry.get("subject") or ""),
            str(entry.get("summary") or "")[:80],
        ]
    )
    return "md:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def item_from_md_entry(
    entry: dict[str, Any],
    *,
    recent_cutoff: datetime | None = None,
) -> dict[str, Any] | None:
    """parse_yoritoori_text の1件 → comm_items 行。日時が読めなければ None。"""
    from jarvis_night_triage import (
        chat_thread_key,
        is_chat_noise,
        is_noise_mail,
    )

    occurred = parse_occurred_at(entry.get("received_at") or "")
    if occurred is None:
        return None
    raw_ch = str(entry.get("channel") or "")
    channel = _channel_of(raw_ch)
    folder = str(entry.get("folder") or "")
    subject = str(entry.get("subject") or "")
    summary = str(entry.get("summary") or "")
    body = str(entry.get("body") or "")[:BODY_MAX]

    outbound = "自分から送信" in raw_ch or raw_ch.strip().startswith("自分から")
    if not outbound and channel == "gmail":
        # 「相手から返信」誤ラベルの自分発信（BCC 等）
        try:
            from jarvis_kurashift_re_inquiry_channel import looks_like_self_outbound_body

            outbound = bool(looks_like_self_outbound_body(body))
        except Exception:  # noqa: BLE001
            pass
    direction = "outbound" if outbound else "inbound"

    if channel == "gmail":
        noise = is_noise_mail(subject, body, summary)
        thread_key = f"{folder}|gmail|{entry.get('subject_norm') or subject}"
    else:
        noise = is_chat_noise(summary, body, subject)
        kind = {"chatwork": "Chatwork", "imessage": "iMessage", "line": "LINE"}.get(channel, channel)
        thread_key = chat_thread_key(folder, raw_ch, kind)

    if direction == "outbound":
        work_status = "done"
    elif recent_cutoff is not None and occurred < recent_cutoff:
        work_status = "done"  # 過去分は対応済み扱い（未返信判定は 111 側が付け直す）
    else:
        work_status = "new"

    name = str(entry.get("partner_name") or folder)
    header = (
        f"{name}｜{folder}｜{channel}｜{'自分→相手' if outbound else '相手→自分'}｜"
        f"{occurred.strftime('%Y-%m-%d %H:%M')}"
    )
    return {
        "channel": channel,
        "account": "",
        "external_id": md_external_id(entry),
        "thread_key": thread_key,
        "occurred_at": occurred.isoformat(),
        "direction": direction,
        "party_id": party_id_for_folder(folder) if folder else None,
        "category": "partner",
        "tags": [],
        "ingest_status": "excluded" if noise else "ready",
        "work_status": work_status,
        "subject": subject[:500] or None,
        "summary": summary[:500] or None,
        "body_text": body or None,
        "context_header": header,
        "source_ref": {
            "source": "yoritoori_md",
            "path": f"{PARTNER_BASE_REL}/{folder}/5.やり取り.md",
            "heading": f"### {entry.get('received_at')}｜{name}｜{raw_ch}｜{summary}"[:400],
            "channel_raw": raw_ch,
        },
        "payload": {},
    }


def read_partner_md(folder: str) -> str | None:
    rel = f"{PARTNER_BASE_REL}/{folder}/5.やり取り.md"
    try:
        from jarvis_onedrive_graph import graph_configured, read_file

        if graph_configured():
            return read_file("onedrive", rel).decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        print(f"# md graph skip {folder}: {e}", file=sys.stderr)
    for p in (
        Path.home() / "Library/CloudStorage/OneDrive-個人用" / rel,
        REPO_PARTNER_BASE / folder / "5.やり取り.md",
    ):
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    return None


def dedupe_key(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    """同じ送受信が md に2回書かれた分（「自分から送信」と誤ラベルの「相手から返信」等）を同一視する鍵。"""
    body = re.sub(r"\s+", "", str(row.get("body_text") or ""))[:300]
    occurred = str(row.get("occurred_at") or "")
    try:  # DB は UTC、取込側は +09:00。同じ瞬間なら同じ文字列にそろえる
        occurred = datetime.fromisoformat(occurred).astimezone(ZoneInfo("UTC")).isoformat()
    except ValueError:
        pass
    return (
        str(row.get("party_id") or ""),
        str(row.get("channel") or ""),
        occurred,
        str(row.get("direction") or ""),
        body or str(row.get("subject") or ""),
    )


def items_from_md_text(
    text: str,
    folder: str,
    name: str,
    *,
    recent_cutoff: datetime | None = None,
) -> list[dict[str, Any]]:
    from jarvis_night_triage import parse_yoritoori_text

    out: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str, str, str, str]] = set()
    for e in parse_yoritoori_text(text, folder, name):
        row = item_from_md_entry(e, recent_cutoff=recent_cutoff)
        if row is None:
            continue
        # 同一キーは先勝ち（md は新しい順なので最新の見出しを採用）
        if row["external_id"] in out:
            continue
        # 同じ日時・向き・本文の二重記載は1行にまとめる
        dk = dedupe_key(row)
        if dk in seen:
            continue
        seen.add(dk)
        out[row["external_id"]] = row
    return list(out.values())


# ------------------------------------------------------------------ supabase


def client():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY 未設定")
    return create_client(url, key)


def _return_minimal() -> Any:
    """書込の戻りを受け取らない指定（Prefer: return=minimal）。supabase 2.31〜2.34 で同じ書き方が効く。"""
    try:
        from postgrest.types import ReturnMethod

        return ReturnMethod.minimal
    except ImportError:  # 試験の偽物クライアントだけで動かす時
        return "minimal"


def _chunks(rows: list[dict[str, Any]], n: int = CHUNK) -> Iterable[list[dict[str, Any]]]:
    for i in range(0, len(rows), n):
        yield rows[i : i + n]


def upsert_parties(sb, rows: list[dict[str, Any]]) -> int:
    n = 0
    for chunk in _chunks(rows):
        sb.table("comm_parties").upsert(chunk, on_conflict="party_id").execute()
        n += len(chunk)
    return n


def ensure_parties(sb, party_ids: set[str]) -> None:
    """名簿にない party_id があれば最小行を足す（FK 違反で台帳書込が落ちないように）。"""
    ids = sorted(p for p in party_ids if p)
    if not ids:
        return
    have: set[str] = set()
    for i in range(0, len(ids), 100):
        r = sb.table("comm_parties").select("party_id").in_("party_id", ids[i : i + 100]).execute()
        have |= {str(x["party_id"]) for x in (r.data or [])}
    missing = [p for p in ids if p not in have]
    if missing:
        rows = []
        for pid in missing:
            folder = pid.split(":", 1)[-1]
            rows.append(
                {
                    "party_id": pid,
                    "kind": kind_for_folder(folder),
                    "name": re.sub(r"^\w?\d+_", "", folder) or folder,
                    "partner_folder": folder,
                    "must_check": True,
                    "source": "auto_from_md",
                }
            )
        upsert_parties(sb, rows)


def insert_items(sb, rows: list[dict[str, Any]]) -> dict[str, str]:
    """新規のみ挿入（既存行の work_status 等は触らない）。external_id → id を返す。"""
    if not rows:
        return {}
    ensure_parties(sb, {r.get("party_id") or "" for r in rows})
    for chunk in _chunks(rows):
        sb.table("comm_items").upsert(
            chunk,
            on_conflict="channel,account,external_id",
            ignore_duplicates=True,
            # 戻りの行（本文込み）は使わず直後に lookup_ids で引き直すので受け取らない（転送量を減らす。アイテム570）
            returning=_return_minimal(),
        ).execute()
    return lookup_ids(sb, [r["external_id"] for r in rows])


def existing_by_dedupe_key(sb, since_iso: str) -> dict[tuple[str, str, str, str, str], str]:
    """since 以降の md 由来の既存行 → {dedupe_key: id}（同一キーは古い行を採用）。"""
    out: dict[tuple[str, str, str, str, str], str] = {}
    start = 0
    while True:
        r = (
            sb.table("comm_items")
            .select("id,party_id,channel,occurred_at,direction,body_text,subject,created_at,source_ref")
            .gte("occurred_at", since_iso)
            .order("id")
            .range(start, start + 999)
            .execute()
        )
        batch = r.data or []
        for x in sorted(batch, key=lambda y: (str(y.get("created_at") or ""), str(y["id"]))):
            if (x.get("source_ref") or {}).get("source") not in ("yoritoori_md", "triage_item"):
                continue
            out.setdefault(dedupe_key(x), str(x["id"]))
        if len(batch) < 1000:
            break
        start += 1000
    return out


def sync_chat_entries(
    entries: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    *,
    apply: bool,
    lookback_days: int,
    window_days: int = 30,
    sb=None,
) -> dict[str, Any]:
    """夜の Mac トリアージの LINE／iMessage 分を台帳へ書く（既定は dry-run＝DB に触れない）。

    entries=md の全エントリ、candidates=未返信候補（要返信印をつける）。
    同じ元ID・同じ鍵は1件。リンクは link_pending（既存関数）経由のみ。件数と種類だけ返す。
    """
    from datetime import timedelta

    now = datetime.now(JST)
    window = now - timedelta(days=window_days)
    recent = now - timedelta(days=lookback_days)

    def _is_chat(e: dict[str, Any]) -> bool:
        return _channel_of(str(e.get("channel") or "")) in ("line", "imessage")

    items: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str, str, str, str]] = set()
    for e in entries:
        if not _is_chat(e):
            continue
        row = item_from_md_entry(e, recent_cutoff=recent)
        if row is None or row["occurred_at"] < window.isoformat():
            continue
        dk = dedupe_key(row)
        if row["external_id"] in items or dk in seen:
            continue
        seen.add(dk)
        items[row["external_id"]] = row
    kinds: dict[str, int] = {}
    for r in items.values():
        kinds[r["channel"]] = kinds.get(r["channel"], 0) + 1
    cand_rows = [
        r
        for r in (
            item_from_md_entry({**c, "channel": c.get("channel_raw") or c.get("channel")})
            for c in candidates
            if _is_chat(c)
        )
        if r
    ]
    out: dict[str, Any] = {
        "apply": apply,
        "items": len(items),
        "by_channel": kinds,
        "needs_reply_candidates": len(cand_rows),
    }
    if not apply:
        return out
    sb = sb or client()
    existing = existing_by_dedupe_key(sb, window.isoformat())
    new_rows = {x: r for x, r in items.items() if dedupe_key(r) not in existing}
    ids = insert_items(sb, list(new_rows.values()))
    ids_by_dk = {dedupe_key(r): ids[x] for x, r in new_rows.items() if x in ids}
    ids_by_dk.update(existing)
    needs = [ids_by_dk[dedupe_key(r)] for r in cand_rows if dedupe_key(r) in ids_by_dk]
    mark_needs_reply(sb, needs)
    out.update(new=len(new_rows), known=len(items) - len(new_rows), needs_reply=len(needs))
    try:  # triage_item へのリンクは既存関数だけが作る
        lp = link_pending(sb, apply=True)
        lp.pop("_closed_items", None)
        out["link_pending"] = lp
    except Exception as ex:  # noqa: BLE001
        out["link_pending_error"] = type(ex).__name__
    return out


def lookup_ids(sb, external_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    ids = sorted(set(external_ids))
    for i in range(0, len(ids), 100):
        r = (
            sb.table("comm_items")
            .select("id,external_id")
            .in_("external_id", ids[i : i + 100])
            .execute()
        )
        for x in r.data or []:
            out[str(x["external_id"])] = str(x["id"])
    return out


def mark_needs_reply(sb, item_ids: list[str]) -> int:
    """未返信候補になった行だけ new → needs_reply（人が閉じた状態は戻さない）。"""
    n = 0
    ids = sorted(set(i for i in item_ids if i))
    for i in range(0, len(ids), 100):
        r = (
            sb.table("comm_items")
            .update({"work_status": "needs_reply"})
            .in_("id", ids[i : i + 100])
            .eq("work_status", "new")
            .execute()
        )
        n += len(r.data or [])
    return n


def _existing_triage_ids(sb, ids: list[str]) -> set[str]:
    """triage_items に実在する id（双子 gha-p-… / gha-cw-… / ハッシュだけ の読み替えも実在として数える）。"""
    want = sorted(set(ids))
    found: set[str] = set()
    for i in range(0, len(want), 100):
        for t in sb.table("triage_items").select("id").in_("id", want[i : i + 100]).execute().data or []:
            found.add(str(t["id"]))
    missing = [t for t in want if t not in found]
    twin_of: dict[str, list[str]] = {t: triage_twin_ids(t) for t in missing}
    twins = sorted({v for vs in twin_of.values() for v in vs})
    twin_found: set[str] = set()
    for i in range(0, len(twins), 100):
        for t in sb.table("triage_items").select("id").in_("id", twins[i : i + 100]).execute().data or []:
            twin_found.add(str(t["id"]))
    for t, vs in twin_of.items():
        if any(v in twin_found for v in vs):
            found.add(t)
    return found


def link_items(sb, links: list[dict[str, Any]], *, verify: bool = True) -> int:
    """comm_links を書く。triage_item のリンク先が triage_items に無ければ書かない（dangling を作らない）。"""
    if not links:
        return 0
    tids = [str(l["target_id"]) for l in links if l.get("target_type") == "triage_item"] if verify else []
    ok_ids = _existing_triage_ids(sb, tids) if tids else set()
    kept: list[dict[str, Any]] = []
    for l in links:
        if verify and l.get("target_type") == "triage_item" and str(l["target_id"]) not in ok_ids:
            print(f"⚠️ comm link skip（triage 行なし）: item={l.get('item_id')} triage={l['target_id']}", file=sys.stderr)
            continue
        kept.append(l)
    for chunk in _chunks(kept):
        sb.table("comm_links").upsert(
            chunk, on_conflict="item_id,target_type,target_id", ignore_duplicates=True
        ).execute()
    return len(kept)


def _triage_entry(t: dict[str, Any]) -> dict[str, Any]:
    """triage_items 行 → item_from_md_entry に渡せる形。"""
    return {
        "folder": t.get("folder") or "",
        "received_at": t.get("received_at") or "",
        "channel": t.get("channel") or "Gmail",
        "subject": t.get("subject") or "",
        "summary": t.get("summary") or "",
        "body": t.get("original_body") or "",
        "partner_name": t.get("partner") or t.get("folder") or "",
    }


def _link_unlinked(sb, *, apply: bool) -> dict[str, int]:
    """台帳とつながっていない未返信（/partner の pending）を台帳へつなぐ。

    1. 同じ鍵（dedupe_key）の行 → 2. 同じ相手・チャネル・日時の受信が1行だけ → 3. 無ければ新規
    （external_id = triage:<id>）。つないだ行は needs_reply にする（md 取込で過去分扱いの done も戻す）。
    """
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        r = (
            sb.table("triage_items")
            .select("id,folder,partner,channel,received_at,subject,summary,original_body,status,comm_item_id")
            .eq("lane", "partner")
            .eq("status", "pending")
            .is_("comm_item_id", "null")
            .range(start, start + 499)
            .execute()
        )
        batch = r.data or []
        rows.extend(batch)
        if len(batch) < 500:
            break
        start += 500
    stats = {"pending_unlinked": len(rows), "matched": 0, "created": 0, "skipped": 0}
    if not rows:
        return stats

    cands: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for t in rows:
        item = item_from_md_entry(_triage_entry(t))
        if item is None or not item.get("party_id"):
            stats["skipped"] += 1
            continue
        item["direction"] = "inbound"  # pending = 相手からの未返信
        cands.append((t, item))
    if not cands:
        return stats

    since = min(
        datetime.fromisoformat(i["occurred_at"]).astimezone(ZoneInfo("UTC")) for _t, i in cands
    ).isoformat()
    by_key = existing_by_dedupe_key(sb, since)
    by_slot: dict[tuple[str, str, str], list[str]] = {}
    for (party, ch, occ, direction, _b), iid in by_key.items():
        if direction == "inbound":
            by_slot.setdefault((party, ch, occ), []).append(iid)

    link_rows: list[tuple[str, str]] = []  # (triage_id, item_id)
    new_items: list[tuple[str, dict[str, Any]]] = []
    for t, item in cands:
        dk = dedupe_key(item)
        iid = by_key.get(dk)
        if not iid:
            slot = by_slot.get(dk[:3]) or []
            iid = slot[0] if len(slot) == 1 else None
        if iid:
            link_rows.append((str(t["id"]), iid))
            stats["matched"] += 1
            continue
        new = dict(item)
        new["external_id"] = f"triage:{t['id']}"
        new["work_status"] = "needs_reply"
        new["source_ref"] = {**(item.get("source_ref") or {}), "source": "triage_item", "triage_id": t["id"]}
        new_items.append((str(t["id"]), new))
        stats["created"] += 1

    if not apply:
        return stats

    if new_items:
        ids = insert_items(sb, [x for _tid, x in new_items])
        for tid, x in new_items:
            if x["external_id"] in ids:
                link_rows.append((tid, ids[x["external_id"]]))
    item_ids = sorted({iid for _tid, iid in link_rows})
    for i in range(0, len(item_ids), 100):
        (
            sb.table("comm_items")
            .update({"work_status": "needs_reply"})
            .in_("id", item_ids[i : i + 100])
            .in_("work_status", ["new", "done"])
            .execute()
        )
    for tid, iid in link_rows:
        sb.table("triage_items").update({"comm_item_id": iid}).eq("id", tid).execute()
    link_items(sb, [{"item_id": iid, "target_type": "triage_item", "target_id": tid} for tid, iid in link_rows])
    return stats


# triage 側の状態 → 台帳の work_status（閉じ残しを戻すとき）
TRIAGE_CLOSED_TO_WORK = {"sent": "done", "todoist": "done", "skipped": "no_action", "info": "no_action"}


def _paged(q_factory, page: int = 500) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    start = 0
    while True:
        batch = q_factory().range(start, start + page - 1).execute().data or []
        out.extend(batch)
        if len(batch) < page:
            return out
        start += page


def _triage_links_by_item(sb, item_ids: list[str]) -> tuple[dict[str, set[str]], dict[str, dict[str, Any]]]:
    """comm_item_id → つながる triage id の集合と、triage id → {status, lane}（lane を問わない）。

    つながりは comm_links（triage_item）と triage_items.comm_item_id の両方から拾う。
    """
    ids = sorted(set(i for i in item_ids if i))
    targets: dict[str, set[str]] = {i: set() for i in ids}
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        for l in (
            sb.table("comm_links").select("item_id,target_id").eq("target_type", "triage_item")
            .in_("item_id", chunk).execute().data or []
        ):
            targets[str(l["item_id"])].add(str(l["target_id"]))
        for t in (
            sb.table("triage_items").select("id,comm_item_id").in_("comm_item_id", chunk).execute().data or []
        ):
            targets[str(t["comm_item_id"])].add(str(t["id"]))
    tids = sorted({t for v in targets.values() for t in v})
    info: dict[str, dict[str, Any]] = {}

    def fetch(id_list: list[str]) -> None:
        for i in range(0, len(id_list), 100):
            for t in (
                sb.table("triage_items").select("id,status,lane").in_("id", id_list[i : i + 100]).execute().data
                or []
            ):
                info[str(t["id"])] = {"status": str(t.get("status") or ""), "lane": t.get("lane")}

    fetch(tids)
    # 見つからないリンク先は「双子」（同じメールの Mac 行 / GHA 行）に読み替える。
    # GHA の行（gha-p-…）は、Mac の行（同じハッシュ）が先にあると DB のトリガーで入らないが、
    # 台帳のリンクは GHA の id を指したまま残る（20261109_triage_items_twins）。
    missing = [t for t in tids if t not in info]
    if missing:
        fetch(sorted({v for t in missing for v in triage_twin_ids(t)} - set(info)))
        for iid, ts in targets.items():
            fixed: set[str] = set()
            for t in ts:
                if t in info:
                    fixed.add(t)
                    continue
                twins = [v for v in triage_twin_ids(t) if v in info]
                fixed.update(twins or [t])  # 双子も無ければ元のまま（missing 扱いで閉じない）
            targets[iid] = fixed
    return targets, info


TRIAGE_TWIN_RE = re.compile(r"^gha-(?:cw-|p-)?")


def triage_twin_ids(tid: str) -> list[str]:
    """同じメールの別 id（双子）の候補。DB の public.triage_twin_key と同じ外し方。自分は含めない。"""
    key = TRIAGE_TWIN_RE.sub("", tid)
    return [v for v in (key, f"gha-{key}", f"gha-p-{key}", f"gha-cw-{key}") if v != tid]


def _triage_status_by_item(sb, item_ids: list[str]) -> dict[str, list[str]]:
    """comm_item_id → つながる triage の status 一覧。triage 行が見つからないリンクは "missing"（閉じない）。"""
    targets, info = _triage_links_by_item(sb, item_ids)
    return {
        iid: [(info.get(t) or {}).get("status", "missing") for t in sorted(ts)] for iid, ts in targets.items()
    }


def resolved_work_status(statuses: list[str]) -> str | None:
    """つながる triage がすべて閉じていれば戻し先の work_status。1つでも未決なら None。"""
    if not statuses or any(s not in TRIAGE_CLOSED_TO_WORK for s in statuses):
        return None
    return "done" if any(TRIAGE_CLOSED_TO_WORK[s] == "done" for s in statuses) else "no_action"


def close_resolved(sb, *, apply: bool) -> dict[str, Any]:
    """台帳で needs_reply のまま、triage 側は sent / todoist / skipped / info で閉じた行を戻す。

    pending・未知の状態・triage 行が見つからないリンクが1つでもあれば触らない。
    リンクが無い needs_reply も触らない（人が台帳で直接つけた可能性）。
    """
    rows = _paged(
        lambda: sb.table("comm_items").select("id,party_id,subject,occurred_at,work_status")
        .eq("work_status", "needs_reply").order("id")
    )
    by_item = _triage_status_by_item(sb, [str(r["id"]) for r in rows])
    targets: list[dict[str, Any]] = []
    for r in rows:
        ws = resolved_work_status(by_item.get(str(r["id"])) or [])
        if ws:
            targets.append({**r, "to": ws, "triage": by_item[str(r["id"])]})
    stats: dict[str, Any] = {
        "needs_reply": len(rows),
        "to_done": sum(1 for t in targets if t["to"] == "done"),
        "to_no_action": sum(1 for t in targets if t["to"] == "no_action"),
        "items": targets,
    }
    if apply:
        for ws in ("done", "no_action"):
            ids = [str(t["id"]) for t in targets if t["to"] == ws]
            for i in range(0, len(ids), 100):
                (
                    sb.table("comm_items").update({"work_status": ws})
                    .in_("id", ids[i : i + 100]).eq("work_status", "needs_reply").execute()
                )
    return stats


# 台帳が閉じ側（または未着手）なのに /partner が pending のとき、台帳を needs_reply へ戻してよい状態。
# waiting / drafted は人の途中判断なので触らず、一覧に出すだけ。
REVERSE_REOPEN_FROM = ("new", "done", "no_action")


def reopen_reverse(sb, *, apply: bool) -> dict[str, Any]:
    """逆向き（triage lane=partner が pending なのに台帳が needs_reply 以外）を台帳側へ戻す。

    triage が pending = 人はまだ判断していない（判断すれば DB トリガーが両側を閉じる）。台帳だけ閉じていたら
    「片側更新」なので、台帳を needs_reply に戻して両側を揃える。waiting / drafted は触らず items に残す。
    """
    pend = _paged(
        lambda: sb.table("triage_items").select("id,comm_item_id")
        .eq("status", "pending").eq("lane", "partner").order("id")
    )
    by_item: dict[str, str] = {str(t["comm_item_id"]): str(t["id"]) for t in pend if t.get("comm_item_id")}
    ids = sorted(by_item)
    ws: dict[str, str] = {}
    for i in range(0, len(ids), 100):
        for r in sb.table("comm_items").select("id,work_status").in_("id", ids[i : i + 100]).execute().data or []:
            ws[str(r["id"])] = str(r.get("work_status") or "")
    items = [
        {"item_id": iid, "triage_id": by_item[iid], "from": ws[iid]}
        for iid in ids if iid in ws and ws[iid] != "needs_reply"
    ]
    fixable = [x for x in items if x["from"] in REVERSE_REOPEN_FROM]
    if apply:
        fix_ids = [x["item_id"] for x in fixable]
        for i in range(0, len(fix_ids), 100):
            (
                sb.table("comm_items").update({"work_status": "needs_reply"})
                .in_("id", fix_ids[i : i + 100]).in_("work_status", list(REVERSE_REOPEN_FROM)).execute()
            )
    return {"reverse": len(items), "reopened": len(fixable) if apply else 0, "would_reopen": len(fixable), "items": items}


def dangling_links(sb, *, exact: bool = False) -> list[dict[str, str]]:
    """comm_links（triage_item）のうち、リンク先が triage_items に無い（双子にも無い）もの。読み取りのみ。

    exact=True は双子への読み替えをせず、id が完全一致しないものすべて（双子で救われている分を含む棚卸し用）。
    """
    rows = _paged(
        lambda: sb.table("comm_links").select("item_id,target_id").eq("target_type", "triage_item").order("id")
    )
    tids = [str(r["target_id"]) for r in rows]
    if exact:
        ok = set()
        for i in range(0, len(tids), 100):
            for t in sb.table("triage_items").select("id").in_("id", tids[i : i + 100]).execute().data or []:
                ok.add(str(t["id"]))
    else:
        ok = _existing_triage_ids(sb, tids)
    return sorted(
        ({"item_id": str(r["item_id"]), "target_id": str(r["target_id"])} for r in rows if str(r["target_id"]) not in ok),
        key=lambda x: (x["target_id"], x["item_id"]),
    )


CLOSE_PAIR_STATUS_TO_WORK = {"sent": "done", "todoist": "done", "skipped": "no_action", "info": "no_action"}


def close_pair(sb, triage_id: str, status: str, *, apply: bool) -> dict[str, Any]:
    """1件の triage と、つながる台帳の行を同時に閉じる（片側だけ閉じない）。

    台帳の work_status は needs_reply / new / drafted / waiting / done / no_action のどれからでも
    status に対応する値へ揃える（DB トリガーは new・needs_reply・drafted だけなので、その外も拾う）。
    """
    if status not in CLOSE_PAIR_STATUS_TO_WORK:
        raise ValueError(f"status は {sorted(CLOSE_PAIR_STATUS_TO_WORK)} のどれか: {status}")
    rows = sb.table("triage_items").select("id,status,comm_item_id").eq("id", triage_id).execute().data or []
    if not rows:
        return {"ok": False, "reason": "triage 行なし", "triage_id": triage_id}
    t = rows[0]
    item_ids = {str(t["comm_item_id"])} if t.get("comm_item_id") else set()
    for l in sb.table("comm_links").select("item_id").eq("target_type", "triage_item").eq("target_id", triage_id).execute().data or []:
        item_ids.add(str(l["item_id"]))
    out = {"ok": True, "triage_id": triage_id, "triage_from": t.get("status"), "item_ids": sorted(item_ids),
           "to_work": CLOSE_PAIR_STATUS_TO_WORK[status]}
    if apply:
        if t.get("status") == "pending":
            sb.table("triage_items").update({"status": status}).eq("id", triage_id).execute()
        for i in sorted(item_ids):
            sb.table("comm_items").update({"work_status": CLOSE_PAIR_STATUS_TO_WORK[status]}).eq("id", i).execute()
    return out


def reconcile_details(sb) -> tuple[dict[str, int], dict[str, list[str]]]:
    """毎朝の突き合わせ用の数え方（読み取りのみ）。

    a = /partner の未返信（triage lane=partner・status=pending）
    b = 台帳 needs_reply のうち、partner の pending triage につながる行
    b_general = 台帳 needs_reply のうち、general の pending triage にだけつながる行（数えるが一致判定には使わない）
    stale = 台帳 needs_reply だが、つながる triage がすべて閉じている行（閉じ残し）
    unlinked = 台帳 needs_reply で triage につながらない行
    a_unlinked = a のうち台帳とつながっていない行
    reverse = partner の pending triage なのに台帳が needs_reply 以外（done 等）の行
    一致 = a == b かつ a_unlinked / stale / reverse が 0。
    """
    pend = _paged(
        lambda: sb.table("triage_items").select("id,comm_item_id")
        .eq("status", "pending").eq("lane", "partner").order("id")
    )
    nr = _paged(lambda: sb.table("comm_items").select("id").eq("work_status", "needs_reply").order("id"))
    targets, info = _triage_links_by_item(sb, [str(r["id"]) for r in nr])

    def pending_lanes(iid: str) -> set[str]:
        return {
            str((info.get(t) or {}).get("lane"))
            for t in targets.get(iid, set())
            if (info.get(t) or {}).get("status") == "pending"
        }

    statuses = {
        iid: [(info.get(t) or {}).get("status", "missing") for t in ts] for iid, ts in targets.items()
    }
    nr_ids = {str(r["id"]) for r in nr}
    pend_items = {str(t["comm_item_id"]): str(t["id"]) for t in pend if t.get("comm_item_id")}
    counts = {
        "a": len(pend),
        "b": sum(1 for i in nr_ids if "partner" in pending_lanes(i)),
        "b_general": sum(1 for i in nr_ids if pending_lanes(i) and "partner" not in pending_lanes(i)),
        "needs_reply_total": len(nr),
        "a_unlinked": sum(1 for t in pend if not t.get("comm_item_id")),
        "stale": sum(1 for v in statuses.values() if resolved_work_status(v)),
        "unlinked": sum(1 for v in statuses.values() if not v),
        "reverse": len(set(pend_items) - nr_ids),
    }
    # 食い違う組の ID（triage id ／ 台帳 item id）。Slack・ログに添える
    detail = {
        "reverse": sorted(f"{tid}↔{iid}" for iid, tid in pend_items.items() if iid not in nr_ids),
        "stale": sorted(iid for iid, v in statuses.items() if resolved_work_status(v)),
        "a_unlinked": sorted(str(t["id"]) for t in pend if not t.get("comm_item_id")),
    }
    return counts, detail


def reconcile_counts(sb) -> dict[str, int]:
    return reconcile_details(sb)[0]


def format_mismatch_ids(detail: dict[str, list[str]], *, limit: int = 5) -> list[str]:
    """不一致の組の ID 一覧（1行1種類・iPhone 前提で各 limit 件まで）。"""
    labels = {"reverse": "逆向き(triage↔台帳)", "stale": "閉じ残し(台帳)", "a_unlinked": "つながり無し(triage)"}
    out: list[str] = []
    for k, label in labels.items():
        ids = detail.get(k) or []
        if ids:
            more = f" ほか{len(ids) - limit}件" if len(ids) > limit else ""
            out.append(f"{label}: {', '.join(ids[:limit])}{more}")
    return out


def reconcile_ok(c: dict[str, int]) -> bool:
    return c["a"] == c["b"] and c["a_unlinked"] == 0 and c["stale"] == 0 and c["reverse"] == 0


# ------------------------------------------------------------ 受付の表（comm_intake）→ 台帳

# 受付の kind → comm_items.category（skim は台帳に入れない）
INTAKE_KIND_TO_CATEGORY = {
    "partner": "partner",
    "property": "property",
    "inquiry": "inquiry",
    "self": "self",
    "agent": "agent",
}
# topic（種類の印）のうち、agent でも「やること」（work_status=new）にするもの。
# それ以外の agent（日報など）は知らせだけ（no_action）。payload.needs_action で個別に上書きできる。
INTAKE_ACTIONABLE_TOPICS = frozenset({"repair_vendor", "dev_card"})
INTAKE_TOPIC_RE = re.compile(r"^[a-z0-9_]{1,40}$")
# 銀行・認証系は台帳に入れない（送金・OTP・銀行 IB は Jarvis 専属）
INTAKE_BLOCK_RE = re.compile(
    r"認証コード|確認コード|ワンタイム|OTP|one[- ]?time|2段階|二段階|パスワード|password|暗証|ログイン(通知|のお知らせ)"
    r"|口座番号|振込|振り込み|入出金|残高|引落|引き落とし|銀行|バンク|カード番号|セキュリティコード",
    re.IGNORECASE,
)


def _load_party_index(sb) -> dict[str, str]:
    """party_id / partner_folder / 名前 → party_id。"""
    out: dict[str, str] = {}
    for r in _paged(lambda: sb.table("comm_parties").select("party_id,name,partner_folder").order("party_id")):
        pid = str(r["party_id"])
        out[pid] = pid
        if r.get("partner_folder"):
            out[f"folder:{r['partner_folder']}"] = pid
        if r.get("name"):
            out[f"name:{str(r['name']).strip()}"] = pid
    return out


def intake_to_item(intake: dict[str, Any], parties: dict[str, str]) -> tuple[dict[str, Any] | None, str | None]:
    """受付1行 → (comm_items 行, None) か (None, 入れない理由)。"""
    p = intake.get("payload") or {}
    bot = str(intake.get("source_bot") or "")
    bid = str(intake.get("bot_item_id") or "")
    kind = str(p.get("kind") or "").lower()
    if kind == "skim":
        return None, "skim（読み流し）は台帳に入れない"
    category = INTAKE_KIND_TO_CATEGORY.get(kind)
    if not category:
        return None, f"kind が不明: {kind or '(空)'}"
    title = str(p.get("title") or "").strip()
    summary = str(p.get("summary") or "")
    if not title:
        return None, "title が空"
    if INTAKE_BLOCK_RE.search(f"{title}\n{summary}"):
        return None, "銀行・認証系は台帳に入れない"
    try:
        occurred = datetime.fromisoformat(re.sub(r"\.[0-9]+", "", str(p.get("occurred_at") or "")).replace("Z", "+00:00"))
    except ValueError:
        return None, "occurred_at が読めない"
    if occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=JST)
    refs = p.get("refs") if isinstance(p.get("refs"), dict) else {}
    topic = str(p.get("topic") or "").lower()
    if topic and not INTAKE_TOPIC_RE.match(topic):
        topic = ""
    needs_action = p.get("needs_action")
    if isinstance(needs_action, bool):
        work_status = "new" if needs_action else "no_action"
    elif kind == "agent":
        work_status = "new" if topic in INTAKE_ACTIONABLE_TOPICS else "no_action"
    else:
        work_status = "new"
    party_id = None
    for k in (
        str(refs.get("party_id") or ""),
        f"folder:{refs.get('partner_folder')}" if refs.get("partner_folder") else "",
        f"name:{str(refs.get('partner') or '').strip()}" if refs.get("partner") else "",
    ):
        if k and k in parties:
            party_id = parties[k]
            break
    source_label = str(p.get("source") or bot)
    header = f"{source_label}｜{bot}｜{kind}｜{occurred.astimezone(JST):%Y-%m-%d %H:%M}"
    return (
        {
            "channel": "other",
            "account": f"bot:{bot}",
            "external_id": f"intake:{bot}:{bid}",
            "thread_key": f"bot:{bot}|{refs.get('thread') or topic or kind}",
            "occurred_at": occurred.isoformat(),
            "direction": "inbound",
            "party_id": party_id,
            "category": category,
            "tags": [f"bot:{bot}", f"kind:{kind}"] + ([f"topic:{topic}"] if topic else []),
            "ingest_status": "ready",
            # agent（日報など）は知らせだけ。修繕候補・開発カードなど topic が「やること」なら new
            "work_status": work_status,
            "subject": title[:500],
            "summary": summary[:500] or None,
            "body_text": summary[:BODY_MAX] or None,
            "context_header": header,
            "source_ref": {"source": "comm_intake", "intake_id": intake.get("id"), "bot": bot, "refs": refs},
            "payload": {"source": source_label, **({"topic": topic} if topic else {})},
        },
        None,
    )


def ingest_intake(sb, *, apply: bool, limit: int = 200) -> dict[str, Any]:
    """受付の表の new を取込ゲート→名簿→分類して comm_items に本登録する。"""
    rows = (
        sb.table("comm_intake").select("id,source_bot,bot_item_id,payload,received_at,status")
        .eq("status", "new").order("received_at").range(0, limit - 1).execute().data
        or []
    )
    stats: dict[str, Any] = {"new": len(rows), "ingested": 0, "rejected": 0, "reasons": {}}
    if not rows:
        return stats
    parties = _load_party_index(sb)
    ok: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for r in rows:
        item, why = intake_to_item(r, parties)
        if item is None:
            stats["rejected"] += 1
            stats["reasons"][why] = stats["reasons"].get(why, 0) + 1
            if apply:
                sb.table("comm_intake").update(
                    {"status": "rejected", "error": why, "updated_at": datetime.now(ZoneInfo("UTC")).isoformat()}
                ).eq("id", r["id"]).execute()
            continue
        ok.append((r, item))
    stats["ingested"] = len(ok)
    if not apply or not ok:
        return stats
    ids = insert_items(sb, [i for _r, i in ok])
    now = datetime.now(ZoneInfo("UTC")).isoformat()
    for r, item in ok:
        iid = ids.get(item["external_id"])
        upd = (
            {"status": "ingested", "ingested_item_id": iid, "error": None, "updated_at": now}
            if iid
            else {"error": "comm_items に見つからない（次の回に再試行）", "updated_at": now}
        )
        sb.table("comm_intake").update(upd).eq("id", r["id"]).execute()
    return stats


# ------------------------------------------------------------ heartbeat（sync_meta に相乗り）


def write_heartbeat(sb, job: str, source: str, *, now: datetime | None = None) -> str:
    """sync_meta に job_ok:<job> = {"at", "source"} を書く（GHA は scripts/jarvis_job_finish.sh が同じ形で書く）。"""
    at = (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    value = json.dumps({"at": at, "source": source}, ensure_ascii=False)
    sb.table("sync_meta").upsert(
        [{"key": f"job_ok:{job}", "value": value, "updated_at": at}], on_conflict="key"
    ).execute()
    return at


def read_heartbeat(sb, job: str) -> dict[str, Any] | None:
    """job_ok:<job> → {"at": datetime(UTC), "source": str}。無ければ None。"""
    r = sb.table("sync_meta").select("key,value,updated_at").eq("key", f"job_ok:{job}").execute()
    rows = r.data or []
    if not rows:
        return None
    raw = rows[0].get("value") or ""
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        v = {"at": rows[0].get("updated_at") or raw, "source": "?"}
    try:
        at = datetime.fromisoformat(re.sub(r"\.[0-9]+", "", str(v.get("at") or "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=ZoneInfo("UTC"))
    return {"at": at.astimezone(ZoneInfo("UTC")), "source": str(v.get("source") or "?")}


def _source_label(source: str) -> str:
    if source.startswith("gha:"):
        return f"窓口・{source[4:]}"
    return {"gha": "GHA", "backup": "予備"}.get(source, source)


def reconcile_slack_text(
    c: dict[str, int], *, source: str, last_write: dict[str, Any] | None, detail: dict[str, list[str]] | None = None
) -> str:
    """#ai-hub 用の3行（iPhone 前提・空行なし）。1行目が「台帳 ✅／⚠️」の目印。"""
    ok = reconcile_ok(c)
    now = datetime.now(JST).strftime("%m/%d %H:%M")
    mark = "✅" if ok else "⚠️"
    l1 = f"1 台帳 {mark} {now}（{_source_label(source)}）突き合わせ {'一致' if ok else '不一致'}"
    l2 = (
        f"2 未返信 /partner {c['a']}件・台帳 {c['b']}件"
        f"（閉じ残し{c['stale']}・逆向き{c['reverse']}・つながり無し{c['a_unlinked']}・general {c['b_general']}）"
    )
    if last_write:
        w = last_write["at"].astimezone(JST).strftime("%m/%d %H:%M")
        l3 = f"3 台帳の最終書き込み {w}（{_source_label(last_write['source'])}）"
    else:
        l3 = "3 台帳の最終書き込み 記録なし"
    lines = [l1, l2, l3]
    if not ok and detail:
        lines += [f"{4 + i} {t}" for i, t in enumerate(format_mismatch_ids(detail))]
    return "\n".join(lines)


def post_slack(text: str, channel: str = "hub") -> int:
    """既存の jarvis_slack_webhook_post.py に渡す（Webhook。許可待ちが起きない）。"""
    import subprocess

    script = Path(__file__).resolve().parent / "jarvis_slack_webhook_post.py"
    r = subprocess.run(
        [sys.executable, str(script), "--channel", channel, "--agent", "315", "--text", text, "--signal", "off", "--no-fb-footer"],
        check=False,
    )
    return r.returncode


def link_pending(sb, *, apply: bool) -> dict[str, Any]:
    """未返信を台帳へつなぎ（_link_unlinked）、閉じ残しを戻し（close_resolved）、逆向きを揃える（reopen_reverse）。"""
    stats: dict[str, Any] = dict(_link_unlinked(sb, apply=apply))
    cr = close_resolved(sb, apply=apply)
    stats["closed_done"] = cr["to_done"]
    stats["closed_no_action"] = cr["to_no_action"]
    stats["_closed_items"] = cr["items"]
    rv = reopen_reverse(sb, apply=apply)
    stats["reverse"] = rv["reverse"]
    stats["reopened"] = rv["reopened"]
    stats["_reverse_items"] = rv["items"]
    return stats


# ------------------------------------------------------------------ CLI


def cmd_sync_parties(args: argparse.Namespace) -> int:
    now = datetime.now(JST).isoformat()
    path = Path(args.contact) if args.contact else None
    rows = [r for r in (party_row(p, now=now) for p in load_contact_partners(path)) if r]
    print(f"# parties: {len(rows)}", file=sys.stderr)
    for r in rows:
        print(f"  {r['party_id']}\t{r['kind']}\t{r['name']}", file=sys.stderr)
    if not args.apply:
        print("📒 comm parties dry-run")
        return 0
    n = upsert_parties(client(), rows)
    print(f"📒 comm parties upserted={n}")
    return 0


def cmd_backfill_md(args: argparse.Namespace) -> int:
    path = Path(args.contact) if args.contact else None
    partners = load_contact_partners(path)
    if args.folder:
        partners = [p for p in partners if str(p.get("folder") or "") in set(args.folder)]
    cutoff = datetime.now(JST) - timedelta(days=args.recent_days)
    all_rows: list[dict[str, Any]] = []
    for p in partners:
        folder = str(p.get("folder") or "").strip()
        if not folder:
            continue
        text = read_partner_md(folder)
        if not text:
            print(f"# skip {folder}: md なし", file=sys.stderr)
            continue
        rows = items_from_md_text(text, folder, str(p.get("name") or folder), recent_cutoff=cutoff)
        ready = sum(1 for r in rows if r["ingest_status"] == "ready")
        print(f"# {folder}: {len(rows)} 件（ready {ready}）", file=sys.stderr)
        all_rows.extend(rows)
    print(f"# total {len(all_rows)}", file=sys.stderr)
    if not args.apply:
        if all_rows:
            sample = dict(all_rows[0])
            sample["body_text"] = (sample.get("body_text") or "")[:200]
            print(json.dumps(sample, ensure_ascii=False, indent=2))
        print("📒 comm backfill dry-run")
        return 0
    sb = client()
    if not args.skip_parties:
        now = datetime.now(JST).isoformat()
        upsert_parties(sb, [r for r in (party_row(p, now=now) for p in partners) if r])
    ids = insert_items(sb, all_rows)
    print(f"📒 comm backfill rows={len(all_rows)} in_db={len(ids)}")
    return 0


def find_duplicate_ids(rows: list[dict[str, Any]]) -> list[str]:
    """dedupe_key が同じ行のうち、最初の1行（created_at, id 順）を残して他の id を返す。"""
    keep: dict[tuple[str, str, str, str, str], str] = {}
    drop: list[str] = []
    for r in sorted(rows, key=lambda x: (str(x.get("created_at") or ""), str(x.get("id") or ""))):
        k = dedupe_key(r)
        if k in keep:
            drop.append(str(r["id"]))
        else:
            keep[k] = str(r["id"])
    return drop


def cmd_dedupe(args: argparse.Namespace) -> int:
    sb = client()
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        r = (
            sb.table("comm_items")
            .select("id,party_id,channel,occurred_at,direction,body_text,subject,created_at,source_ref")
            .eq("category", "partner")
            .eq("account", "")
            .order("id")
            .range(start, start + 999)
            .execute()
        )
        batch = r.data or []
        rows.extend(batch)
        if len(batch) < 1000:
            break
        start += 1000
    # md 由来だけを対象にする（他経路の行は触らない）
    rows = [x for x in rows if (x.get("source_ref") or {}).get("source") == "yoritoori_md"]
    drop = find_duplicate_ids(rows)
    print(f"# md 由来 {len(rows)} 件 / 重複 {len(drop)} 件", file=sys.stderr)
    if not args.apply:
        print("📒 comm dedupe dry-run")
        return 0
    n = 0
    for i in range(0, len(drop), 100):
        sb.table("comm_items").delete().in_("id", drop[i : i + 100]).execute()
        n += len(drop[i : i + 100])
    print(f"📒 comm dedupe deleted={n}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {"p_limit": args.limit}
    if args.party:
        params["p_party_ids"] = args.party
    if args.category:
        params["p_categories"] = args.category
    if args.query:
        params["p_query"] = args.query
    if args.since:
        params["p_since"] = args.since
    r = client().rpc("comm_search", params).execute()
    for x in r.data or []:
        print(
            f"{x['occurred_at'][:16]}\t{x['channel']}\t{x['direction']}\t"
            f"{x['party_id']}\t{x['work_status']}\t{(x.get('subject') or '')[:60]}"
        )
    print(f"# {len(r.data or [])} 件", file=sys.stderr)
    return 0


def recent_context(
    folder: str,
    subject: str = "",
    *,
    limit: int = 3,
    since_days: int = 365,
    sb=None,
) -> list[str]:
    """返信下書きの参考用に、同じ相手の過去のやり取りを台帳から引く（211 用・soft-fail）。

    件名に近い過去分（キーワード一致）を先に、足りなければ直近を足す。失敗時は空リスト。
    """
    if (os.environ.get("JARVIS_COMM_HUB") or "").strip() == "0":
        return []
    try:
        sb = sb or client()
        since = (datetime.now(JST) - timedelta(days=since_days)).isoformat()
        base = {
            "p_party_ids": [party_id_for_folder(folder)],
            "p_since": since,
            "p_limit": limit,
        }
        rows: list[dict[str, Any]] = []
        q = re.sub(r"^(re|fw|fwd)\s*:\s*", "", (subject or "").strip(), flags=re.I)
        q = re.sub(r"[【】\[\]()（）「」]", " ", q).strip()
        if len(q) >= 2:
            rows = sb.rpc("comm_search", {**base, "p_query": q[:60]}).execute().data or []
        if len(rows) < limit:
            seen = {r["id"] for r in rows}
            recent = sb.rpc("comm_search", {**base, "p_limit": limit}).execute().data or []
            rows += [r for r in recent if r["id"] not in seen][: limit - len(rows)]
        out = []
        for r in rows[:limit]:
            who = "自分" if r.get("direction") == "outbound" else "相手"
            text = (r.get("subject") or r.get("summary") or "").strip().replace("\n", " ")
            out.append(f"{str(r['occurred_at'])[:10]} {who} {text[:50]}")
        return out
    except Exception as e:  # noqa: BLE001
        print(f"# comm hub context soft-fail: {e}", file=sys.stderr)
        return []


def cmd_link_pending(args: argparse.Namespace) -> int:
    stats = link_pending(client(), apply=bool(args.apply))
    mode = "apply" if args.apply else "dry-run"
    print(
        f"📒 comm link-pending {mode} pending_unlinked={stats['pending_unlinked']} "
        f"matched={stats['matched']} created={stats['created']} skipped={stats['skipped']} "
        f"closed_done={stats['closed_done']} closed_no_action={stats['closed_no_action']} "
        f"reverse={stats['reverse']} reopened={stats['reopened']}"
    )
    for x in stats["_reverse_items"]:
        print(f"  逆向き triage={x['triage_id']} item={x['item_id']} 台帳={x['from']}")
    if args.list:
        for t in stats["_closed_items"]:
            print(
                f"  {str(t.get('occurred_at'))[:10]} {t.get('party_id')} "
                f"{(t.get('subject') or '(件名なし)')[:40]} → {t['to']} ({','.join(t['triage'])})"
            )
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    sb = client()
    if getattr(args, "once_per_day", False):
        hb = read_heartbeat(sb, "comm_reconcile")
        if hb and hb["at"].astimezone(JST).date() == datetime.now(JST).date():
            print(f"⏭ comm reconcile: 今日はもう済み（{hb['at'].astimezone(JST):%H:%M} {hb['source']}）")
            return 0
    c, detail = reconcile_details(sb)
    ok = reconcile_ok(c)
    print(f"📒 comm reconcile {'一致' if ok else '不一致'} " + " ".join(f"{k}={v}" for k, v in c.items()))
    if not ok:
        for line in format_mismatch_ids(detail, limit=50):
            print("  " + line)
    if getattr(args, "slack", False):
        text = reconcile_slack_text(
            c, source=args.source, last_write=read_heartbeat(sb, "comm_write"), detail=detail
        )
        rc = post_slack(text)
        if rc != 0:
            return rc
        write_heartbeat(sb, "comm_reconcile", args.source)
    return 0


def cmd_dangling(args: argparse.Namespace) -> int:
    sb = client()
    rows = dangling_links(sb)
    print(f"📒 comm dangling {len(rows)}件（双子にも無い・読み取りのみ・削除しない）")
    for r in rows:
        print(f"  triage={r['target_id']} item={r['item_id']}")
    if args.exact:
        loose = dangling_links(sb, exact=True)
        print(f"  id 完全一致なし {len(loose)}件（双子で救われている分を含む）")
        for r in loose:
            print(f"  triage={r['target_id']} item={r['item_id']}")
    return 0


def cmd_close_pair(args: argparse.Namespace) -> int:
    r = close_pair(client(), args.triage_id, args.status, apply=bool(args.apply))
    print(f"📒 comm close-pair {'apply' if args.apply else 'dry-run'} {r}")
    return 0 if r.get("ok") else 1


def cmd_ingest_intake(args: argparse.Namespace) -> int:
    try:
        st = ingest_intake(client(), apply=bool(args.apply), limit=args.limit)
    except Exception as e:  # noqa: BLE001 — 本線（台帳書き込み・予備）を止めない
        print(f"# comm intake soft-fail: {type(e).__name__}: {e}", file=sys.stderr)
        return 0
    mode = "apply" if args.apply else "dry-run"
    print(f"📥 comm ingest-intake {mode} new={st['new']} ingested={st['ingested']} rejected={st['rejected']} reasons={st['reasons']}")
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    at = write_heartbeat(client(), args.job, args.source)
    print(f"💓 job_ok:{args.job} {at} {args.source}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s1 = sub.add_parser("sync-parties")
    s1.add_argument("--contact", help="連絡先一覧.yaml のパス（省略時は OneDrive→repo）")
    g1 = s1.add_mutually_exclusive_group()
    g1.add_argument("--dry-run", action="store_true")
    g1.add_argument("--apply", action="store_true")
    s1.set_defaults(func=cmd_sync_parties)

    s2 = sub.add_parser("backfill-md")
    s2.add_argument("--contact")
    s2.add_argument("--folder", action="append", help="対象フォルダ（複数可）")
    s2.add_argument("--recent-days", type=int, default=14, help="これより古い受信は done 扱い")
    s2.add_argument("--skip-parties", action="store_true")
    g2 = s2.add_mutually_exclusive_group()
    g2.add_argument("--dry-run", action="store_true")
    g2.add_argument("--apply", action="store_true")
    s2.set_defaults(func=cmd_backfill_md)

    s4 = sub.add_parser("dedupe", help="md 由来の二重記載（同日時・同向き・同本文）を1行にまとめる")
    g4 = s4.add_mutually_exclusive_group()
    g4.add_argument("--dry-run", action="store_true")
    g4.add_argument("--apply", action="store_true")
    s4.set_defaults(func=cmd_dedupe)

    s5 = sub.add_parser("link-pending", help="台帳とつながっていない /partner の未返信を台帳へつなぐ")
    g5 = s5.add_mutually_exclusive_group()
    g5.add_argument("--dry-run", action="store_true")
    g5.add_argument("--apply", action="store_true")
    s5.add_argument("--list", action="store_true", help="閉じ残しで戻す行を一覧表示")
    s5.set_defaults(func=cmd_link_pending)

    s6 = sub.add_parser("reconcile", help="毎朝の突き合わせ（pending の triage につながる needs_reply で数える・読み取りのみ）")
    s6.add_argument("--slack", action="store_true", help="#ai-hub に3行で投稿し、job_ok:comm_reconcile を書く")
    s6.add_argument("--source", default="gha", help="gha / backup / gha:<押した人>")
    s6.add_argument("--once-per-day", action="store_true", help="今日の job_ok:comm_reconcile があれば何もしない")
    s6.set_defaults(func=cmd_reconcile)

    s9 = sub.add_parser("dangling", help="リンク先の triage 行が無い comm_links を一覧（読み取りのみ）")
    s9.add_argument("--exact", action="store_true", help="双子の読み替えをしない一覧も出す（棚卸し用）")
    s9.set_defaults(func=cmd_dangling)

    s10 = sub.add_parser("close-pair", help="triage と台帳の行を同時に閉じる（片側だけ閉じない）")
    s10.add_argument("--triage-id", required=True)
    s10.add_argument("--status", required=True, choices=sorted(CLOSE_PAIR_STATUS_TO_WORK))
    g10 = s10.add_mutually_exclusive_group()
    g10.add_argument("--dry-run", action="store_true")
    g10.add_argument("--apply", action="store_true")
    s10.set_defaults(func=cmd_close_pair)

    s8 = sub.add_parser("ingest-intake", help="受付の表（comm_intake）の new を台帳へ本登録（失敗しても exit 0）")
    s8.add_argument("--limit", type=int, default=200)
    g8 = s8.add_mutually_exclusive_group()
    g8.add_argument("--dry-run", action="store_true")
    g8.add_argument("--apply", action="store_true")
    s8.set_defaults(func=cmd_ingest_intake)

    s7 = sub.add_parser("heartbeat", help="sync_meta に job_ok:<job> を書く")
    s7.add_argument("--job", required=True)
    s7.add_argument("--source", default="backup")
    s7.set_defaults(func=cmd_heartbeat)

    s3 = sub.add_parser("search")
    s3.add_argument("--party", action="append")
    s3.add_argument("--category", action="append")
    s3.add_argument("--query")
    s3.add_argument("--since")
    s3.add_argument("--limit", type=int, default=30)
    s3.set_defaults(func=cmd_search)

    # チャネル追加の共通入口: メール（パートナー以外）
    for name, target in (("ingest-mail-triage", "ingest-triage"), ("ingest-mail-sent", "ingest-sent")):
        sm = sub.add_parser(name, add_help=False, help=f"jarvis_comm_hub_mail.py {target} へ渡す")
        sm.set_defaults(func=None, mail_cmd=target)

    args, rest = ap.parse_known_args(argv)
    if getattr(args, "mail_cmd", None):
        import jarvis_comm_hub_mail

        return jarvis_comm_hub_mail.main([args.mail_cmd, *rest])
    if rest:
        ap.error(f"unrecognized arguments: {' '.join(rest)}")
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
