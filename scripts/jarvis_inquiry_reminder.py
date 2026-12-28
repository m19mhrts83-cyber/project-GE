#!/usr/bin/env python3
"""511: 問合せ7日待ちの催促下書き。送信は既存メール了承ボタンのみ。

既定/--dry-run はDB読取・件数出力だけ。--apply は下書き/状態/報告を作る。
定時登録は別途了承後。設定・環境アダプタ・手順がパッケージ化の3点。
"""
from __future__ import annotations

from jarvis_mail_archive import apply_archive_bcc

import argparse
import base64
import hashlib
import html
import json
import re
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
from jarvis_vendor_url_lib import email_host

POLICY_PATH = Path(__file__).resolve().parents[1] / "apps/jarvis-dashboard/data/inquiryReminderPolicy.json"
KEY = "inquiry_reminder"
JST = timezone(timedelta(hours=9))


class Skip(ValueError):
    """予約前に止める正常な見送り（返信あり・スレッドなし等）。エラーに数えない。"""


class DraftError(RuntimeError):
    """どの工程で止まったか（stage）と、秘密・名前を含まない理由コード（code）だけを持つ。"""

    def __init__(self, stage: str, code: str, reserved: bool):
        super().__init__(f"{stage}:{code}")
        self.stage, self.code, self.reserved = stage, code, reserved


def error_code(exc: BaseException) -> str:
    """ログに出してよい理由だけ返す（例外の本文は相手のアドレス等を含みうるので出さない）。"""
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status:
        return f"{type(exc).__name__}:{status}"
    msg = str(exc)
    if msg and len(msg) <= 40 and all(c.islower() or c.isdigit() or c == "_" for c in msg):
        return f"{type(exc).__name__}:{msg}"
    return type(exc).__name__


def norm_header(value: Any) -> str:
    """Gmail から読み戻した長いヘッダは折り返され、頭に空白が付く。空白を詰めて比べる。"""
    return " ".join(str(value or "").split())


def policy() -> dict:
    cfg = json.loads(POLICY_PATH.read_text())
    cfg.setdefault("dailyDraftLimit", 5)
    cfg.setdefault("maxInquiryAgeDays", 30)
    limit, max_age = cfg["dailyDraftLimit"], cfg["maxInquiryAgeDays"]
    if (cfg["maxReminders"] != 1 or min(cfg["waitDays"], cfg["afterReminderDays"]) <= 0
            or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0
            or not isinstance(max_age, int) or isinstance(max_age, bool) or max_age <= cfg["waitDays"]):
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
    from jarvis_property_gate_lib import receipt_reason

    if receipt_reason(deal):  # 自分の問合せの受付控え（自動返信）には催促しない（2026-12-27）
        return "receipt"
    sent = timestamp(inquiry.inquiry_fields(deal)["inquiry_sent_at"])
    if not sent:
        return "invalid_date"
    follow = inquiry.sj_of(deal).get(KEY) or {}
    if not follow and not inquiry.inquiry_fields(deal)["inquiry_thread_id"]:
        # Gmail のスレッドが無い問合せ（別経路で送った物）は同じスレッドに催促できない
        return "no_thread"
    if follow:
        followed = timestamp(follow.get("sent_at"))
        if followed and now - followed >= timedelta(days=cfg["afterReminderDays"]):
            return "pass_candidate"
        return "reserved"
    if now - sent < timedelta(days=cfg["waitDays"]):
        return "waiting"
    # 2026-12-26: 8〜11月の問合せ（最長121日前）にも初回の催促下書きが出ていた。古すぎる問合せには催促しない
    if now - sent > timedelta(days=cfg["maxInquiryAgeDays"]):
        return "too_old"
    return "candidate"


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
        raise Skip("empty_thread")
    for m in messages:
        headers = inquiry.header_map((m.get("payload") or {}).get("headers"))
        if not inquiry.is_self_email(parseaddr(headers.get("from", ""))[1]):
            raise Skip("thread_has_reply")
    if first_reminder and len(messages) != 1:
        raise Skip("thread_already_followed_up")
    last = max(messages, key=lambda m: int(m.get("internalDate") or 0))
    h = inquiry.header_map((last.get("payload") or {}).get("headers"))
    to = parseaddr(h.get("to", ""))[1]
    if not to or inquiry.is_self_email(to) or "," in h.get("to", "") or not h.get("message-id"):
        raise Skip("unresolved_reply_headers")
    subject = h.get("subject") or ""
    if not subject:
        raise Skip("missing_subject")
    return {"to": to, "subject": subject if subject.lower().startswith("re:") else "Re: " + subject,
            "in_reply_to": h["message-id"], "references": (h.get("references", "") + " " + h["message-id"]).strip(),
            "message_ids": sorted(str(m["id"]) for m in messages)}


