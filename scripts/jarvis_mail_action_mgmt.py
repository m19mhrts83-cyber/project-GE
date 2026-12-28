#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""116 メール要対応: 管理会社・仲介の受信を、専用の非公開チャンネルの会社ごとのスレッドへ出す（2026-12-29・アイテム738）。

ここは見分けと出し先だけ。投稿するのは jarvis_mail_action_dio.py の worker（Mac の係）だけで、
#consult の投稿（jarvis_mail_action_slack_post.py）は、ここで「mgmt」と出た物を自分では出さない。

出し先の決まり（迷う物は #consult）:
  - SLACK_CHANNEL_MGMT が空 → 全部 #consult（止める手段）
  - 人が［#consult へ戻す］［#管理会社 へ移す］で決めた差出人 → その通り
  - 管理会社台帳のアドレス・ドメイン、または登録済みのメールのスレッド → 管理会社
    （フリーメール・プロバイダのドメインはアドレスの完全一致だけ。空室などの言葉では見分けない）
  - 原文がそろっていない・古い・係が動いていない・出すのに失敗した → #consult

覚える所（非公開の DB の sync_meta。会社名・アドレスが入るのでリポには置かない）:
  mail_action_mgmt_threads … 会社 → Slack のスレッド・メールのスレッド（書くのは係だけ）
  mail_action_mgmt_senders … 差出人ごとの人の決定（書くのはダッシュボードのボタンだけ）
1通ごとの状態は triage_items.payload.mgmt_route:
  posting / posted / requested（移すボタン）/ returned（戻すボタン）/ fallback・consult（#consult へ）

ログ・標準出力には会社名・差出人・件名・本文を出さない（id と件数だけ）。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Any

from jarvis_mail_full_text import body_sections, original_body_confirmed

CHANNEL_ENV = "SLACK_CHANNEL_MGMT"
VENDOR_TABLE = "kurashift_re_mgmt_vendors"
THREADS_KEY = "mail_action_mgmt_threads"
SENDERS_KEY = "mail_action_mgmt_senders"
HEARTBEAT_KEY = "mail_action_mgmt_worker_at"
BACK_ACTION_ID = "mail_action_mgmt_back"
MOVE_ACTION_ID = "mail_action_mgmt_move"
MAX_BODY_PARTS = 30  # 原文は切らずに分ける。これを超える物は #consult（原文未確認の札）へ
MAX_ATTEMPTS = 3
GMAIL_THREADS_KEPT = 30
TO_CONSULT = ("fallback", "consult", "returned")
JST = timezone(timedelta(hours=9))

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "max_per_run": 3,
    "fresh_hours": 24,
    "worker_alive_hours": 12,
    "trial_notices": 5,
    "shared_domains": [],
}
# 会社のドメインとして使わない（ほかの人も使う）ドメイン。yaml の mgmt.shared_domains で足せる
SHARED_DOMAINS = frozenset(
    "gmail.com googlemail.com yahoo.co.jp yahoo.com ymail.ne.jp icloud.com me.com mac.com outlook.com outlook.jp "
    "hotmail.com hotmail.co.jp live.jp live.com msn.com aol.com docomo.ne.jp ezweb.ne.jp au.com softbank.ne.jp "
    "i.softbank.jp ymobile.ne.jp rakuten.jp nifty.com ocn.ne.jp biglobe.ne.jp so-net.ne.jp plala.or.jp "
    "ybb.ne.jp dion.ne.jp asahi-net.or.jp commufa.jp katch.ne.jp eonet.ne.jp zaq.ne.jp".split()
)
_ADDR = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")


def channel() -> str:
    return (os.environ.get(CHANNEL_ENV) or "").strip()


def as_dict(v: Any) -> dict[str, Any]:
    return dict(v) if isinstance(v, dict) else {}


def route_of(row: dict[str, Any]) -> dict[str, Any]:
    return as_dict(as_dict(row.get("payload")).get("mgmt_route"))


def address_of(row: dict[str, Any]) -> str:
    addr = parseaddr(str(row.get("from_email") or ""))[1].strip().lower()
    return addr if _ADDR.fullmatch(addr) else ""


def sender_key(row: dict[str, Any]) -> str:
    """人の決定を覚える鍵。TypeScript の写し: apps/jarvis-dashboard/lib/maMgmtRoute.ts の mgmtSenderKey。"""
    addr = address_of(row)
    if addr:
        return addr
    folder = str(row.get("folder") or "").strip()
    return f"folder:{folder}" if folder else ""


