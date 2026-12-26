#!/usr/bin/env python3
"""
GHA: OneDrive パートナー `5.やり取り.md`（Graph 読取）→
Gmail／Chatwork 未返信判定 → triage_items。

LINE／iMessage は対象外（Mac 夜間トリアージ残）。

2026-11-04: コミュニケーション台帳（comm_items）へ並走書き込み（Phase 1）。
読んだ 5.やり取り.md の直近分を台帳に足し、未返信候補は needs_reply、
triage_items.comm_item_id で台帳とつなぐ。台帳側の失敗では本線を止めない。
無効化: JARVIS_COMM_HUB=0 または --no-comm-hub

  python scripts/jarvis_gha_partner_triage.py --dry-run --limit 10
  python scripts/jarvis_gha_partner_triage.py --push --limit 30
"""
from __future__ import annotations

from jarvis_mail_full_text import body_metadata

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
PARTNER_BASE_REL = (
    "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
)
CONTACT_REL = f"{PARTNER_BASE_REL}/000_共通/連絡先一覧.yaml"
CONTACT_CI = MANUAL / "連絡先一覧.snapshot.yaml"

sys.path.insert(0, str(REPO / "scripts"))


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def materialize_contact(tmp: Path) -> Path:
    from jarvis_onedrive_graph import graph_configured, read_file

    dest = tmp / "連絡先一覧.yaml"
    if graph_configured():
        try:
            dest.write_bytes(read_file("onedrive", CONTACT_REL))
            return dest
        except Exception as e:
            print(f"# contact graph fail: {e}", file=sys.stderr)
    local = Path.home() / "Library/CloudStorage/OneDrive-個人用" / CONTACT_REL
    if local.is_file():
        dest.write_bytes(local.read_bytes())
        return dest
    if CONTACT_CI.is_file():
        dest.write_bytes(CONTACT_CI.read_bytes())
        return dest
    raise SystemExit("連絡先一覧.yaml 不可")


def read_md(folder: str) -> str | None:
    from jarvis_onedrive_graph import graph_configured, read_file

    rel = f"{PARTNER_BASE_REL}/{folder}/5.やり取り.md"
    try:
        if graph_configured():
            return read_file("onedrive", rel).decode("utf-8", errors="replace")
        p = Path.home() / "Library/CloudStorage/OneDrive-個人用" / rel
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        print(f"# md skip {folder}: {e}", file=sys.stderr)
    return None


def heuristic_judge(c: dict[str, Any]) -> dict[str, Any]:
    """未返信候補の識別のみ（Gemini なし・下書きなし）。"""
    subj = c.get("subject") or ""
    return {
        "needs_reply": True,
        "priority": "medium",
        "summary": (c.get("summary") or subj)[:120],
        "reason": "heuristic_unreplied_inbox",
        "draft_text": "",
    }


def maybe_gemini_judge(c: dict[str, Any], *, allow_gemini: bool = False) -> dict[str, Any]:
    """needs_reply / priority / summary / draft_text。ルール版だけ（GHA に定額 AI は無い）。

    2026-12-13: 従量課金の Gemini 判定を外した（59_ 従量課金ゼロ）。allow_gemini は互換のため受けるだけ。
    返信案はダッシュボード・判断デスクで定額 AI（ai_jobs → Mac の係）が作る。
    """
    del allow_gemini
    return heuristic_judge(c)


def _has_gmail_route(p: dict[str, Any]) -> bool:
    return bool(p.get("emails") or p.get("email_domains") or p.get("to_name_hints"))


def _has_chatwork_route(p: dict[str, Any]) -> bool:
    if p.get("chatwork_room_id") or p.get("chatwork_room_ids"):
        return True
    rooms = p.get("chatwork_rooms")
    return isinstance(rooms, dict) and bool(rooms)


