#!/usr/bin/env python3
"""財務連携の再ログイン 監査ログ（アイテム321 P0）。

「どの項目を・いつ・どの保存先で・どの run が変えたか」だけを 1 行 1 件で残す。
値（パスワード・コード・画像文字の答え・口座番号・残高）は一切書かない。

守り（二重）:
  1. 書いてよいキーを固定（ALLOWED_FIELDS）。それ以外のキーは捨てる。
  2. メモリ上の秘密値を register_secret() で登録しておくと、どのフィールドにその文字列が
     含まれていても「***」に置き換える（コード・パスワードがうっかり混ざる事故の最後の砦）。
     加えて、数字 4〜8 桁だけの文字列（コードに見える）と、長い自由文は書かない。

置き場: <state>/relogin_audit.jsonl（.jarvis_state は非公開・gitignore）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
JST = ZoneInfo("Asia/Tokyo")

# 書いてよい項目（値の入る余地がない名前だけ）
ALLOWED_FIELDS = frozenset(
    {
        "site",  # サイトの id（設定の id。口座番号ではない）
        "layer",  # L1〜L4
        "step",  # 工程（N03 など）
        "actor",  # human / ai / program
        "result",  # ok / partial / failed / skipped / stopped ほか
        "reason",  # 理由の種類（短い語）
        "attempt_no",  # その日の試行回数
        "otp_obtained",  # コードを取れたか（bool）
        "otp_channel",  # 届き方（sms_messages / gmail_api）
        "captcha_reader",  # 画像文字を読んだ者（ai / human / none）
        "changed_field",  # 変えた項目の名前（password 等）
        "store",  # 保存先の名前（keychain 等）
        "slot",  # current / next / previous
        "criteria_id",  # 適用した基準の id
        "launchd",  # launchd 起動か（bool）
        "check",  # 事前点検の項目名
        # 確認コードの「見るだけ」の真偽（zaim_question_observe。値は入らない・bool だけ）
        "heading_match", "question_match", "one_field", "one_submit", "code_arrived", "body_match",
        # 送り主を覚える観察の回: 窓の中の確認コードSMSの通数（数だけ）と、置いたか／置かない理由の短い語（値は入らない）
        "sms_count", "sender_learn", "sender_saved",
        # 同意の更新（consent_renew・アイテム822 段6a）: 動かし方の語・権限の項目の数・権限が読み取りだけか・規約の文の指紋が一致したか
        # （数と真偽だけ。権限の文・規約の文・番号は入らない）
        "mode", "scope_items", "scope_ok", "terms_match",
    }
)

# bool 以外は受けない項目（真偽に見せかけた値を書かせない）
BOOL_FIELDS = frozenset(
    {"heading_match", "question_match", "one_field", "one_submit", "code_arrived", "body_match", "sender_saved",
     "scope_ok", "terms_match"}
)
# 小さな数だけを受ける項目（数に見せかけた番号を書かせない）
COUNT_FIELDS = frozenset({"scope_items"})
_COUNT_MAX = 999
_MAX_STR = 80
_CODE_LIKE = re.compile(r"^\d{4,8}$")
_secrets_lock = threading.Lock()
_secrets: list[str] = []


def register_secret(value: str | None) -> None:
    """メモリ上の秘密値を登録。以後、ログに出ようとしたら伏せる（値自体は保存しない）。"""
    if not value or len(value) < 4:
        return
    with _secrets_lock:
        if value not in _secrets:
            _secrets.append(value)


def clear_secrets() -> None:
    with _secrets_lock:
        _secrets.clear()


def new_run_id(prefix: str = "relogin") -> str:
    return f"{prefix}-{datetime.now(JST).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"


def state_dir() -> Path:
    env = os.environ.get("JARVIS_RELOGIN_STATE_DIR", "").strip()
    return Path(env) if env else REPO / ".jarvis_state"


def audit_path() -> Path:
    return state_dir() / "relogin_audit.jsonl"


def _scrub(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    s = str(value)
    with _secrets_lock:
        secrets = list(_secrets)
    for sec in secrets:
        if sec and sec in s:
            s = s.replace(sec, "***")
    if _CODE_LIKE.match(s.strip()):
        return "***"
    if len(s) > _MAX_STR:
        s = s[:_MAX_STR] + "…"
    return s


def sanitize(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if k not in ALLOWED_FIELDS:
            continue
        if k in BOOL_FIELDS:
            out[k] = bool(v)
        elif k in COUNT_FIELDS:
            out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= _COUNT_MAX else None
        else:
            out[k] = _scrub(v)
    return out


def record(event: str, *, run_id: str = "", **fields: Any) -> dict[str, Any]:
    """1 行追記して、書いた内容（値なし）を返す。書けなくても本処理は止めない。"""
    row: dict[str, Any] = {
        "at": datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "run_id": _scrub(run_id),
        "event": _scrub(event),
    }
    row.update(sanitize(fields))
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        row["write_failed"] = True
    return row
