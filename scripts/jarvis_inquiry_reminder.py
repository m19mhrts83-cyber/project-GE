#!/usr/bin/env python3
"""511: 問合せ7日待ちの催促下書き。送信は既存メール了承ボタンのみ。

既定/--dry-run はDB読取・件数出力だけ。--apply は下書き/状態/報告を作る。
定時登録は別途了承後。設定・環境アダプタ・手順がパッケージ化の3点。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import sys
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.parser import BytesParser
from email.policy import default as email_policy
from email.utils import parseaddr
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_kurashift_re_inquiry as inquiry

POLICY_PATH = Path(__file__).resolve().parents[1] / "apps/jarvis-dashboard/data/inquiryReminderPolicy.json"
KEY = "inquiry_reminder"
JST = timezone(timedelta(hours=9))


def policy() -> dict:
    cfg = json.loads(POLICY_PATH.read_text())
    cfg.setdefault("dailyDraftLimit", 5)
    limit = cfg["dailyDraftLimit"]
    if (cfg["maxReminders"] != 1 or min(cfg["waitDays"], cfg["afterReminderDays"]) <= 0
            or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0):
        raise ValueError("invalid_reminder_policy")
    return cfg


def timestamp(value: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else None
    except (ValueError, TypeError):
        return None


def active(deal: dict, cfg: dict) -> bool:
    sj = inquiry.sj_of(deal)
    viewing = sj.get("viewing") or {}
    return (
        inquiry.inquiry_fields(deal)["inquiry_status"] == "awaiting_reply"
        and deal.get("status") not in cfg["excludedStatuses"]
        and viewing.get("step") not in cfg["excludedViewingSteps"]
    )


def classify(deal: dict, now: datetime, cfg: dict) -> str:
    if not active(deal, cfg):
        return "excluded"
    sent = timestamp(inquiry.inquiry_fields(deal)["inquiry_sent_at"])
    if not sent:
        return "invalid_date"
    follow = inquiry.sj_of(deal).get(KEY) or {}
    if follow:
        followed = timestamp(follow.get("sent_at"))
        if followed and now - followed >= timedelta(days=cfg["afterReminderDays"]):
            return "pass_candidate"
        return "reserved"
    return "candidate" if now - sent >= timedelta(days=cfg["waitDays"]) else "waiting"


def reserved_on(deal: dict, day: Any) -> bool:
    """日本時間でこの日に予約した催促（下書き途中・失敗を含む）か。"""
    at = timestamp((inquiry.sj_of(deal).get(KEY) or {}).get("reserved_at"))
    return at is not None and at.astimezone(JST).date() == day


def daily_plan(deals: list[dict], kinds: list[str], now: datetime, cfg: dict) -> tuple[list[dict], int]:
    """1日の上限内の空き枠と、返事待ちになった日が新しい順の候補。"""
    day = now.astimezone(JST).date()
    used = sum(reserved_on(d, day) for d in deals)
    queue = [d for d, k in zip(deals, kinds) if k == "candidate"]
    # 同時刻は id で固定順。日時不明は classify で対象外済み。
    queue.sort(key=lambda d: str(d.get("id") or ""))
    queue.sort(key=lambda d: timestamp(inquiry.inquiry_fields(d)["inquiry_sent_at"]), reverse=True)
    return queue, max(0, cfg["dailyDraftLimit"] - used)


def fetch_deals(sb: Any) -> list[dict]:
    # 状態列未適用のsummary_json環境も扱う。順序固定・ページングして件数を欠かさない。
    rows, offset = [], 0
    while True:
        page = sb.table("kurashift_re_deals").select("*").order("id").range(offset, offset + 499).execute().data or []
        rows.extend(page)
        if len(page) < 500:
            return rows
        offset += len(page)


def property_key(deal: dict) -> str:
    from jarvis_kurashift_re_deal_dedupe_merge import deal_fingerprint
    return str(deal.get("property_fingerprint") or inquiry.sj_of(deal).get("property_fingerprint") or deal_fingerprint(deal))


def triage_id(deal: dict) -> str:
    return "inquiry-reminder-" + hashlib.sha256(property_key(deal).encode()).hexdigest()[:32]


def cas_follow(sb: Any, deal: dict, follow: dict) -> dict:
    sj = inquiry.sj_of(deal)
    patch = {"summary_json": {**sj, KEY: follow}, "updated_at": inquiry.now_iso()}
    q = sb.table("kurashift_re_deals").update(patch).eq("id", deal["id"])
    q = q.eq("status", deal["status"]) if deal.get("status") is not None else q.is_("status", "null")
    if "inquiry_status" in deal:
        q = q.eq("inquiry_status", deal["inquiry_status"]) if deal["inquiry_status"] is not None else q.is_("inquiry_status", "null")
    if deal.get("summary_json") is None:
        q = q.is_("summary_json", "null")
    else:
        q = q.filter("summary_json", "eq", json.dumps(deal["summary_json"], ensure_ascii=False))
    rows = q.execute().data or []
    if not rows:
        raise RuntimeError("reminder_state_changed")
    return {**deal, **patch}


def reply_context(svc: Any, thread_id: str, *, first_reminder: bool = False) -> dict:
    full = svc.users().threads().get(userId="me", id=thread_id, format="full").execute()
    messages = [m for m in full.get("messages", []) if "DRAFT" not in m.get("labelIds", [])]
    if not messages:
        raise ValueError("empty_thread")
    for m in messages:
        headers = inquiry.header_map((m.get("payload") or {}).get("headers"))
        if not inquiry.is_self_email(parseaddr(headers.get("from", ""))[1]):
            raise ValueError("thread_has_reply")
    if first_reminder and len(messages) != 1:
        raise ValueError("thread_already_followed_up")
    last = max(messages, key=lambda m: int(m.get("internalDate") or 0))
    h = inquiry.header_map((last.get("payload") or {}).get("headers"))
    to = parseaddr(h.get("to", ""))[1]
    if not to or inquiry.is_self_email(to) or "," in h.get("to", "") or not h.get("message-id"):
        raise ValueError("unresolved_reply_headers")
    subject = h.get("subject") or ""
    if not subject:
        raise ValueError("missing_subject")
    return {"to": to, "subject": subject if subject.lower().startswith("re:") else "Re: " + subject,
            "in_reply_to": h["message-id"], "references": (h.get("references", "") + " " + h["message-id"]).strip(),
            "message_ids": sorted(str(m["id"]) for m in messages)}


def create_draft(sb: Any, deal: dict, cfg: dict) -> bool:
    # 差し替え: Gmail/DBの環境依存は既存inquiryのアダプタからだけ取得。
    deal = inquiry.get_deal(sb, deal["id"])
    if classify(deal, datetime.now(timezone.utc), cfg) != "candidate":
        return False
    tid = triage_id(deal)
    if sb.table("triage_items").select("id").eq("id", tid).execute().data:
        return False
    thread_id = inquiry.inquiry_fields(deal)["inquiry_thread_id"]
    if not thread_id:
        raise ValueError("missing_thread")
    account = inquiry.account_for_deal_with_sb(sb, deal)
    svc = inquiry.gmail_for_account(account)
    context = reply_context(svc, thread_id, first_reminder=True)
    # 先に予約。途中失敗/結果不明は予約を残し、自動再作成しない。
    follow = {"state": "creating", "triage_id": tid, "reserved_at": inquiry.now_iso(), "count": cfg["maxReminders"]}
    deal = cas_follow(sb, deal, follow)
    meta = {"deal_id": deal["id"], "state": "creating", "thread_id": thread_id, "account": account, **context}
    row = {"id": tid, "status": "pending", "channel": "gmail", "kind": "mail", "lane": "realestate",
           "subject": context["subject"], "from_email": context["to"], "account": account,
           "gmail_thread_id": thread_id, "draft_text": "", "summary": "511 問合せ催促・個別了承待ち",
           "payload": {KEY: meta}, "updated_at": inquiry.now_iso()}
    sb.table("triage_items").insert(row).execute()
    msg = MIMEText(cfg["body"], _charset="utf-8")
    msg["To"], msg["Subject"] = context["to"], context["subject"]
    msg["In-Reply-To"], msg["References"] = context["in_reply_to"], context["references"]
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    draft = svc.users().drafts().create(userId="me", body={"message": {"threadId": thread_id, "raw": raw}}).execute()
    if not draft.get("id"):
        raise RuntimeError("missing_draft_id")
    stored = svc.users().drafts().get(userId="me", id=draft["id"], format="raw").execute().get("message") or {}
    stored_raw = stored.get("raw", "")
    stored_bytes = base64.urlsafe_b64decode(stored_raw + "=" * (-len(stored_raw) % 4))
    parsed = BytesParser(policy=email_policy).parsebytes(stored_bytes)
    if (stored.get("threadId") != thread_id or str(parsed["Subject"]) != context["subject"]
            or parseaddr(str(parsed["To"]))[1] != context["to"]
            or parsed.get_content().replace("\r\n", "\n").strip() != cfg["body"].strip()
            or str(parsed["In-Reply-To"]) != context["in_reply_to"]):
        raise RuntimeError("stored_draft_mismatch")
    created = inquiry.now_iso()
    meta.update({"state": "ready", "draft_id": draft["id"], "drafted_at": created, "body": cfg["body"], "draft_sha256": hashlib.sha256(stored_bytes).hexdigest()})
    sb.table("triage_items").update({"draft_text": cfg["body"], "payload": {KEY: meta}, "updated_at": created}).eq("id", tid).execute()
    cas_follow(sb, deal, {**follow, "state": "ready", "draft_id": draft["id"], "drafted_at": created})
    return True


def report(sb: Any, deals: list[dict], cfg: dict) -> int:
    from jarvis_mail_action_slack_post import ma_url
    from jarvis_action_keys import signing_key
    from jarvis_property_gate_lib import post_slack
    now = datetime.now(timezone.utc)
    cards, pass_deals = [], []
    for deal in deals:
        kind = classify(deal, now, cfg)
        follow = inquiry.sj_of(deal).get(KEY) or {}
        if kind == "pass_candidate" and not follow.get("pass_report_started_at"):
            acct = inquiry.account_for_deal_with_sb(sb, deal)
            reply_context(inquiry.gmail_for_account(acct), inquiry.inquiry_fields(deal)["inquiry_thread_id"])
            pass_deals.append(deal)
        if kind != "reserved" or follow.get("state") != "ready":
            continue
        rows = sb.table("triage_items").select("*").eq("id", follow["triage_id"]).execute().data or []
        if not rows or rows[0].get("status") != "pending":
            continue
        row = rows[0]
        meta = (row.get("payload") or {}).get(KEY) or {}
        if meta.get("state") != "ready" or meta.get("report_started_at"):
            continue
        cards.append(row)
    if not cards and not pass_deals:
        return 0
    if not signing_key("mail"):
        raise RuntimeError("mail_action_key_missing")
    # 報告も不確定なタイムアウトで繰り返さない。結果不明は手動照合。
    for deal in pass_deals:
        cas_follow(sb, deal, {**inquiry.sj_of(deal)[KEY], "pass_report_started_at": inquiry.now_iso()})
    total = 0
    for start in range(0, max(1, len(cards)), 10):
        batch = cards[start:start + 10]
        text = (f"【報告】511 問合せ催促候補 {len(cards)}件" if cards else "【報告】511 問合せ見送り候補")
        if start == 0 and pass_deals:
            text += f"\n催促後も{cfg['afterReminderDays']}日返事なし：見送り候補 {len(pass_deals)}件（判断待ち）"
        blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
        for row in batch:
            pl = dict(row["payload"])
            pl[KEY] = {**pl[KEY], "report_started_at": inquiry.now_iso()}
            claimed = (sb.table("triage_items").update({"payload": pl}).eq("id", row["id"])
                       .eq("status", "pending").filter("payload", "eq", json.dumps(row["payload"], ensure_ascii=False)).execute().data or [])
            if not claimed:
                continue
            label = html.escape(str(row.get("subject") or "問合せ催促"))[:160]
            blocks += [{"type": "section", "text": {"type": "mrkdwn", "text": label}},
                       {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "内容確認・この1通を了承"}, "url": ma_url(row["id"], "reply")}]}]
        claimed_count = (len(blocks) - 1) // 2
        if not claimed_count and not (start == 0 and pass_deals):
            continue
        if cards:
            text = text.replace(f"催促候補 {len(cards)}件", f"催促候補 {claimed_count}件")
            blocks[0]["text"]["text"] = text
        res = post_slack("report", text, blocks=blocks, agent="511", username="511 問合せ催促")
        if not res.get("ok"):
            raise RuntimeError("reminder_report_unconfirmed")
        total += claimed_count
    return total


def run(sb: Any, *, apply: bool = False) -> dict:
    cfg, now, deals = policy(), datetime.now(timezone.utc), fetch_deals(sb)
    kinds = [classify(d, now, cfg) for d in deals]
    out = {"dry_run": not apply, "awaiting_reply": sum(active(d, cfg) for d in deals),
           "overdue_7_days": sum(active(d, cfg) and (t := timestamp(inquiry.inquiry_fields(d)["inquiry_sent_at"])) is not None and now - t >= timedelta(days=cfg["waitDays"]) for d in deals),
           "excluded_113": sum(inquiry.inquiry_fields(d)["inquiry_status"] == "awaiting_reply" and (inquiry.sj_of(d).get("viewing") or {}).get("step") in cfg["excludedViewingSteps"] for d in deals),
           "draft_candidates": kinds.count("candidate"), "pass_candidates": kinds.count("pass_candidate"),
           "invalid_dates": kinds.count("invalid_date"), "created": 0, "errors": 0}
    queue, slots = daily_plan(deals, kinds, now, cfg)
    out.update({"daily_limit": cfg["dailyDraftLimit"], "daily_used": cfg["dailyDraftLimit"] - slots,
                "today_planned": min(slots, len(queue)), "deferred": max(0, len(queue) - slots)})
    if apply:
        # property単位の予約IDが重複レコード経由の2通目も防ぐ。
        # 予約まで進んだもの（失敗含む）だけ枠を使う。予約前に止まった物件は次の候補で埋める。
        day, used, attempted = now.astimezone(JST).date(), 0, 0
        for deal in queue:
            if used >= slots:
                break
            attempted += 1
            try:
                done = create_draft(sb, deal, cfg)
                out["created"] += int(done)
            except ValueError as exc:
                # 返信あり・スレッド不明など「今は催促できない物件」。失敗ではなく除外（理由コードだけ記録）。
                done = False
                out["skipped"] = out.get("skipped", 0) + 1
                print(f"reminder_skip:{exc}", file=sys.stderr)
            except Exception as exc:
                done = False
                out["errors"] += 1
                print(f"reminder_error:{type(exc).__name__}:{str(exc)[:80]}", file=sys.stderr)
            if done:
                used += 1
            else:
                try:
                    used += int(reserved_on(inquiry.get_deal(sb, deal["id"]), day))
                except Exception:
                    used += 1  # 予約の有無が読めない時は枠を使ったとみなす（超過より安全側）
        out["deferred"] = len(queue) - attempted  # 翌日以降に回す件数
        out["reported"] = report(sb, fetch_deals(sb), cfg)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    out = run(inquiry.sb_client(), apply=args.apply)
    print(json.dumps(out, ensure_ascii=False))
    return 1 if out["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