def candidates_from_partners(
    *,
    lookback_days: int,
    max_partners: int,
    collect: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    import yaml
    from jarvis_night_triage import (
        find_unreplied,
        find_unreplied_chat,
        parse_yoritoori_text,
    )

    with tempfile.TemporaryDirectory(prefix="jarvis_gha_pt_") as td:
        contact = materialize_contact(Path(td))
        config = yaml.safe_load(contact.read_text(encoding="utf-8")) or {}
        partners = config.get("partners") if isinstance(config, dict) else []
        if not isinstance(partners, list):
            partners = []

        mail_entries: list[dict[str, Any]] = []
        chat_entries: list[dict[str, Any]] = []
        # 返信先: 連絡先一覧の emails 先頭（md 由来の行は From を持たないため）
        reply_to_by_folder: dict[str, str] = {}
        n = 0
        for p in partners:
            folder = (p.get("folder") or "").strip()
            name = (p.get("name") or folder).strip()
            if not folder:
                continue
            want_mail = _has_gmail_route(p)
            want_cw = _has_chatwork_route(p)
            if not want_mail and not want_cw:
                continue
            n += 1
            if n > max_partners:
                break
            emails = p.get("emails") or []
            if isinstance(emails, str):
                emails = [emails]
            first = next((str(e).strip() for e in emails if str(e).strip()), "")
            if first:
                reply_to_by_folder[folder] = first.lower()
            text = read_md(folder)
            if not text:
                continue
            entries = parse_yoritoori_text(text, folder, name)
            if collect is not None:
                collect.extend(entries)
            if want_mail:
                mail_entries.extend(entries)
            if want_cw:
                chat_entries.extend(entries)

        cands = find_unreplied(mail_entries, lookback_days)
        # Chatwork のみ（LINE/iMessage は Mac）
        for c in find_unreplied_chat(chat_entries, lookback_days):
            if (c.get("channel") or "") == "Chatwork":
                cands.append(c)
        for c in cands:
            if (c.get("channel") or "Gmail") != "Chatwork":
                c["reply_to"] = reply_to_by_folder.get(c.get("folder") or "", "")
        cands.sort(key=lambda x: x.get("received_at") or "", reverse=True)
        return cands


# ---- IMP-002 / IMP-005（2026-11-28）: 111 の候補を出す前の絞り込み ----------------
# どちらも「取れなければ従来どおり出す」。読取失敗で候補が消える事故を避けるため、
# 例外は握って None（＝絞らない）を返す。


def chat_message_key(folder: str, channel_raw: str, body: str) -> str:
    """同じ Chatwork 発言を指す鍵: パートナー＋ルーム＋本文の正規化ハッシュ。

    md には発言 ID が残らないため、ルーム（見出しのルーム名）と本文で同一発言を見分ける。
    """
    from jarvis_night_triage import chat_channel_kind, chat_thread_key

    room_key = chat_thread_key(folder or "", channel_raw or "", chat_channel_kind(channel_raw or "") or "")
    norm = "".join((body or "").split())[:300]
    return room_key + "|" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def load_skipped_chat_keys(sb: Any, *, limit: int = 1000) -> set[str] | None:
    """見送り済み（status=skipped）の Chatwork 行の鍵。取れなければ None。"""
    try:
        r = (
            sb.table("triage_items")
            .select("folder,original_body,payload")
            .eq("lane", "partner")
            .eq("kind", "chat")
            .eq("status", "skipped")
            .order("updated_at", desc=True)
            .limit(limit)
            .execute()
        )
        keys: set[str] = set()
        for row in r.data or []:
            payload = row.get("payload") or {}
            ch = payload.get("channel_raw") or ""
            if not ch or not row.get("original_body"):
                continue
            keys.add(chat_message_key(row.get("folder") or "", ch, row.get("original_body") or ""))
        return keys
    except Exception as e:  # noqa: BLE001
        print(f"# skipped-keys lookup soft-fail: {type(e).__name__}", file=sys.stderr)
        return None


def drop_already_skipped(
    cands: list[dict[str, Any]], skipped_keys: set[str] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """IMP-002: 一度見送りになった同じ Chatwork 発言を候補から外す。(残す, 外した)。"""
    if not skipped_keys:
        return cands, []
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for c in cands:
        if (c.get("channel") or "") == "Chatwork" and chat_message_key(
            c.get("folder") or "", c.get("channel_raw") or "", c.get("body") or ""
        ) in skipped_keys:
            dropped.append(c)
        else:
            kept.append(c)
    return kept, dropped


def load_sent_rows(sb: Any, *, limit: int = 500) -> list[dict[str, Any]] | None:
    """判断デスクで「送信済み」になった partner 行（folder と送信時刻）。取れなければ None。"""
    try:
        r = (
            sb.table("triage_items")
            .select("folder,payload,updated_at")
            .eq("lane", "partner")
            .eq("status", "sent")
            .order("updated_at", desc=True)
            .limit(limit)
            .execute()
        )
        return list(r.data or [])
    except Exception as e:  # noqa: BLE001
        print(f"# sent-rows lookup soft-fail: {type(e).__name__}", file=sys.stderr)
        return None


def _later_than(sent_at: datetime, received_raw: str) -> bool:
    """送信が受信より後か。受信が日付だけのときは、翌日以降の送信だけを「後」とみなす（同日は絞らない）。"""
    from datetime import timedelta

    from jarvis_night_triage import parse_received_at

    rec = parse_received_at(received_raw)
    if rec is None:
        return False
    if len((received_raw or "").strip()) < 16:  # 日付のみ
        return sent_at >= rec + timedelta(days=1)
    return sent_at > rec


def _sent_at_from_row(row: dict[str, Any]) -> datetime | None:
    raw = ((row.get("payload") or {}).get("sent_at")) or row.get("updated_at") or ""
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(JST)
    except ValueError:
        return None


def drop_replied_after(
    cands: list[dict[str, Any]],
    md_entries: list[dict[str, Any]],
    sent_rows: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """IMP-005: 相手の発言より後に、同じパートナーへこちらから送った記録があれば候補に上げない。

    記録 = やり取り台帳 md の「自分から送信」行（チャネル不問）＋判断デスクの送信済み行。
    """
    from jarvis_night_triage import parse_received_at

    out_by_folder: dict[str, list[datetime]] = {}
    for e in md_entries or []:
        if e.get("inbound"):
            continue
        ch = e.get("channel") or ""
        if "自分から送信" not in ch:
            continue
        dt = parse_received_at(e.get("received_at") or "")
        if dt:
            out_by_folder.setdefault(e.get("folder") or "", []).append(dt)
    for row in sent_rows or []:
        dt = _sent_at_from_row(row)
        if dt:
            out_by_folder.setdefault(row.get("folder") or "", []).append(dt)

    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for c in cands:
        times = out_by_folder.get(c.get("folder") or "", [])
        if any(_later_than(t, c.get("received_at") or "") for t in times):
            dropped.append(c)
        else:
            kept.append(c)
    return kept, dropped


# ---- 返信済みの pending を閉じる（2026-12-25・アイテム589）------------------------
# drop_replied_after は「新しく出す候補」だけを絞るので、先に pending で入った行は、
# 後から Chatwork やメールで返信してもデスクの確認待ちに残り続けていた。


REPLY_SUBJECT_RE = re.compile(r"^\s*(re|ｒｅ|返信)\s*[:：]", re.I)


def load_pending_partner_rows(sb: Any, *, limit: int = 500) -> list[dict[str, Any]]:
    """この係が入れた pending の partner 行（gha-p- / gha-cw-）。"""
    r = (
        sb.table("triage_items")
        .select("id,kind,channel,folder,subject,received_at,payload")
        .eq("lane", "partner")
        .eq("status", "pending")
        .limit(limit)
        .execute()
    )
    return [x for x in r.data or [] if str(x.get("id") or "").startswith(("gha-p-", "gha-cw-"))]


def find_replied_pending(
    rows: list[dict[str, Any]], md_entries: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], datetime]]:
    """受信より後に、同じ会話へこちらから送った記録がある行と、その返信時刻。

    同じ会話 = Chatwork は同じルーム、メールは同じ件名への Re:。候補の絞り込み（相手単位）より狭い。
    閉じると画面から消えるので、別の話への送信では閉じない。ルーム名・件名が分からない行と「迷った」行も触らない。
    """
    from jarvis_night_triage import (
        chat_channel_kind,
        chat_thread_key,
        normalize_subject,
        parse_received_at,
    )

    def key(folder: str, channel_raw: str, subject: str) -> str | None:
        kind = chat_channel_kind(channel_raw)
        if kind == "Chatwork":
            k = chat_thread_key(folder, channel_raw, kind)
            return None if k.endswith("|") else k
        if kind:
            return None  # LINE・iMessage は見出しだけでは誰の発言か決められない
        subj = normalize_subject(subject or "")
        return f"{folder}|mail|{subj}" if subj else None

    sent: dict[str, list[datetime]] = {}
    for e in md_entries or []:
        ch = e.get("channel") or ""
        if e.get("inbound") or "自分から送信" not in ch:
            continue
        # メールは「Re:」付きの送信だけ。募集案内の一斉送信は件名が同じでも返信ではない
        if chat_channel_kind(ch) is None and not REPLY_SUBJECT_RE.match(e.get("subject") or ""):
            continue
        k = key(e.get("folder") or "", ch, e.get("subject") or "")
        dt = parse_received_at(e.get("received_at") or "")
        if k and dt:
            sent.setdefault(k, []).append(dt)

    out: list[tuple[dict[str, Any], datetime]] = []
    for row in rows:
        payload = row.get("payload") or {}
        if payload.get("loopware_hesitated_at"):
            continue
        ch = str(payload.get("channel_raw") or row.get("channel") or "")
        k = key(row.get("folder") or "", ch, row.get("subject") or "")
        later = [t for t in sent.get(k or "", []) if _later_than(t, row.get("received_at") or "")]
        if later:
            out.append((row, min(later)))
    return out


def close_replied_pending(sb: Any, hits: list[tuple[dict[str, Any], datetime]]) -> int:
    """返信済みの行を done（対応済み）にする。

    sent にしない理由: sent は「draft_text を送った」の意味で、台帳への追記と文体の学習が下書きを送信文として扱う。
    """
    n = 0
    for row, at in hits:
        payload = {
            **(row.get("payload") or {}),
            "replied_match_at": now_iso(),
            "replied_match_sent_at": at.isoformat(timespec="minutes"),
        }
        r = (
            sb.table("triage_items")
            .update({"status": "done", "payload": payload, "updated_at": now_iso()})
            .eq("id", row["id"])
            .eq("status", "pending")  # 画面で先に閉じた行は触らない
            .execute()
        )
        n += len(r.data or [])
    return n


def _readonly_client():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    return create_client(url, key)


def row_from_candidate(c: dict[str, Any], judge: dict[str, Any]) -> dict[str, Any] | None:
    from jarvis_kurashift_re_inquiry_channel import looks_like_self_outbound_body

    # estate 送信の BCC 誤ラベル等は pending に載せない
    if looks_like_self_outbound_body(c.get("body") or ""):
        return None
    needs = bool(judge.get("needs_reply"))
    channel = (c.get("channel") or "Gmail").strip() or "Gmail"
    iid = c.get("id") or hashlib.sha1(
        f"{c.get('folder')}|{channel}|{c.get('received_at')}|{c.get('subject')}".encode()
    ).hexdigest()[:12]
    status = "pending" if needs else "skipped"
    kind = "chat" if channel == "Chatwork" else "mail"
    prefix = "gha-cw-" if channel == "Chatwork" else "gha-p-"
    return {
        "id": f"{prefix}{iid}",
        "lane": "partner",
        "kind": kind,
        "status": status,
        "partner": c.get("partner_name"),
        "folder": c.get("folder"),
        "subject": c.get("subject"),
        "received_at": c.get("received_at"),
        "summary": judge.get("summary") or c.get("summary"),
        "draft_text": judge.get("draft_text") if needs else None,
        "original_body": (c.get("body") or "") or None,
        "priority": "high"
        if (judge.get("priority") or "").startswith("h")
        else ("low" if (judge.get("priority") or "").startswith("l") else "med"),
        "channel": channel,
        "account": "admin",
        "from_email": (c.get("reply_to") or None) if kind == "mail" else None,
        "payload": {
            "source": "gha_partner_triage",
            **body_metadata(c.get("body") or "", truncated=bool(c.get("body_truncated"))),
            "reason": judge.get("reason"),
            "channel_raw": c.get("channel_raw") or c.get("channel"),
        },
        "updated_at": now_iso(),
    }


def comm_hub_sync(
    entries: list[dict[str, Any]],
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    lookback_days: int,
    window_days: int = 30,
    links_out: list[dict[str, Any]] | None = None,
) -> int:
    """Phase 1 並走書き込み。pairs = (候補, triage 行)。triage 行に comm_item_id を足す。

    例外は呼び出し側で握りつぶす（本線を止めない）。戻り値は台帳に存在する件数。
    links_out を渡すと comm_links はここでは書かず、そこへ積む（triage を push した後で実在を確かめて書く。
    push 前に書くと、双子トリガーで入らなかった行へのリンクが dangling になる）。
    """
    from datetime import timedelta

    import jarvis_comm_hub as hub

    now = datetime.now(JST)
    window = now - timedelta(days=window_days)
    recent = now - timedelta(days=lookback_days)
    sb = hub.client()
    # 窓内の既存行（二重記載の別表記を含む）を同一視するため、先に鍵を引いておく
    existing = hub.existing_by_dedupe_key(sb, window.isoformat())
    items: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str, str, str, str]] = set()
    for e in entries:
        row = hub.item_from_md_entry(e, recent_cutoff=recent)
        if row is None or row["occurred_at"] < window.isoformat():
            continue
        dk = hub.dedupe_key(row)
        if row["external_id"] in items or dk in seen or dk in existing:
            continue
        seen.add(dk)
        items[row["external_id"]] = row
    ids = hub.insert_items(sb, list(items.values()))
    ids_by_dk = {hub.dedupe_key(r): ids[x] for x, r in items.items() if x in ids}
    ids_by_dk.update(existing)

    cand_dk: dict[int, tuple[str, str, str, str, str] | None] = {}
    for c, row in pairs:
        crow = hub.item_from_md_entry(
            {**c, "channel": c.get("channel_raw") or c.get("channel")}
        )
        cand_dk[id(row)] = hub.dedupe_key(crow) if crow else None

    needs: list[str] = []
    links: list[dict[str, Any]] = []
    for _c, row in pairs:
        dk = cand_dk.get(id(row))
        iid = ids_by_dk.get(dk) if dk else None
        if not iid:
            continue
        row["comm_item_id"] = iid
        links.append({"item_id": iid, "target_type": "triage_item", "target_id": row["id"]})
        if row.get("status") == "pending":
            needs.append(iid)
    hub.mark_needs_reply(sb, needs)
    if links_out is None:
        hub.link_items(sb, links, verify=False)
    else:
        links_out.extend(links)
    try:  # 前の回や夜の Mac トリアージ由来の未返信もつなぐ（/partner と台帳の件数をそろえる）
        lp = hub.link_pending(sb, apply=True)  # 閉じ残し（triage 側で閉じた needs_reply）も戻す
        lp.pop("_closed_items", None)  # 件名などはログに出さない
        lp.pop("_reverse_items", None)
        print(f"# comm hub link-pending: {lp}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"# comm hub link-pending soft-fail: {e}", file=sys.stderr)
    print(
        f"# comm hub: new={len(items)} known={len(existing)} "
        f"linked={len(links)} needs_reply={len(needs)}",
        file=sys.stderr,
    )
    return len(ids_by_dk)


def protected_status_by_id(sb, ids: list[str], protected: set[str], chunk: int = 80) -> dict[str, str]:
    """id → status（閉じた状態のものだけ）。id で引くので行数上限（既定 1000）に掛からない。"""
    out: dict[str, str] = {}
    uniq = sorted({i for i in ids if i})
    for i in range(0, len(uniq), chunk):
        r = (
            sb.table("triage_items")
            .select("id,status")
            .in_("id", uniq[i : i + chunk])
            .in_("status", sorted(protected))
            .execute()
        )
        for row in r.data or []:
            out[str(row.get("id"))] = str(row.get("status"))
    return out


def push_rows(rows: list[dict[str, Any]]) -> int:
    from supabase import create_client

    from jarvis_triage_payload import keep_remote_payload

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    PROTECTED = {"sent", "skipped", "snoozed", "done", "todoist"}
    remote_map: dict[str, str] = {}
    try:
        # 送る id だけ引く（status で全件引くと 1000 行で切れ、閉じた行が pending に戻る）
        remote_map = protected_status_by_id(sb, [str(x.get("id") or "") for x in rows], PROTECTED)
    except Exception as e:
        print(f"# protect lookup soft-fail: {e}", file=sys.stderr)

    to_up: list[dict[str, Any]] = []
    for row in rows:
        rid = str(row.get("id") or "")
        if rid in remote_map and remote_map[rid] in PROTECTED:
            # 閉じ済みは pending に戻さない
            if row.get("status") == "pending":
                continue
        to_up.append(row)
    if not to_up:
        return 0
    # upsert は payload を丸ごと差し替えるので、116 の投稿済みの印などを引き継ぐ
    keep_remote_payload(sb, to_up)
    # chunk
    n = 0
    for i in range(0, len(to_up), 40):
        chunk = to_up[i : i + 40]
        sb.table("triage_items").upsert(chunk, on_conflict="id").execute()
        n += len(chunk)
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--limit", type=int, default=30, help="判定する候補の上限")
    ap.add_argument("--lookback-days", type=int, default=14)
    ap.add_argument("--max-partners", type=int, default=80)
    ap.add_argument(
        "--no-gemini",
        action="store_true",
        help="互換フラグ（既定で Gemini オフ）。明示してよい。",
    )
    ap.add_argument(
        "--allow-gemini",
        action="store_true",
        help="互換のため残す（2026-12-13 から何もしない。判定はルール版だけ）",
    )
    ap.add_argument(
        "--no-comm-hub",
        action="store_true",
        help="コミュニケーション台帳への並走書き込みをしない",
    )
    args = ap.parse_args(argv)
    use_comm_hub = not args.no_comm_hub and (
        (os.environ.get("JARVIS_COMM_HUB") or "1").strip().lower()
        not in ("0", "false", "no", "off")
    )
    # 既定オフ。JARVIS_TRIAGE_NO_GEMINI=0 かつ --allow-gemini のときのみオン。
    allow_gemini = bool(args.allow_gemini) and (
        (os.environ.get("JARVIS_TRIAGE_NO_GEMINI") or "1").strip().lower()
        not in ("1", "true", "yes", "on")
    )

    md_entries: list[dict[str, Any]] = []
    cands = candidates_from_partners(
        lookback_days=args.lookback_days,
        max_partners=args.max_partners,
        collect=md_entries,
    )
    try:
        sb_ro = _readonly_client()
    except Exception as e:  # noqa: BLE001
        print(f"# triage lookup client soft-fail: {type(e).__name__}", file=sys.stderr)
        sb_ro = None
    sent_rows = load_sent_rows(sb_ro) if sb_ro else None
    cands, replied = drop_replied_after(cands, md_entries, sent_rows)  # IMP-005
    skipped_keys = load_skipped_chat_keys(sb_ro) if sb_ro else None
    cands, reshown = drop_already_skipped(cands, skipped_keys)  # IMP-002
    if replied or reshown:
        print(
            f"# dropped: replied_after={len(replied)} already_skipped={len(reshown)}",
            file=sys.stderr,
        )
    if sb_ro and os.environ.get("JARVIS_TRIAGE_REPLIED_CLOSE_DISABLE") != "1":
        try:  # 閉じ残しの片付け。失敗しても取り込み本体は止めない
            hits = find_replied_pending(load_pending_partner_rows(sb_ro), md_entries)
            write = args.push and not args.dry_run
            closed = close_replied_pending(sb_ro, hits) if write else 0
            print(
                f"# replied pending: matched={len(hits)} closed={closed} ids={[r['id'] for r, _ in hits]}",
                file=sys.stderr,
            )
        except Exception as e:  # noqa: BLE001
            print(f"# replied pending soft-fail: {type(e).__name__}", file=sys.stderr)
    n_mail = sum(1 for c in cands if (c.get("channel") or "Gmail") == "Gmail")
    n_cw = sum(1 for c in cands if (c.get("channel") or "") == "Chatwork")
    print(
        f"# unreplied candidates: total={len(cands)} gmail={n_mail} chatwork={n_cw} "
        f"gemini={'on' if allow_gemini else 'off'}",
        file=sys.stderr,
    )
    rows: list[dict[str, Any]] = []
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    skipped_self = 0
    for c in cands[: args.limit]:
        judge = maybe_gemini_judge(c, allow_gemini=allow_gemini)
        print(
            f"# [{c.get('folder')}][{c.get('channel') or 'Gmail'}] "
            f"needs={judge.get('needs_reply')} {(c.get('subject') or '')[:50]}",
            file=sys.stderr,
        )
        row = row_from_candidate(c, judge)
        if row is None:
            skipped_self += 1
            print(
                f"# skip self-outbound {(c.get('subject') or '')[:50]}",
                file=sys.stderr,
            )
            continue
        rows.append(row)
        pairs.append((c, row))
    if skipped_self:
        print(f"# self-outbound skipped={skipped_self}", file=sys.stderr)

    if args.dry_run or not args.push:
        print(f"📎 partner triage dry-run rows={len(rows)}")
        if rows:
            print(json.dumps(rows[0], ensure_ascii=False, indent=2)[:800])
        return 0

    pending_links: list[dict[str, Any]] = []
    if use_comm_hub:
        try:
            comm_hub_sync(md_entries, pairs, lookback_days=args.lookback_days, links_out=pending_links)
        except Exception as e:  # noqa: BLE001 — 台帳は書き足すだけ。本線は続行
            for row in rows:
                row.pop("comm_item_id", None)
            print(f"# comm hub soft-fail: {type(e).__name__}: {e}", file=sys.stderr)

    n = push_rows(rows)
    print(f"📎 partner triage pushed={n}")
    if pending_links:
        try:  # push 後に実在を確かめてリンクを書く（無い行へは書かない）
            import jarvis_comm_hub as hub

            print(f"# comm hub links written={hub.link_items(hub.client(), pending_links)}/{len(pending_links)}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"# comm hub link soft-fail: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
