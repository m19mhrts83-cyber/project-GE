# -*- coding: utf-8 -*-
"""
個人 Gmail から送信したメールを admin@livingsupport-matsu.co.jp に BCC 控えする。

環境変数:
  GMAIL_ARCHIVE_BCC          控え先（未設定時: admin@livingsupport-matsu.co.jp）
  GMAIL_ARCHIVE_BCC_DISABLE  1/true/yes で従来の個人名義のみ無効化（Estateには効かない）
  GMAIL_ARCHIVE_BCC_SOURCES  カンマ区切りで BCC 対象の送信元アドレス（未設定時は下記既定2件）
"""

from __future__ import annotations

import os
from email.utils import getaddresses

DEFAULT_ARCHIVE_BCC = "admin@livingsupport-matsu.co.jp"
DEFAULT_SOURCE_ACCOUNTS = frozenset(
    {
        "matsuno.estate@gmail.com",
        "m19m.hrts83@gmail.com",
    }
)


def archive_bcc_disabled() -> bool:
    return os.environ.get("GMAIL_ARCHIVE_BCC_DISABLE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def archive_bcc_address() -> str:
    return os.environ.get("GMAIL_ARCHIVE_BCC", DEFAULT_ARCHIVE_BCC).strip()


def archive_bcc_source_accounts() -> set[str]:
    raw = os.environ.get("GMAIL_ARCHIVE_BCC_SOURCES", "").strip()
    if raw:
        return {a.strip().lower() for a in raw.split(",") if a.strip()}
    return set(DEFAULT_SOURCE_ACCOUNTS)


def apply_archive_bcc(msg, sender_email: str | None) -> bool:
    """
    個人 Gmail からの送信時、msg に Bcc 控えを付与する。
    付与した場合 True。
    """
    sender = next((a.lower() for _, a in getaddresses([sender_email or ""]) if a), "")
    # Estate は本人決定による必須控え。既存の個人名義設定は維持する。
    mandatory = sender == "matsuno.estate@gmail.com"
    if not mandatory:
        sender = (sender_email or "").strip().lower()
    if not mandatory and (archive_bcc_disabled() or sender not in archive_bcc_source_accounts()):
        return False
    bcc = DEFAULT_ARCHIVE_BCC if mandatory else archive_bcc_address()
    if not bcc:
        return False
    if not mandatory:
        # 従来名義は main の控え設定・振る舞いを維持する。
        existing = (msg.get("Bcc") or "").strip()
        addrs = {addr.lower() for _, addr in getaddresses([existing, bcc]) if addr}
        if not addrs:
            return False
        msg["Bcc"] = ", ".join(sorted(addrs))
        return True
    target = {a.lower() for _, a in getaddresses([bcc]) if a}
    existing = {a.lower() for _, a in getaddresses([
        value for name in ("To", "Cc", "Bcc") for value in msg.get_all(name, [])
    ]) if a}
    if target <= existing:
        return False
    values = msg.get_all("Bcc", [])
    if values:
        del msg["Bcc"]
    msg["Bcc"] = ", ".join([*values, bcc])
    return True


def assert_archive_bcc(msg, sender_email: str | None) -> None:
    """承認済み下書きは書き換えず、不足時に再作成・再確認へ戻す。"""
    from copy import deepcopy
    if apply_archive_bcc(deepcopy(msg), sender_email):
        raise ValueError("archive_bcc_missing: 控え先を含む下書きを作り直し、送信前に再確認してください。")
