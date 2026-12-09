#!/usr/bin/env python3
"""ログイン用 OTP 取得（財務連携の再ログイン専用・アイテム321 P0）。

送金・振込のコードを取る入口ではない。送金アシスト（scripts/jarvis_transfer_otp.py の fetch_otp）は
617（Jarvis・Codex）の担当で、こちらから触らない。ここは「ログイン／連携の更新」で出た
コードだけを、次の条件をすべて満たした時だけ返す。

  1. 押した時刻より後に届いた物だけ（since_epoch 必須。押す前の古いコードは拾わない）
  2. 差出人（サイトごとの具体的なヒント）が一致した物だけ。ヒントが無い・「認証」のような
     汎用語だけの時は取らない
  3. 振込・送金・出金などの語を含む物は使わない
  4. 桁数はサイトごとに指定（既定 6 桁ちょうど）。4〜8 桁の何でも拾う動きはしない
  5. 1 通の中にコードらしい数字が複数ある時は取らない（どれか分からない）

値はログ・例外・戻り値の説明に出さない。呼び出し元はメモリ上だけで入力し、
監査には otp_obtained（bool）だけ残す（jarvis_relogin_audit）。
"""
from __future__ import annotations

import base64
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

from jarvis_transfer_otp import NeedsUserOtp, OtpFetchError, _token_path

MESSAGES_DB = Path.home() / "Library/Messages/chat.db"
_APPLE_EPOCH = 978307200  # 2001-01-01 UTC

LOGIN_CHANNELS = frozenset({"gmail_api", "sms_messages", "app_onetime_pw", "passkey_or_bio", "none"})

# 振込・送金系の文面。1 つでも含めば使わない（取りこぼしは人へ回すだけで安全側）
DENY_WORDS = (
    "振込",
    "振り込み",
    "送金",
    "出金",
    "引出",
    "引き出し",
    "資金移動",
    "取引",
    "受取人",
    "宛先",
    "金額",
    "入金先",
    "支払",
)

# 差出人の根拠にならない汎用語（これだけのヒントでは取らない）
GENERIC_HINTS = frozenset(
    {
        "認証",
        "ワンタイム",
        "確認コード",
        "認証コード",
        "コード",
        "パスコード",
        "確認",
        "otp",
        "sms",
        "password",
        "パスワード",
        "ログイン",
        "本人確認",
        "セキュリティコード",
    }
)


def specific_hints(sender_hint: str) -> list[str]:
    """差出人ヒントから汎用語を除いた具体的な語だけを返す。"""
    out: list[str] = []
    for h in re.split(r"[|,]", sender_hint or ""):
        h = h.strip()
        if h and h.lower() not in GENERIC_HINTS:
            out.append(h)
    return out


def has_deny_word(text: str) -> bool:
    return any(w in (text or "") for w in DENY_WORDS)


def extract_code(blob: str, digits: Sequence[int] = (6,)) -> str | None:
    """指定桁数ちょうどの数字を 1 つだけ。複数あれば None（どれか分からない）。"""
    if not blob:
        return None
    found: list[str] = []
    for n in digits:
        for m in re.finditer(rf"(?<!\d)(\d{{{int(n)}}})(?!\d)", blob):
            if m.group(1) not in found:
                found.append(m.group(1))
    return found[0] if len(found) == 1 else None


def _normalize_digits(digits: Iterable[int] | int | None) -> tuple[int, ...]:
    if digits is None:
        return (6,)
    if isinstance(digits, int):
        digits = (digits,)
    out = tuple(int(d) for d in digits if 3 <= int(d) <= 10)
    return out or (6,)


def _decode_attributed_body(blob: bytes | None) -> str:
    """text が NULL のメッセージ（attributedBody）から本文を取り出す（ベストエフォート）。"""
    if not blob:
        return ""
    try:
        idx = blob.find(b"NSString")
        if idx < 0:
            return ""
        rest = blob[idx + len(b"NSString") + 5 :]
        if not rest:
            return ""
        length = rest[0]
        start = 1
        if length == 0x81:
            length = int.from_bytes(rest[1:3], "little")
            start = 3
        return rest[start : start + length].decode("utf-8", "replace")
    except Exception:
        return ""


