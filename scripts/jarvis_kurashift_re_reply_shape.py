#!/usr/bin/env python3
"""「自分の問合せに業者が返してきたメール」の形かを見る小さな判定（アイテム740・2026-12-29）。

起きたこと: サイトの問合せフォームから聞いた物件に業者が返してきたメールが、件名に Re: も値段も無いため
元の案件へつながらず、別の案件として取り込まれた。点数が低いので、自動の見送りで候補から消えていた。

ここでは形だけを見る（読むだけ・DB にも Gmail にも触らない）。True の行は、点数や地名を理由に自動で
見送りにしない（受付終了・30日放置の整理は今まで通り）。どの物件の返信かは、ここでは決めない。

True になる形（どちらか）:
1. 件名が Re:/Fw: か In-Reply-To あり。
2. 冒頭に自分宛ての宛名があり、「お問い合わせ…ありがとう／いただき／承りました」のお礼がある。
外すもの: ポータルの自動メール・自分の控え・紹介フォーム由来・Grok の調査・件名が賃貸の募集や融資の話。
"""
from __future__ import annotations

import re
from email.utils import parseaddr
from typing import Any

FLAG = "vendor_reply"

_INQUIRY_THANKS = re.compile(
    r"お?問い?合わ?せ[^。\n]{0,20}(?:ありがとう|有難う|有り難う|いただき|頂き|頂戴|くださり|下さり|承りました)"
)
# 物件ごとの受付通知や読み物を自動で送ってくるサイト（業者本人の返信ではない）
_PORTAL_HOSTS = ("rakumachi.jp", "kenbiya.com", "athome.jp", "form-mailer.jp", "orange-cloud7.com", "njc-web.jp")
_NOT_PURCHASE_TITLE = re.compile(r"空室|募集|賃貸管理|管理会社|融資")


def _sj(row: dict[str, Any]) -> dict[str, Any]:
    sj = row.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def _from_portal(from_hdr: str) -> bool:
    host = (parseaddr(from_hdr)[1] or "").lower().rpartition("@")[2]
    return any(host == h or host.endswith("." + h) for h in _PORTAL_HOSTS)


def is_vendor_reply(row: dict[str, Any]) -> bool:
    """kurashift_re_deals の行（取込前の行も可）が、自分の問合せへの業者の返信の形か。"""
    from jarvis_kurashift_re_inquiry_channel import _ADDRESSED_TO_SELF_HEAD
    from jarvis_kurashift_re_sibling_deals import is_reply_row, own_copy

    sj = _sj(row)
    if sj.get(FLAG):
        return True
    from_hdr = str(sj.get("from") or "")
    title = str(row.get("title") or "")
    if not from_hdr or row.get("source") == "mail_grok" or sj.get("kamiooya_intro"):
        return False
    if own_copy(row) or _from_portal(from_hdr) or _NOT_PURCHASE_TITLE.search(title):
        return False
    if is_reply_row(row):
        return True
    text = f"{title}\n{sj.get('snippet') or ''}"
    return bool(_ADDRESSED_TO_SELF_HEAD.search(text) and _INQUIRY_THANKS.search(text))