_SUBJECT_PREFIX = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*[:：]\s*)+", re.I)


def base_subject(subject: Any) -> str:
    """「Re:」「RE：」「Fwd:」を外し、空白を詰めた件名（比べる用）。"""
    return " ".join(_SUBJECT_PREFIX.sub("", norm_header(subject)).split())


REPLY_SEARCH_PAGES = 5  # 1ページ100件。メルマガの多い送り元でも、問合せ後の500件までは見る。


def _list_messages(svc: Any, q: str):
    """次のページも見る（2026-12-26: 1ページ20件だけでは、メルマガの多い送り元で返事を取りこぼす）。"""
    token = None
    for _ in range(REPLY_SEARCH_PAGES):
        kw = {"userId": "me", "q": q, "maxResults": 100}
        if token:
            kw["pageToken"] = token
        res = svc.users().messages().list(**kw).execute()
        yield from res.get("messages") or []
        token = res.get("nextPageToken")
        if not token:
            return


_CJK_RUN = re.compile(r"[\u3005\u30f6\u30b1\u4e00-\u9fff]{3,}")
_PLACE_STOP = ("新着", "物件", "依頼", "値下", "紹介", "資料")


def property_keys(deal: dict | None) -> tuple[str, set[str]]:
    """件名で同じ物件かを見る手がかり（価格「NNN万」と、題名の漢字3字の並び）。無ければ空。"""
    if not deal:
        return "", set()
    try:
        price = f"{int(float(deal.get('price_man')))}万"
    except (TypeError, ValueError):
        price = ""
    grams: set[str] = set()
    for run in _CJK_RUN.findall(str(deal.get("title") or "")):
        for i in range(len(run) - 2):
            g = run[i:i + 3]
            if "県" not in g and not any(w in g for w in _PLACE_STOP):
                grams.add(g)
    return price, grams


def same_property_subject(subject: Any, keys: tuple[str, set[str]]) -> bool:
    """件名に、同じ価格（前に数字が続かない）と、題名の地名の3字が両方あるか。"""
    price, grams = keys
    text = norm_header(subject)
    if not price or not grams:
        return False
    if not re.search(r"(?<![\d,，])" + re.escape(price), text):
        return False
    return any(g in text for g in grams)


def _hosts_in(*values: Any) -> set[str]:
    out = set()
    for v in values:
        for part in norm_header(v).split(","):
            addr = parseaddr(part)[1].lower()
            if "@" in addr:
                out.add(addr.rsplit("@", 1)[1])
    return out


