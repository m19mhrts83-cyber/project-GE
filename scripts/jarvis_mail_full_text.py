"""メール原文の完全性。要約による代用は禁止（ネットワークなし）。"""
from __future__ import annotations

import re

# 秘密のラベル行と、次行に分かれた値も伏せる。記録の原文自体は変更しない。
SECRET_LINE_RE = re.compile(r"認証コード|確認コード|ワンタイム|パスワード|password|passcode|\bOTP\b|verification[ -]?code|security[ -]?code|access[ _-]?token|api[ _-]?key|トークン|API[ 　]?キー|one[ -]?time[ -]?(?:code|password)", re.I)
REDACTED = "【伏せ：認証コード】"
SLACK_MAX_BODY_PARTS = 7


def redact_credentials(text: str) -> str:
    lines = text.splitlines(keepends=True)
    hide_next = False
    for i, line in enumerate(lines):
        content = line.rstrip("\r\n")
        if SECRET_LINE_RE.search(content) or (hide_next and content.strip()):
            # ラベルだけの行の次に短い値が置かれる形式にも対応。
            hide_next = bool(SECRET_LINE_RE.search(content) and (re.search(r"[：:]\s*$", content) or not SECRET_LINE_RE.sub("", content).strip()))
            lines[i] = REDACTED + line[len(content):]
        elif content.strip():
            hide_next = False
    return "".join(lines)


def is_inquiry_reminder(row: dict) -> bool:
    pl = row.get("payload") or {}
    return isinstance(pl.get("inquiry_reminder"), dict)



def original_body_confirmed(row: dict) -> bool:
    body = str(row.get("original_body") or "")
    pl = row.get("payload") if isinstance(row.get("payload"), dict) else row
    if not body.strip() or pl.get("original_body_truncated") or pl.get("original_body_complete") is False:
        return False
    expected = pl.get("original_body_length")
    if expected is not None and expected != len(body):
        return False
    # 旧抽出で切れた物には誤った complete=True もある。上流修正版の印が必要。
    return not (len(body) in (3500, 8000) and (pl.get("original_body_version") != 2 or pl.get("original_body_complete") is not True))


def body_metadata(body: str, *, truncated: bool = False) -> dict:
    return {"original_body_version": 2, "original_body_complete": bool(body.strip()) and not truncated,
            "original_body_length": len(body), "original_body_truncated": truncated}


def plain_section(text: str) -> dict:
    return {"type": "section", "text": {"type": "plain_text", "text": redact_credentials(text), "emoji": False}}


def body_sections(body: str) -> list[dict]:
    # 空行・引用・署名もそのまま。Slack の section 上限より小さく分ける。
    safe = redact_credentials(body)
    return [plain_section(safe[i:i + 2800]) for i in range(0, len(safe), 2800)]


def redact_slack_payload(value):
    """Block Kitのtextだけを伏せる。操作ID・URLや保存原文には触れない。"""
    if isinstance(value, list):
        return [redact_slack_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_credentials(item) if key == "text" and isinstance(item, str)
                else redact_slack_payload(item) for key, item in value.items()}
    return value


def original_ready_for_slack(row: dict) -> bool:
    return original_body_confirmed(row) and len(body_sections(str(row.get("original_body") or ""))) <= SLACK_MAX_BODY_PARTS
