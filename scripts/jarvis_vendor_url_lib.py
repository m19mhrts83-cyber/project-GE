#!/usr/bin/env python3
"""業者台帳（S2／S4／S9）の URL 正規化とドメイン重複の判定。台帳は書き換えない。"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

_GOOGLE_REDIRECT_HOSTS = frozenset(
    {"google.com", "www.google.com", "google.co.jp", "www.google.co.jp"}
)

# 文中の包み URL（notes など）。ASCII の URL 文字が続くところまで
_EMBEDDED_REDIRECT_RE = re.compile(
    r"https?://(?:www\.)?google\.(?:com|co\.jp)/url\?[A-Za-z0-9\-._~:/?#@!$&*+,;=%]+"
)

# 別の会社どうしが同じホストを使うサービス（フォーム作成・SNS・ポータル）。ホスト一致を重複とみなさない
SHARED_CONTACT_HOSTS = frozenset(
    {
        "google.com",
        "docs.google.com",
        "sites.google.com",
        "forms.gle",
        "form.run",
        "form-mailer.jp",
        "ssl.form-mailer.jp",
        "ws.formzu.net",
        "form.jotform.com",
        "tayori.com",
        "facebook.com",
        "instagram.com",
        "line.me",
        "lin.ee",
        "suumo.jp",
        "athome.co.jp",
        "homes.co.jp",
    }
)


def unwrap_redirect_url(url: str) -> str:
    """Gmail からコピーした `google.com/url?q=…&source=gmail` を本来の URL に戻す。

    包みでなければそのまま返す。
    """
    s = str(url or "").strip()
    for _ in range(3):  # 二重包みまで
        try:
            p = urlparse(s)
            if p.netloc.lower() not in _GOOGLE_REDIRECT_HOSTS or p.path != "/url":
                break
            qs = parse_qs(p.query)
        except ValueError:
            break
        target = (qs.get("q") or qs.get("url") or [""])[0].strip()
        if not target.lower().startswith(("http://", "https://")):
            break
        s = target
    return s


def normalize_vendor_urls(v: dict[str, Any]) -> dict[str, Any]:
    """出力用の写し。url／contact_url と文中（notes など）の包みを外す（元の dict は変えない）。"""
    out = dict(v)
    for k, val in out.items():
        if not isinstance(val, str) or "/url?" not in val:
            continue
        if k in ("url", "contact_url"):
            out[k] = unwrap_redirect_url(val)
        else:
            out[k] = _EMBEDDED_REDIRECT_RE.sub(
                lambda m: unwrap_redirect_url(m.group(0)), val
            )
    return out


def domain_key(url: str) -> str:
    """URL のホスト（小文字・www. なし）。読めなければ空。"""
    s = unwrap_redirect_url(url)
    if not s:
        return ""
    try:
        host = urlparse(s).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def contact_host(v: dict[str, Any]) -> str:
    """重複判定用の問合せ先ホスト（contact_url、無ければ url）。共用サービスは空。"""
    host = domain_key(str(v.get("contact_url") or v.get("url") or ""))
    return "" if host in SHARED_CONTACT_HOSTS else host


# 誰でも使えるメールのドメイン（同じでも同じ会社とは限らない）
SHARED_EMAIL_HOSTS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.co.jp",
        "ymail.ne.jp",
        "icloud.com",
        "me.com",
        "outlook.com",
        "outlook.jp",
        "hotmail.com",
        "hotmail.co.jp",
        "live.jp",
        "msn.com",
        "docomo.ne.jp",
        "ezweb.ne.jp",
        "au.com",
        "softbank.ne.jp",
        "i.softbank.jp",
        "nifty.com",
        "biglobe.ne.jp",
        "ocn.ne.jp",
        "so-net.ne.jp",
        "plala.or.jp",
        "aol.com",
        # 中部の ISP・ケーブル（2026-12-23 点検で追加）
        "commufa.jp",
        "ccnet.ne.jp",
        "starcat.ne.jp",
        "katch.ne.jp",
        "tees.ne.jp",
        "ctk.ne.jp",
        "gctv.ne.jp",
        "dreams.ne.jp",
        "asahi-net.or.jp",
        "dion.ne.jp",
        "zaq.ne.jp",
        "jcom.home.ne.jp",
        "jcom.zaq.ne.jp",
    }
)


def _under(host: str, bases: frozenset[str]) -> bool:
    """host が bases のどれかと同じか、そのサブドメインか（例: xx.commufa.jp）。"""
    return any(host == b or host.endswith("." + b) for b in bases)


def email_host(v: dict[str, Any]) -> str:
    """重複判定用のメール宛先のドメイン（小文字・www. なし）。フリーメール等は空。"""
    addr = str(v.get("contact_email") or v.get("email") or "").strip().lower()
    if "@" not in addr:
        return ""
    host = addr.rsplit("@", 1)[1].strip().strip(">").strip()
    host = host[4:] if host.startswith("www.") else host
    if not host or "." not in host or _under(host, SHARED_EMAIL_HOSTS) or _under(host, SHARED_CONTACT_HOSTS):
        return ""
    return host


def _hosts(v: dict[str, Any]) -> set[str]:
    return {h for h in (contact_host(v), email_host(v)) if h}


def _is_contacted(v: dict[str, Any]) -> bool:
    return str(v.get("status") or "") in ("contacted", "replied") or bool(
        str(v.get("contacted_at") or "").strip()
        or str(v.get("precheck_sent_at") or "").strip()
    )


def domain_duplicate_ids(vendors: list[Any]) -> set[str]:
    """接触済みの社と同じホストの discovered 社の id（ID 違いの重複の疑い）。

    ホストは問合せ URL と、メール宛先のドメイン（フリーメール等は除く・2026-12-23）。
    """
    rows = [v for v in vendors if isinstance(v, dict)]
    contacted: set[str] = set()
    for v in rows:
        if _is_contacted(v):
            contacted |= _hosts(v)
    return {
        str(v["id"])
        for v in rows
        if v.get("id")
        and str(v.get("status") or "") == "discovered"
        and not _is_contacted(v)
        and _hosts(v) & contacted
    }