def _under_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def replied_elsewhere(svc: Any, context: dict, sent: datetime | None, thread_id: str,
                      deal: dict | None = None) -> bool:
    """問合せの後、別のスレッドで**この問合せ**のやり取りが進んでいるか（読むだけ）。

    2026-12-26: 先方が件名を変えて別スレッドで返事をした物（2件）に、同じスレッドだけ見て催促下書きを作っていた。
    同日の点検: 同じ会社からの別物件の返事まで数えていた（1件は実は別物件の返事）。
    2026-12-27: 同じ会社の別の担当者が、件名を変えて返事をしていた（宛先のアドレスだけ見ていて拾えなかった）。

    見る範囲: 宛先のドメインが会社のもの（フリーメール・ISP でない）なら、そのドメインとの送受信すべて。
    それ以外は、宛先のアドレスからのメールだけ。
    数えるメール: References / In-Reply-To が問合せの Message-ID を含む、件名（Re: を外す）が同じ、
    または（同じドメインの時だけ）件名に同じ価格と題名の地名がある。別物件・お知らせは数えない。
    """
    to = (context.get("to") or "").strip().lower()
    if not to or sent is None:
        return False
    mid = norm_header(context.get("in_reply_to"))
    subj = base_subject(context.get("subject"))
    domain = email_host({"contact_email": to})
    keys = property_keys(deal) if domain else ("", set())
    after = int(sent.timestamp())
    q = f"(from:{domain} OR to:{domain}) after:{after}" if domain else f"from:{to} after:{after}"
    for m in _list_messages(svc, q):
        if m.get("threadId") == thread_id:
            continue
        got = svc.users().messages().get(userId="me", id=m["id"], format="metadata",
                                         metadataHeaders=["From", "To", "Cc", "Subject", "References", "In-Reply-To"]).execute()
        h = inquiry.header_map((got.get("payload") or {}).get("headers"))
        if domain:
            # Gmail の検索は部分一致もあるので、本当に同じ会社のドメインか見直す（別会社を拾わない）
            if not any(_under_domain(x, domain) for x in _hosts_in(h.get("from"), h.get("to"), h.get("cc"))):
                continue
        elif parseaddr(norm_header(h.get("from")))[1].lower() not in ("", to):
            continue
        refs = norm_header(h.get("references", "")) + " " + norm_header(h.get("in-reply-to", ""))
        if (mid and mid in refs) or (subj and base_subject(h.get("subject")) == subj):
            return True
        if domain and same_property_subject(h.get("subject"), keys):
            return True
    return False


def verify_draft(svc: Any, draft_id: str, thread_id: str, context: dict, cfg: dict) -> bytes:
    """Gmail に入った下書きが予約した宛先・件名・本文・返信先と同じか。違えば DraftError。"""
    stored = svc.users().drafts().get(userId="me", id=draft_id, format="raw").execute().get("message") or {}
    stored_raw = stored.get("raw", "")
    stored_bytes = base64.urlsafe_b64decode(stored_raw + "=" * (-len(stored_raw) % 4))
    parsed = BytesParser(policy=email_policy).parsebytes(stored_bytes)
    checks = (("thread", stored.get("threadId") == thread_id),
              ("subject", norm_header(parsed["Subject"]) == norm_header(context["subject"])),
              ("to", parseaddr(str(parsed["To"]))[1] == context["to"]),
              ("body", parsed.get_content().replace("\r\n", "\n").strip() == cfg["body"].strip()),
              ("in_reply_to", norm_header(parsed["In-Reply-To"]) == norm_header(context["in_reply_to"])))
    bad = [name for name, ok in checks if not ok]
    if bad:
        raise DraftError("verify", "stored_draft_mismatch_" + "_".join(bad), True)
    return stored_bytes


def record_ready(sb: Any, deal: dict, follow: dict, tid: str, meta: dict, draft_id: str,
                 stored_bytes: bytes, cfg: dict) -> None:
    created = inquiry.now_iso()
    meta = {**meta, "state": "ready", "draft_id": draft_id, "drafted_at": created, "body": cfg["body"],
            "draft_sha256": hashlib.sha256(stored_bytes).hexdigest()}
    sb.table("triage_items").update({"draft_text": cfg["body"], "payload": {KEY: meta}, "updated_at": created}).eq("id", tid).execute()
    cas_follow(sb, deal, {**follow, "state": "ready", "draft_id": draft_id, "drafted_at": created})


