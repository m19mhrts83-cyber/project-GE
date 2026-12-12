#!/usr/bin/env python3
"""Jarvis: admin 受信箱に転送で届いたメールが「どのアカウント宛か」を見分ける（アイテム443・2026-12-12）。

個人 Gmail（m19m）は admin@ へ全部転送している。取り込みは admin 受信箱だけを読むので、
宛先（To・Cc・X-Original-To・Resent-To・X-Forwarded-For）が m19m で、admin@ 宛でない物を account=m19m にする。
メールそのものは admin の受信箱にあるので、payload.mailbox_account="admin" に「読む先」を残す
（既読化・本文取得・画像は mailbox_account の token で行い、返信の名義だけ account の token）。
返信の送信は松野さんのボタン・了承の後だけ（ここは見分けるだけ）。

m19m のアドレスはコードに書かず、環境変数 JARVIS_M19M_ADDRESS（GHA はシークレット・Mac は .env.jarvis_private）で渡す。
未設定なら見分けず全部 admin のまま（従来どおり）。
"""
from __future__ import annotations

import os
import re
from email.utils import getaddresses
from typing import Any, Iterable

M19M = "m19m"
ADMIN_DOMAIN = "@livingsupport-matsu.co.jp"
# 宛先を見る順に使うヘッダ（小文字）。Delivered-To は転送先（admin）になるので使わない
TO_HEADERS = ("to", "cc", "x-original-to", "resent-to", "x-forwarded-for")


def normalize_local(addr: str) -> str:
    local = (addr or "").strip().lower().split("@", 1)[0]
    return local.split("+", 1)[0].replace(".", "")


def m19m_local() -> str:
    """m19m の Gmail ローカル部（ドット・+タグを除いた形）。未設定は空。"""
    return normalize_local(os.environ.get("JARVIS_M19M_ADDRESS") or "")


def _addresses(values: Iterable[str]) -> list[str]:
    return [a.lower() for _, a in getaddresses([v for v in values if v]) if a and "@" in a]


def is_m19m_addr(addr: str) -> bool:
    local = m19m_local()
    a = (addr or "").strip().lower()
    if not local or not (a.endswith("@gmail.com") or a.endswith("@googlemail.com")):
        return False
    return normalize_local(a) == local


def detect_to_account(headers: dict[str, str]) -> str:
    """ヘッダ（小文字キー）→ "m19m" か "admin"。m19m 宛で admin@ 宛でない時だけ m19m。"""
    direct = _addresses([headers.get("to", ""), headers.get("cc", "")])
    if any(a.endswith(ADMIN_DOMAIN) for a in direct):
        return "admin"
    pool = direct + _addresses([headers.get(h, "") for h in TO_HEADERS[2:]])
    if any(is_m19m_addr(a) for a in pool):
        return M19M
    return "admin"


# 学校・塾・家族の連絡（人の連絡として mail に上げる）。件名の語は一般的な物だけ。
# 学校・塾のドメインは公開リポに書かず、環境変数 JARVIS_M19M_PEOPLE_DOMAINS（カンマ区切り）で渡す。
PEOPLE_SUBJECT_RE = re.compile(
    r"(保護者|出欠|欠席|遅刻|早退|面談|懇談|登校|下校|送迎|お迎え|参観|運動会|遠足|時間割|"
    r"模試|願書|出願|志願|合否|検定料|家庭連絡|連絡網|緊急連絡|臨時休校|PTA)"
)
PEOPLE_DOMAIN_SUFFIX_RE = re.compile(r"\.ed\.jp$")
PEOPLE_PROMO_RE = re.compile(r"(キャンペーン|セール|クーポン|プレゼント|ギフト|無料体験|体験授業|資料請求|入会|再入会|お得|割引|特典)")


def people_domains() -> set[str]:
    raw = os.environ.get("JARVIS_M19M_PEOPLE_DOMAINS") or ""
    return {d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()}


def is_people_notice(from_email: str, subject: str) -> bool:
    """m19m 宛の学校・塾・家族の連絡か（販促語があれば False）。"""
    if PEOPLE_PROMO_RE.search(subject or ""):
        return False
    dom = (from_email or "").strip().lower().rpartition("@")[2]
    if dom and (dom in people_domains() or PEOPLE_DOMAIN_SUFFIX_RE.search(dom)):
        return True
    return bool(PEOPLE_SUBJECT_RE.search(subject or ""))


def row_fields(to_account: str, kind: str, from_email: str, subject: str) -> tuple[str, str, str]:
    """(account, kind, mailbox_account)。m19m 宛の人の連絡は skim でも mail に上げる。"""
    if to_account != M19M:
        return "admin", kind, "admin"
    if kind != "mail" and is_people_notice(from_email, subject):
        kind = "mail"
    return M19M, kind, "admin"


def mailbox_of(row: dict[str, Any]) -> str:
    """そのメールが実際にある受信箱（既読化・本文取得の token）。"""
    pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return str(pl.get("mailbox_account") or row.get("account") or "admin").strip() or "admin"
