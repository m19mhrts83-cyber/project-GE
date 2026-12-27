"""承認リンク（/api/g/…）の署名の鍵を窓口ごとに分ける（Python 側）。

apps/jarvis-dashboard/lib/actionKeys.ts と同じ規則にすること。

- 署名は窓口ごとの鍵（ACTION_KEY_ENV）で付ける。
- 移行のあいだだけ、窓口の鍵が未設定なら物件ゲートの鍵（PROPERTY_GATE_ACTION_TOKEN）を使う。
  ACTION_KEYS_STRICT=1 で、この予備をやめる。
- 鍵がどれも空なら署名は空文字（URL ボタンを出さない）。
- リンクの期限: s= を `<署名10桁>.<期限 unix 秒>` にし、期限を署名に含める（既定 14 日、ACTION_LINK_TTL_DAYS）。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Mapping

ACTION_KEY_ENV: dict[str, str] = {
    "gate": "PROPERTY_GATE_ACTION_TOKEN",
    "mail": "MAIL_ACTION_TOKEN",
    "vendor": "VENDOR_REPLY_ACTION_TOKEN",
    "t312": "TODOIST_312_ACTION_TOKEN",
    "t313": "TODOIST_313_ACTION_TOKEN",
    "s9": "S9_ACTION_TOKEN",
    "d113": "DEAL_ACTIVE_113_ACTION_TOKEN",
    "relogin": "RELOGIN_ACTION_TOKEN",
    "wa": "WATCH_ASK_ACTION_TOKEN",
    "send": "SEND_APPROVAL_ACTION_TOKEN",
}
LEGACY_SHARED_KEY_ENV = "PROPERTY_GATE_ACTION_TOKEN"
DEFAULT_LINK_TTL_DAYS = 14


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _flag(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def strict_keys(env: Mapping[str, str] | None = None) -> bool:
    return _flag(_env(env).get("ACTION_KEYS_STRICT"))


def signing_key_name(ch: str, env: Mapping[str, str] | None = None) -> str:
    """署名に使う設定名（値は返さない）。無ければ空。"""
    e = _env(env)
    own = ACTION_KEY_ENV[ch]
    if (e.get(own) or "").strip():
        return own
    if not strict_keys(e) and (e.get(LEGACY_SHARED_KEY_ENV) or "").strip():
        return LEGACY_SHARED_KEY_ENV
    return ""


def signing_key(ch: str, env: Mapping[str, str] | None = None) -> str:
    e = _env(env)
    name = signing_key_name(ch, e)
    return (e.get(name) or "").strip() if name else ""


def hmac10(key: str, msg: str) -> str:
    return hmac.new(key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()[:10]


def sign(ch: str, msg: str, env: Mapping[str, str] | None = None) -> str:
    """期限なしの署名（Slack ボタンの value 用など）。鍵が無ければ空。"""
    key = signing_key(ch, env)
    return hmac10(key, msg) if key else ""


def link_ttl_days(env: Mapping[str, str] | None = None) -> float:
    try:
        n = float(str(_env(env).get("ACTION_LINK_TTL_DAYS") or "").strip())
    except ValueError:
        return DEFAULT_LINK_TTL_DAYS
    return n if n > 0 else DEFAULT_LINK_TTL_DAYS


def link_exp(
    now: float | None = None, env: Mapping[str, str] | None = None, ttl_sec: float | None = None
) -> int:
    t = time.time() if now is None else now
    if ttl_sec is not None and ttl_sec > 0:  # 短い期限（再ログインの入力リンクなど）
        return int(t) + round(ttl_sec)
    return int(t) + round(link_ttl_days(env) * 86400)


def sign_link(
    ch: str,
    msg: str,
    now: float | None = None,
    env: Mapping[str, str] | None = None,
    ttl_sec: float | None = None,
) -> str:
    """URL の s= に入れる期限つきの署名 `<署名>.<期限>`。鍵が無ければ空。ttl_sec で期限を短くできる。"""
    key = signing_key(ch, env)
    if not key:
        return ""
    e = link_exp(now, env, ttl_sec)
    return f"{hmac10(key, f'{msg}:e{e}')}.{e}"