def create_draft(sb: Any, deal: dict, cfg: dict) -> bool:
    # 差し替え: Gmail/DBの環境依存は既存inquiryのアダプタからだけ取得。
    stage, reserved = "read_deal", False
    try:
        deal = inquiry.get_deal(sb, deal["id"])
        if classify(deal, datetime.now(timezone.utc), cfg) != "candidate":
            return False
        tid = triage_id(deal)
        stage = "read_triage"
        if sb.table("triage_items").select("id").eq("id", tid).execute().data:
            return False
        thread_id = inquiry.inquiry_fields(deal)["inquiry_thread_id"]
        if not thread_id:
            raise Skip("missing_thread")
        stage = "gmail_auth"
        account = inquiry.account_for_deal_with_sb(sb, deal)
        svc = inquiry.gmail_for_account(account)
        sender = svc.users().getProfile(userId="me").execute().get("emailAddress", "").strip()
        if not sender:
            raise Skip("sender_profile_empty")
        stage = "read_thread"
        context = reply_context(svc, thread_id, first_reminder=True)
        if replied_elsewhere(svc, context, timestamp(inquiry.inquiry_fields(deal)["inquiry_sent_at"]), thread_id, deal):
            raise Skip("sender_replied_elsewhere")
        # 先に予約。途中失敗/結果不明は予約を残し、自動再作成しない。
        stage = "reserve"
        follow = {"state": "creating", "triage_id": tid, "reserved_at": inquiry.now_iso(), "count": cfg["maxReminders"]}
        deal = cas_follow(sb, deal, follow)
        reserved = True
        meta = {"deal_id": deal["id"], "state": "creating", "thread_id": thread_id, "account": account, **context}
        row = {"id": tid, "status": "pending", "channel": "gmail", "kind": "mail", "lane": "realestate",
               "subject": context["subject"], "from_email": context["to"], "account": account,
               "gmail_thread_id": thread_id, "draft_text": "", "summary": "511 問合せ催促・個別了承待ち",
               "payload": {KEY: meta}, "updated_at": inquiry.now_iso()}
        stage = "triage_insert"
        sb.table("triage_items").insert(row).execute()
        msg = MIMEText(cfg["body"], _charset="utf-8")
        msg["To"], msg["Subject"] = context["to"], context["subject"]
        msg["In-Reply-To"], msg["References"] = context["in_reply_to"], context["references"]
        apply_archive_bcc(msg, sender) if account == "estate" else False
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        stage = "gmail_draft_create"
        draft = svc.users().drafts().create(userId="me", body={"message": {"threadId": thread_id, "raw": raw}}).execute()
        if not draft.get("id"):
            raise DraftError(stage, "missing_draft_id", True)
        stage = "verify"
        stored_bytes = verify_draft(svc, draft["id"], thread_id, context, cfg)
        stage = "record_ready"
        record_ready(sb, deal, follow, tid, meta, draft["id"], stored_bytes, cfg)
        return True
    except (Skip, DraftError):
        raise
    except Exception as exc:
        raise DraftError(stage, error_code(exc), reserved) from exc