# ---------------------------------------------------------------- 事前点検

def launched_by_launchd() -> bool:
    if os.environ.get("JARVIS_LAUNCHD", "").strip() == "1":
        return True
    name = os.environ.get("XPC_SERVICE_NAME", "").strip()
    return bool(name) and name != "0" and not name.startswith("application.")


def check_messages_access(db: Path | None = None) -> tuple[bool, str]:
    """chat.db を開けるか（本文は読まない）。

    launchd から動く python は、フルディスクアクセスが付いていないと chat.db を開けない。
    ログインを始める前に確かめ、開けなければ始めない（試行を使わない）。
    戻り: (ok, reason) reason は ok / messages_db_missing / full_disk_access_missing / messages_db_unreadable
    """
    path = db or MESSAGES_DB
    try:
        if not path.exists():
            return False, "messages_db_missing"
    except PermissionError:
        return False, "full_disk_access_missing"
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            con.execute("SELECT ROWID FROM message LIMIT 1").fetchall()
        finally:
            con.close()
    except PermissionError:
        return False, "full_disk_access_missing"
    except sqlite3.OperationalError as e:
        # TCC で拒否されると "unable to open database file" / "authorization denied" になる
        msg = str(e).lower()
        if "unable to open" in msg or "authorization" in msg or "not permitted" in msg:
            return False, "full_disk_access_missing"
        return False, "messages_db_unreadable"
    except Exception:
        return False, "messages_db_unreadable"
    return True, "ok"


def preflight(channel: str, *, db: Path | None = None) -> tuple[bool, str]:
    """チャネルごとの事前点検。sms_messages だけ chat.db を確認する。"""
    if channel == "sms_messages":
        return check_messages_access(db)
    return True, "ok"


# ---------------------------------------------------------------- SMS

def _sms_rows(db: Path, since_epoch: float, limit: int = 60) -> list[tuple[int, str, str]]:
    since_ns = int((float(since_epoch) - _APPLE_EPOCH) * 1_000_000_000)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cur = con.execute(
            """
            SELECT m.ROWID, m.text, m.attributedBody, h.id
            FROM message m LEFT JOIN handle h ON m.handle_id = h.ROWID
            WHERE m.is_from_me = 0 AND m.date > ?
            ORDER BY m.date DESC LIMIT ?
            """,
            (since_ns, limit),
        )
        rows = cur.fetchall()
    finally:
        con.close()
    out: list[tuple[int, str, str]] = []
    for rowid, text, body, handle in rows:
        t = text or _decode_attributed_body(body)
        if t:
            out.append((int(rowid), t, str(handle or "")))
    return out


def pick_sms_code(
    rows: Iterable[tuple[int, str, str]],
    *,
    hints: Sequence[str],
    digits: Sequence[int],
) -> str | None:
    """新しい順の行から、条件を満たす最初の 1 通のコードを返す。"""
    for _rowid, text, handle in rows:
        hay = f"{handle}\n{text}".lower()
        if not any(h.lower() in hay for h in hints):
            continue
        if has_deny_word(text):
            continue
        code = extract_code(text, digits)
        if code:
            return code
    return None


def fetch_login_sms_otp(
    *,
    sender_hint: str,
    since_epoch: float,
    digits: Sequence[int] = (6,),
    timeout_sec: int = 60,
    poll_sec: float = 3.0,
    db: Path | None = None,
) -> str:
    hints = specific_hints(sender_hint)
    if not hints:
        raise OtpFetchError("sender_hint_required")
    if not since_epoch or since_epoch <= 0:
        raise OtpFetchError("since_required")
    path = db or MESSAGES_DB
    ok, why = check_messages_access(path)
    if not ok:
        raise OtpFetchError(why)
    digits = _normalize_digits(digits)
    deadline = time.time() + max(1, timeout_sec)
    while True:
        try:
            rows = _sms_rows(path, since_epoch)
        except Exception as e:
            raise OtpFetchError("messages_db_unreadable") from e
        code = pick_sms_code(rows, hints=hints, digits=digits)
        if code:
            return code
        if time.time() >= deadline:
            break
        time.sleep(poll_sec)
    raise OtpFetchError("sms_otp_timeout")