def parse_time(v: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ---------- 読む ----------

def read_meta(sb: Any, key: str) -> Any:
    rows = sb.table("sync_meta").select("value").eq("key", key).limit(1).execute().data or []
    return rows[0].get("value") if rows else None


def read_doc(sb: Any, key: str) -> dict[str, Any]:
    raw = read_meta(sb, key)
    if isinstance(raw, str) and raw.strip():
        raw = json.loads(raw)
    return as_dict(raw)


def write_meta(sb: Any, key: str, value: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sb.table("sync_meta").upsert({"key": key, "value": value, "updated_at": now}, on_conflict="key").execute()


@dataclass
class Context:
    channel: str
    cfg: dict[str, Any]
    by_address: dict[str, tuple[str, str]] = field(default_factory=dict)
    by_domain: dict[str, tuple[str, str]] = field(default_factory=dict)
    senders: dict[str, str] = field(default_factory=dict)
    threads: dict[str, Any] = field(default_factory=dict)
    heartbeat: datetime | None = None

    def gmail_threads(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, t in as_dict(self.threads.get("companies")).items():
            for g in as_dict(t).get("gmail_threads") or []:
                out[str(g)] = key
        return out

    def worker_alive(self, now: datetime) -> bool:
        hours = float(self.cfg.get("worker_alive_hours") or 12)
        return bool(self.heartbeat and now - self.heartbeat < timedelta(hours=hours))


def index_vendors(vendors: list[dict[str, Any]], shared: frozenset[str]) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]]]:
    """台帳 → (アドレス → 会社, ドメイン → 会社)。会社は (鍵, 表示名)。"""
    by_address: dict[str, tuple[str, str]] = {}
    by_domain: dict[str, tuple[str, str]] = {}
    for v in vendors:
        vid = str(v.get("id") or "")
        if not vid:
            continue
        who = (f"vendor:{vid}", str(v.get("name") or ""))
        for addr in _ADDR.findall(str(v.get("contact_email") or "").lower()):
            by_address.setdefault(addr, who)
            dom = addr.rsplit("@", 1)[1]
            if dom in shared:
                continue
            prev = by_domain.get(dom)
            # 同じドメインの会社が2つ以上なら、どの会社かは決めつけずドメインで1つのスレッドにする
            by_domain[dom] = who if prev is None or prev[0] == who[0] else (f"domain:{dom}", "")
    return by_address, by_domain


def load_context(sb: Any, cfg: dict[str, Any], *, assume_channel: str = "") -> Context | None:
    """出し先の判断に要る物を読む。止めている時は None。読めない時は例外（呼ぶ側が #consult に倒す）。"""
    ch = channel() or assume_channel
    conf = {**DEFAULTS, **as_dict(cfg.get("mgmt"))}
    if not ch or not conf.get("enabled"):
        return None
    vendors: list[dict[str, Any]] = []
    while True:
        page = (
            sb.table(VENDOR_TABLE).select("id,name,contact_email").order("id")
            .range(len(vendors), len(vendors) + 999).execute().data or []
        )
        vendors.extend(page)
        if len(page) < 1000:
            break
    shared = SHARED_DOMAINS | {str(d).lower() for d in conf.get("shared_domains") or []}
    by_address, by_domain = index_vendors(vendors, shared)
    senders = {
        str(k): str(as_dict(v).get("to") or "") for k, v in as_dict(read_doc(sb, SENDERS_KEY).get("senders")).items()
    }
    return Context(ch, conf, by_address, by_domain, senders, read_doc(sb, THREADS_KEY), parse_time(read_meta(sb, HEARTBEAT_KEY)))


# ---------- 伏せる物 ----------

# 専用チャンネルは原文をそのまま載せる（松野さん 12/29）。口座番号・カード番号だけは伏せたと分かる形にする。
# パスワード・認証コードは、投稿の共通処理（jarvis_mail_full_text.redact_credentials）が伏せる。
_ACCOUNT_NO = re.compile(
    r"((?:口座番号|(?:普通|当座|貯蓄)(?:預金|口座)?)[\s\u3000]*(?:口座番号|番号|No\.?)?[\s\u3000]*(?:は|[:：])?[\s\u3000]*"
    r"(?:(?:普通|当座|貯蓄)(?:預金)?[\s\u3000]*)?[（(「]?)(\d(?:[-－ ]?\d){5,7})(?![-－]?\d)")