def reconcile(sb: Any, *, apply: bool = False) -> dict:
    """予約後に照合で止まった下書き（state=creating・draft_id なし）を Gmail の下書きと突き合わせる。

    スレッドに下書きがちょうど1通あり、予約した宛先・件名・本文・返信先と同じで、
    相手の新着が無い時だけ ready に記録する。送信・下書きの作り直し・Slack 投稿はしない。
    """
    cfg = policy()
    out = {"dry_run": not apply, "creating": 0, "ready": 0, "recorded": 0, "skipped": {}}
    for deal in fetch_deals(sb):
        follow = inquiry.sj_of(deal).get(KEY) or {}
        if follow.get("state") != "creating" or follow.get("draft_id"):
            continue
        out["creating"] += 1
        try:
            rows = sb.table("triage_items").select("*").eq("id", follow["triage_id"]).execute().data or []
            meta = ((rows[0].get("payload") or {}).get(KEY) or {}) if rows else {}
            if not rows or rows[0].get("status") != "pending" or meta.get("state") != "creating":
                raise Skip("triage_not_creating")
            thread_id = meta["thread_id"]
            svc = inquiry.gmail_for_account(meta["account"])
            msgs = svc.users().threads().get(userId="me", id=thread_id, format="minimal").execute().get("messages", [])
            drafts = [m["id"] for m in msgs if "DRAFT" in m.get("labelIds", [])]
            sent = sorted(str(m["id"]) for m in msgs if "DRAFT" not in m.get("labelIds", []))
            if sent != sorted(meta.get("message_ids") or []):
                raise Skip("thread_changed")
            if len(drafts) != 1:
                raise Skip(f"drafts_in_thread_{min(len(drafts), 2)}")
            draft_id, page = "", None
            while not draft_id:
                res = svc.users().drafts().list(userId="me", pageToken=page, maxResults=500).execute()
                draft_id = next((d["id"] for d in res.get("drafts", []) if (d.get("message") or {}).get("id") == drafts[0]), "")
                page = res.get("nextPageToken")
                if not page:
                    break
            if not draft_id:
                raise Skip("draft_id_not_found")
            stored_bytes = verify_draft(svc, draft_id, thread_id, meta, cfg)
            out["ready"] += 1
            if apply:
                record_ready(sb, deal, follow, follow["triage_id"], meta, draft_id, stored_bytes, cfg)
                out["recorded"] += 1
        except (Skip, DraftError) as exc:
            code = exc.code if isinstance(exc, DraftError) else str(exc)
            out["skipped"][code] = out["skipped"].get(code, 0) + 1
            print(f"reconcile_skip:{code}", file=sys.stderr)
        except Exception as exc:
            code = error_code(exc)
            out["skipped"][code] = out["skipped"].get(code, 0) + 1
            print(f"reconcile_error:{code}", file=sys.stderr)
    return out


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
           "invalid_dates": kinds.count("invalid_date"), "no_thread": kinds.count("no_thread"),
           "too_old": kinds.count("too_old"), "receipt": kinds.count("receipt"),
           "created": 0, "skipped": 0, "errors": 0, "skip_reasons": {}, "error_reasons": {}}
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
            except ValueError as exc:  # Skip（予約前の見送り）。DraftError は RuntimeError 側
                # 返信あり・ヘッダ不明など予約前の見送り。枠は使わず次の候補へ（エラーにしない）
                done = False
                out["skipped"] += 1
                out["skip_reasons"][str(exc)] = out["skip_reasons"].get(str(exc), 0) + 1
                print(f"reminder_skip:{exc}", file=sys.stderr)
            except DraftError as exc:
                done = False
                out["errors"] += 1
                key = f"{exc.stage}:{exc.code}"
                out["error_reasons"][key] = out["error_reasons"].get(key, 0) + 1
                # 予約後の失敗は自動で解除・再作成しない（inquiry_reminder.md「失敗と照合」）
                print(f"reminder_error:{key}:{'reserved' if exc.reserved else 'not_reserved'}", file=sys.stderr)
            except Exception as exc:
                done = False
                out["errors"] += 1
                key = f"unknown:{error_code(exc)}"
                out["error_reasons"][key] = out["error_reasons"].get(key, 0) + 1
                print(f"reminder_error:{key}", file=sys.stderr)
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