# ---------------------------------------------------------------- Gmail

def _walk_payload(part: dict[str, Any]) -> str:
    out = ""
    body = part.get("body") or {}
    data = body.get("data")
    if part.get("mimeType") == "text/plain" and data:
        out += base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
    for sp in part.get("parts") or []:
        out += _walk_payload(sp)
    return out


def pick_gmail_code(
    messages: Iterable[dict[str, Any]],
    *,
    hints: Sequence[str],
    digits: Sequence[int],
    after_ms: int,
) -> str | None:
    """Gmail API の full 形式メッセージ群から条件を満たす 1 通のコードを返す。"""
    for full in messages:
        internal = int(full.get("internalDate") or 0)
        if not internal or internal <= after_ms:
            continue  # 日時が無い・押す前の物は使わない
        payload = full.get("payload") or {}
        from_h = ""
        subject = ""
        for h in payload.get("headers") or []:
            name = (h.get("name") or "").lower()
            if name == "from":
                from_h = h.get("value") or ""
            elif name == "subject":
                subject = h.get("value") or ""
        if not any(h.lower() in from_h.lower() for h in hints):
            continue  # 差出人（From）の一致が必須
        text = f"{subject}\n{full.get('snippet') or ''}\n{_walk_payload(payload)}"
        if has_deny_word(text):
            continue
        code = extract_code(text, digits)
        if code:
            return code
    return None


def fetch_login_gmail_otp(
    *,
    sender_hint: str,
    since_epoch: float,
    digits: Sequence[int] = (6,),
    gmail_account: str = "m19m",
    timeout_sec: int = 60,
    poll_sec: float = 3.0,
) -> str:
    hints = specific_hints(sender_hint)
    if not hints:
        raise OtpFetchError("sender_hint_required")
    if not since_epoch or since_epoch <= 0:
        raise OtpFetchError("since_required")
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as e:
        raise OtpFetchError("gmail_deps_missing") from e

    creds = Credentials.from_authorized_user_file(
        str(_token_path(gmail_account)),
        ["https://www.googleapis.com/auth/gmail.readonly"],
    )
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)

    from_q = " OR ".join(f'from:"{h}"' for h in hints)
    # Gmail の after: は秒単位。取りこぼしを避けて 1 秒広げ、厳密な絞り込みは internalDate で行う
    q = f"({from_q}) after:{int(since_epoch) - 1}"
    after_ms = int(float(since_epoch) * 1000)
    digits = _normalize_digits(digits)
    deadline = time.time() + max(1, timeout_sec)
    while True:
        res = svc.users().messages().list(userId="me", q=q, maxResults=10).execute()
        fulls = [
            svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
            for m in (res.get("messages") or [])
        ]
        fulls.sort(key=lambda f: int(f.get("internalDate") or 0), reverse=True)
        code = pick_gmail_code(fulls, hints=hints, digits=digits, after_ms=after_ms)
        if code:
            return code
        if time.time() >= deadline:
            break
        time.sleep(poll_sec)
    raise OtpFetchError("gmail_otp_timeout")


# ---------------------------------------------------------------- 入口

def fetch_login_otp(
    *,
    otp_channel: str,
    sender_hint: str,
    since_epoch: float,
    digits: Sequence[int] | int | None = (6,),
    gmail_account: str = "m19m",
    timeout_sec: int = 60,
) -> str | None:
    """ログイン用コードを返す。app/passkey は NeedsUserOtp、none は None。"""
    ch = (otp_channel or "").strip().lower()
    if ch not in LOGIN_CHANNELS:
        raise OtpFetchError(f"unknown_channel:{ch}")
    if ch == "none":
        return None
    if ch in ("app_onetime_pw", "passkey_or_bio"):
        raise NeedsUserOtp(ch, ch)
    d = _normalize_digits(digits)
    if ch == "gmail_api":
        return fetch_login_gmail_otp(
            sender_hint=sender_hint,
            since_epoch=since_epoch,
            digits=d,
            gmail_account=gmail_account,
            timeout_sec=timeout_sec,
        )
    return fetch_login_sms_otp(
        sender_hint=sender_hint,
        since_epoch=since_epoch,
        digits=d,
        timeout_sec=timeout_sec,
    )
