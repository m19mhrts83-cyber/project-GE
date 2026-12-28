#!/usr/bin/env python3
"""同じ物件の別案件（重複案件）を見分ける小さな判定（2026-12-28）。

起きたこと: 業者からの返信メール（件名が「RE: …の物件（価格）の件」）が、元の案件
（ポータルの新着メールから取り込んだ物。件名も指紋も違う）とは別の案件として取り込まれた。
見送りのお断りはメールで送ったが案件には残らず、返信から出来た方の案件が「未判断」のまま
保留リマインドに出続け、見送り済みの物件へ第一問合せをもう一度送ってしまった。

ここでは2つだけを決める（読むだけ。書き込みは呼ぶ側）:
1. find_reply_link … 取り込む返信メールの行を、新しい案件にせず既存の案件へつなぐ先。
   - 同じスレッド（こちらが送った問合せのスレッド）なら、そこへつなぐ。
   - 返信の形（件名が Re:/Fw: か In-Reply-To あり）で、同じ業者（差出のドメインが、既存案件の
     差出・返信先・こちらから送った宛先のどれかのドメインと同じ）、同じ値段、同じ地名なら、そこへつなぐ。
   - 当てはまる案件が2件以上なら、どれにもつながない（今まで通り新しい案件にする）。
2. sibling_send_block … 第一問合せを送る前に、同じ物件の別案件に「見送り」か「送信済み」があれば止める理由。
   - 見送り: 同じ物件（指紋が同じ、または同じ値段・地名で、送る宛先と同じ業者）の別案件が passed。
   - 送信済み: 同じ値段・地名で、同じ業者のドメインへ第一問合せを送った別案件がある（送った記録で見る）。
   - 見送りの「同じ業者」は、別案件で送った宛先か、返信の形の別案件の差出（ポータルの差出は数えない）。
   - 指紋が同じでも業者が違う送信済みは止めない（別の仲介に聞くのは今まで通り）。

フリーメール・自分たちのドメインは「同じ業者」の手がかりにしない（別人を巻き込まないため）。
自分たちの問合せ依頼の控え（件名 [KURASHIFT問合せ依頼]・差出が自分）の行は、見送り・送信の手がかりにしない。
同じ業者・値段・地名の候補が2件以上（業者の自動返信の行など）の時は、問合せを送った案件が1件だけならそこへつなぐ。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import getaddresses
from typing import Any, Iterable

REPLY_LINK_WINDOW_DAYS = 120

_REPLY_SUBJECT = re.compile(r"^\s*(?:re|fw|fwd)\s*[:：]", re.I)
_SENT_STATUSES = ("awaiting_reply", "has_reply", "sending")


def _sj(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def vendor_hosts(*values: Any) -> set[str]:
    """メール欄（"名前 <a@b>" 可・複数可）から業者のドメインだけ。フリーメール・自分は除く。"""
    from jarvis_kurashift_re_inquiry_channel import is_self_email
    from jarvis_vendor_url_lib import email_host

    out: set[str] = set()
    for value in values:
        if not value:
            continue
        for _, addr in getaddresses([str(value)]):
            addr = (addr or "").strip().lower()
            if "@" not in addr or is_self_email(addr):
                continue
            host = email_host({"email": addr})
            if host:
                out.add(host)
    return out


def outbound_hosts_by_deal(messages: Iterable[dict[str, Any]]) -> dict[str, set[str]]:
    """kurashift_re_deal_messages の送信行 → 案件ごとの宛先ドメイン。"""
    out: dict[str, set[str]] = {}
    for m in messages:
        if m.get("direction") != "outbound":
            continue
        hosts = vendor_hosts(m.get("to_email"))
        if hosts:
            out.setdefault(str(m.get("deal_id") or ""), set()).update(hosts)
    return out


def threads_by_deal(messages: Iterable[dict[str, Any]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for m in messages:
        tid = str(m.get("thread_id") or "").strip()
        if tid:
            out.setdefault(str(m.get("deal_id") or ""), set()).add(tid)
    return out


def deal_hosts(deal: dict[str, Any], outbound: dict[str, set[str]] | None = None) -> set[str]:
    sj = _sj(deal)
    hosts = vendor_hosts(sj.get("from"), sj.get("reply_to"))
    hosts |= (outbound or {}).get(str(deal.get("id") or ""), set())
    return hosts


def deal_threads(deal: dict[str, Any], threads: dict[str, set[str]] | None = None) -> set[str]:
    sj = _sj(deal)
    out = {str(x) for x in (deal.get("inquiry_thread_id"), sj.get("inquiry_thread_id"),
                             sj.get("gmail_thread_id")) if x}
    return out | (threads or {}).get(str(deal.get("id") or ""), set())


def is_reply_row(row: dict[str, Any]) -> bool:
    return bool(_REPLY_SUBJECT.match(str(row.get("title") or "")) or _sj(row).get("in_reply_to"))


def _price(deal: dict[str, Any]) -> str:
    from jarvis_kurashift_re_deal_dedupe_merge import price_key

    return price_key(deal.get("price_man"))


def same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """地名が同じか。片方の地名が空なら、もう片方の地名が題名に入っているかで見る。"""
    from jarvis_kurashift_re_deal_dedupe_merge import normalize_area, normalize_title

    na, nb = normalize_area(str(a.get("area") or "")), normalize_area(str(b.get("area") or ""))
    if na and nb:
        return na == nb
    if na:
        return na in normalize_title(str(b.get("title") or ""))
    if nb:
        return nb in normalize_title(str(a.get("title") or ""))
    return False


def same_price_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    pa = _price(a)
    return bool(pa) and pa == _price(b) and same_place(a, b)


def _fp(deal: dict[str, Any]) -> str:
    from jarvis_kurashift_re_deal_dedupe_merge import current_fingerprint

    fp = current_fingerprint(deal)
    return "" if fp.startswith("id:") else fp


def _time(d: dict[str, Any]) -> datetime | None:
    for k in ("first_seen_at", "created_at", "updated_at"):
        v = d.get(k)
        if not v:
            continue
        try:
            t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            continue
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return None


def _live(deal: dict[str, Any]) -> bool:
    return str(deal.get("status") or "") != "archived" and not _sj(deal).get("duplicate_of")


def find_reply_link(
    row: dict[str, Any],
    deals: Iterable[dict[str, Any]],
    *,
    outbound: dict[str, set[str]] | None = None,
    threads: dict[str, set[str]] | None = None,
    days: int = REPLY_LINK_WINDOW_DAYS,
) -> tuple[str, str]:
    """(つなぐ先の deal id, 理由 "thread" / "vendor_price_place")。つながない時は ("", "")。"""
    live = [d for d in deals if _live(d) and d.get("id")]
    tid = str(_sj(row).get("gmail_thread_id") or "").strip()
    if tid:
        by_thread = {str(d["id"]) for d in live if tid in deal_threads(d, threads)}
        if len(by_thread) == 1:
            return next(iter(by_thread)), "thread"
        if len(by_thread) > 1:
            return "", ""
    if not is_reply_row(row):
        return "", ""
    hosts = vendor_hosts(_sj(row).get("from"), _sj(row).get("reply_to"))
    t = _time(row)
    if not hosts or t is None:
        return "", ""
    hits = set()
    for d in live:
        et = _time(d)
        if et is None or abs((t - et).total_seconds()) > days * 86400:
            continue
        if same_price_place(row, d) and hosts & deal_hosts(d, outbound):
            hits.add(str(d["id"]))
    if len(hits) > 1:
        # 業者の自動返信・受付メールも同じ物件の行になっていることがある。問合せを送った案件が1件だけならそこへ
        by_id = {str(d["id"]): d for d in live}
        hits = {h for h in hits if _sent(by_id[h]) or (outbound or {}).get(h, set()) & hosts}
    return (next(iter(hits)), "vendor_price_place") if len(hits) == 1 else ("", "")


_OWN_COPY_PREFIX = re.compile(r"^\s*\[KURASHIFT問合せ依頼\]")


def own_copy(deal: dict[str, Any]) -> bool:
    """自分たちの問合せ依頼の控え（自分から自分へのメールの行）。見送り・送信の手がかりにしない。"""
    from jarvis_kurashift_re_inquiry_channel import is_self_email

    if _OWN_COPY_PREFIX.match(str(deal.get("title") or "")):
        return True
    _, addr = (getaddresses([str(_sj(deal).get("from") or "")]) or [("", "")])[0]
    return bool(addr) and is_self_email(addr)


def _sent(deal: dict[str, Any]) -> bool:
    sj = _sj(deal)
    status = deal.get("inquiry_status") or sj.get("inquiry_status")
    return bool(deal.get("inquiry_sent_at") or sj.get("inquiry_sent_at")) or status in _SENT_STATUSES


def sibling_send_block(
    deal: dict[str, Any],
    to_email: str,
    deals: Iterable[dict[str, Any]],
    *,
    outbound: dict[str, set[str]] | None = None,
) -> dict[str, str] | None:
    """送る前に止める理由 {"reason": "sibling_passed"|"sibling_sent", "sibling_id": …}。止めない時は None。"""
    me = str(deal.get("id") or "")
    to_hosts = vendor_hosts(to_email)
    fp = _fp(deal)
    for d in deals:
        did = str(d.get("id") or "")
        if not did or did == me or str(d.get("status") or "") == "archived" or own_copy(d):
            continue
        # 「同じ業者」は、別案件で実際に送った宛先と、返信の形の別案件の差出だけで見る。
        # ポータルの新着メールの差出（同じサイトから別の物件が何通も来る）を業者とみなさない（2026-12-28）
        sent_hosts = (outbound or {}).get(did, set())
        reply_hosts = vendor_hosts(_sj(d).get("from"), _sj(d).get("reply_to")) if is_reply_row(d) else set()
        near = same_price_place(deal, d)
        if str(d.get("status") or "") == "passed" and (
            (fp and fp == _fp(d)) or (near and to_hosts & (sent_hosts | reply_hosts))
        ):
            return {"reason": "sibling_passed", "sibling_id": did}
        if near and to_hosts & sent_hosts:
            return {"reason": "sibling_sent", "sibling_id": did}
    return None