def repair_content_hash(raw: bytes) -> str:
    """控え修復の内容の印。Gmailの管理ヘッダ・改行・折返しに依存しない。"""
    from email.utils import getaddresses
    parsed = BytesParser(policy=email_policy.clone(refold_source="none")).parsebytes(raw)
    normalize = lambda value: " ".join(str(value or "").split())
    fields = {}
    for name in ("To", "Cc", "Bcc"):
        fields[name] = sorted((normalize(label), addr.casefold()) for label, addr in
                              getaddresses([str(x) for x in parsed.get_all(name, [])]))
    for name in ("Subject", "In-Reply-To", "References"):
        fields[name] = [normalize(x) for x in parsed.get_all(name, [])]
    body = parsed.get_body(preferencelist=("plain",)) if parsed.is_multipart() else parsed
    fields["body"] = normalize(body.get_content() if body else "")
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def repair_archive_draft(sb: Any, tid: str, *, apply: bool = False) -> dict:
    """ready下書きの控えだけ修復。同じtriage IDを維持し、送信はしない。"""
    row = sb.table("triage_items").select("*").eq("id", tid).single().execute().data
    meta = (row.get("payload") or {}).get(KEY) or {}
    if meta.get("state") != "ready" or row.get("status") != "pending" or meta.get("account") != "estate":
        raise ValueError("repair_requires_estate_ready_pending")
    deal = inquiry.get_deal(sb, meta["deal_id"])
    follow = (deal.get("summary_json") or {}).get(KEY) or {}
    if follow.get("state") != "ready" or follow.get("draft_id") != meta["draft_id"] or follow.get("sent_at"):
        raise ValueError("repair_deal_not_ready")
    svc = inquiry.gmail_for_account("estate")
    sender = svc.users().getProfile(userId="me").execute().get("emailAddress", "").strip()
    if not sender:
        raise ValueError("sender_profile_empty")
    stored = svc.users().drafts().get(userId="me", id=meta["draft_id"], format="raw").execute()["message"]
    raw = stored["raw"]
    original = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    actual_hash = hashlib.sha256(original).hexdigest()
    recovering = repair_content_hash(original) == meta.get("repair_expected_content_sha256")
    if stored.get("threadId") != meta["thread_id"] or (actual_hash != meta["draft_sha256"] and not recovering):
        raise ValueError("repair_draft_changed")
    parsed = BytesParser(policy=email_policy.clone(refold_source="none")).parsebytes(original)
    changed = apply_archive_bcc(parsed, sender)
    if not apply or (not changed and not recovering):
        return {"needs_repair": changed or recovering, "applied": False}

    def save_payload(value, expected):
        result = (sb.table("triage_items").update({"payload": value}).eq("id", tid).eq("status", "pending")
                  .filter("payload", "eq", json.dumps(expected, ensure_ascii=False)).execute())
        if not result.data:
            raise ValueError("repair_record_conflict: 下書きを照合してください")

    expected_payload = row["payload"]
    if changed:
        repaired_bytes = parsed.as_bytes()
        # Gmail更新より先に修復予定ハッシュをCAS記録。記録失敗ならGmailに書かない。
        meta = {**meta, "repair_expected_content_sha256": repair_content_hash(repaired_bytes)}
        intent = {**row["payload"], KEY: meta}
        save_payload(intent, expected_payload)
        expected_payload = intent
        encoded = base64.urlsafe_b64encode(repaired_bytes).decode()
        svc.users().drafts().update(userId="me", id=meta["draft_id"], body={"message": {"threadId": meta["thread_id"], "raw": encoded}}).execute()
    verified = verify_draft(svc, meta["draft_id"], meta["thread_id"], meta, {"body": meta["body"]})
    if repair_content_hash(verified) != meta["repair_expected_content_sha256"]:
        raise ValueError("repair_draft_changed")
    cleaned = {k: v for k, v in meta.items() if k != "repair_expected_content_sha256"}
    payload = {**row["payload"], KEY: {**cleaned, "draft_sha256": hashlib.sha256(verified).hexdigest()}}
    save_payload(payload, expected_payload)
    return {"applied": True, "requires_approval": True}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    ap.add_argument("--reconcile", action="store_true",
                    help="照合で止まった予約（creating）を Gmail の下書きと突き合わせる。--apply の時だけ記録")
    ap.add_argument("--repair-archive-draft", metavar="TRIAGE_ID", help="readyの控え不足だけ修復。既定は読取、--applyで同じ下書きとハッシュを更新し再了承待ち")
    args = ap.parse_args()
    if args.repair_archive_draft:
        print(json.dumps(repair_archive_draft(inquiry.sb_client(), args.repair_archive_draft, apply=args.apply)))
        return 0
    if args.reconcile:
        out = reconcile(inquiry.sb_client(), apply=args.apply)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    out = run(inquiry.sb_client(), apply=args.apply)
    print(json.dumps(out, ensure_ascii=False))
    return 1 if out["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