_YUCHO_NO = re.compile(r"(記号[\s\u3000]*[:：]?[\s\u3000]*)(\d{5})([^\d]{0,8}番号[\s\u3000]*[:：]?[\s\u3000]*)(\d{6,8})(?!\d)")
_CARD_NO = re.compile(r"(?<![\d-])(?:\d{4}(?:[-－ ]?\d{4}){3}|3\d{3}[-－ ]?\d{6}[-－ ]?\d{5})(?![\d-])")


def _luhn(digits: str) -> bool:
    ns = [int(c) for c in digits][::-1]
    return sum(ns[0::2]) % 10 == sum(sum(divmod(2 * n, 10)) for n in ns[1::2]) * 9 % 10


def mask_account_numbers(text: str) -> str:
    def card(m: re.Match[str]) -> str:
        return "【伏せ：カード番号】" if _luhn(re.sub(r"\D", "", m.group())) else m.group()

    text = _CARD_NO.sub(card, text)
    text = _YUCHO_NO.sub(r"\1【伏せ：口座番号】\3【伏せ：口座番号】", text)
    return _ACCOUNT_NO.sub(r"\1【伏せ：口座番号】", text)


# ---------- 見分け ----------

def eligible(row: dict[str, Any]) -> bool:
    """116 のメールか。業者返信（516）・催促（511）・チャットは対象外。"""
    pl = as_dict(row.get("payload"))
    if str(row.get("kind") or "").lower() != "mail" or str(row.get("id") or "").lower().startswith("re-vendor-"):
        return False
    return not (pl.get("re_vendor_reply") or pl.get("inquiry_reminder"))


def match_company(row: dict[str, Any], ctx: Context) -> tuple[str, str] | None:
    """管理会社・仲介なら (会社の鍵, 台帳の名前)。違う・分からない時は None。"""
    if not eligible(row):
        return None
    key = sender_key(row)
    choice = ctx.senders.get(key) if key else None
    if choice == "consult":
        return None
    addr = address_of(row)
    if addr in ctx.by_address:
        return ctx.by_address[addr]
    if addr and addr.rsplit("@", 1)[1] in ctx.by_domain:
        return ctx.by_domain[addr.rsplit("@", 1)[1]]
    known = ctx.gmail_threads().get(str(row.get("gmail_thread_id") or "") or "-")
    if known:
        return known, ""
    if choice == "mgmt":
        return f"sender:{key}", ""
    return None


def ready(row: dict[str, Any]) -> bool:
    return original_body_confirmed(row) and len(body_sections(str(row.get("original_body") or ""))) <= MAX_BODY_PARTS


def destination(row: dict[str, Any], ctx: Context | None, *, worker_alive: bool, now: datetime | None = None) -> str:
    """'mgmt' か 'consult'。係と #consult の投稿側が同じこの関数で決める。"""
    if ctx is None or not worker_alive or not eligible(row):
        return "consult"
    now = now or datetime.now(timezone.utc)
    rt = route_of(row)
    status = str(rt.get("status") or "")
    if status in TO_CONSULT:
        return "consult"
    if status == "posted" and not row.get("_reply_wait"):
        return "mgmt"
    # #consult で原文待ちの札がもう出ている物は、同じ札で続ける
    pending = as_dict(as_dict(row.get("payload")).get("slack_ma_pending"))
    if pending.get("channel") and pending["channel"] != ctx.channel:
        return "consult"
    if not ready(row):
        return "consult"
    fresh = timedelta(hours=float(ctx.cfg.get("fresh_hours") or 24))
    if status == "requested":
        at = parse_time(rt.get("at"))
        return "mgmt" if at and now - at < fresh else "consult"
    if match_company(row, ctx) is None:
        return "consult"
    if row.get("_reply_wait"):
        return "mgmt"
    at = parse_time(row.get("created_at"))
    return "mgmt" if at and now - at < fresh else "consult"


# ---------- カードのボタン ----------

def _button(label: str, action_id: str, value: str) -> dict[str, Any]:
    return {"type": "button", "text": {"type": "plain_text", "text": label, "emoji": True},
            "action_id": action_id, "value": value}


def move_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """#consult のカードに足す［#管理会社 へ移す］（使っていない時・チャット等には出さない）。"""
    if not channel() or not eligible(row) or not sender_key(row):
        return []
    return [_button("#管理会社 へ移す", MOVE_ACTION_ID, f"ma:mgmtmove:{row.get('id')}")]


def back_button(tid: str) -> dict[str, Any]:
    return _button("#consult へ戻す", BACK_ACTION_ID, f"ma:mgmtback:{tid}")
