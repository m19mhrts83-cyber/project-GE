"""メール原文の完全性。要約による代用は禁止（ネットワークなし）。"""
from __future__ import annotations

import re

# 秘密の値だけを置換し、ラベル・期限・前後の文は保存する。
SECRET_LABEL_PATTERN = r"認証コード|確認コード|ワンタイム(?:パスワード|コード)?|パスワード|password\b|passcode\b|\bOTP\b|verification[ -]?code|security[ -]?code|(?:access[ _-]?)?token\b|api[ _-]?key\b|トークン|API[ 　]?キー|one[ -]?time[ -]?(?:code|password)"
SECRET_LINE_RE = re.compile(SECRET_LABEL_PATTERN, re.I)
REDACTED = "【伏せ：認証コード】"
SLACK_MAX_BODY_PARTS = 7
_TOKEN = r"[A-Za-z0-9０-９_][A-Za-z0-9０-９_.~+/=@!#$%^&*?\-]*"
_VALUE = r"(?:[0-9０-９]+(?:[ \t　]+[0-9０-９]+)+(?![A-Za-z0-9０-９_.~+/=@!#$%^&*?\-])|" + _TOKEN + r")"
_PREFIX = r"[ \t　]*[】\]）)]?[ \t　]*(?:[（(][^）)\r\n]{0,24}[）)][ \t　]*)?(?:(?:は|is\b)[ \t　]*)?[:：=]?[ \t　]*"
_INLINE_VALUE = re.compile(_PREFIX + r"[\"'「『]?(?P<value>" + _VALUE + r")", re.I)
_NEXT_VALUE = re.compile(r"[ \t]*[\"'「『]?(?P<value>" + _VALUE + r")[\"'」』]?[ \t]*")
_INTRO = re.compile(_PREFIX + r"(?:(?:以下|下記|次).{0,24}|(?:as follows|below))?[。.:： \t]*", re.I)
_REVERSE_VALUE = re.compile(r"(?<![A-Za-z0-9０-９/.\-])(?P<value>[0-9０-９]+(?:[ \t　]+[0-9０-９]+)*)[ \t　]*(?:が|は)[ \t　]*$")
_DATE = re.compile(r"[0-9０-９]{1,4}[/.-][0-9０-９]{1,2}(?:[/.-][0-9０-９]{1,4})?\.?$")
_NUMBER_UNIT = re.compile(r"^[ \t　]*[月年日時分秒件円桁]")
_PROSE = {"is", "are", "will", "be", "sent", "send", "separately", "provided", "available", "the", "as", "follows", "below", "please"}


def _secret_kind(label: str) -> str:
    if re.search(r"token|key|トークン|キー", label, re.I):
        return "トークン"
    if re.search(r"パスワード|password", label, re.I) and not re.search(r"ワンタイム|one[ -]?time", label, re.I):
        return "パスワード"
    return "認証コード"


def redact_credentials(text: str) -> str:
    parts = re.split(r"(\r\n|\r|\n)", text)
    pending = None
    for index in range(0, len(parts), 2):
        line = parts[index]
        protected = [(m.start(), m.end()) for m in re.finditer(r"【伏せ：[^】]*】", line)]
        labels = [m for m in SECRET_LINE_RE.finditer(line)
                  if not any(a <= m.start() < b for a, b in protected)]
        replacements = []
        if pending and line.strip():
            value = _NEXT_VALUE.fullmatch(line)
            if value and not _DATE.fullmatch(value.group("value")):
                end = value.end("value") - int(value.group("value").endswith("."))
                parts[index] = line[:value.start("value")] + f"【伏せ：{pending}】" + line[end:]
                pending = None
                continue
            pending = None
        for number, label in enumerate(labels):
            if any(start <= label.start() < end for start, end, _ in replacements):
                continue
            tail = line[label.end():]
            kind = _secret_kind(label.group())
            value = _INLINE_VALUE.match(tail)
            pending = None
            before = _REVERSE_VALUE.search(line[:label.start()])
            if before and re.match(r"^(?:です|になります|として使|としてご利用)", tail) and not any(a < before.end("value") and before.start("value") < b for a, b, _ in replacements):
                replacements.append((before.start("value"), before.end("value"), kind))
            if value and not _DATE.fullmatch(value.group("value")) and not (re.fullmatch(r"[0-9０-９ \t　]+", value.group("value")) and _NUMBER_UNIT.match(tail[value.end("value"):])) and (value.group("value").lower().rstrip(".") not in _PROSE or re.search(r"[:：=\"'「『]", tail[:value.start("value")])):
                value_end = value.end("value") - int(value.group("value").endswith("."))
                replacements.append((label.end() + value.start("value"), label.end() + value_end, kind))
            elif _INTRO.fullmatch(tail):
                pending = kind
        for start, end, kind in sorted(set(replacements), reverse=True):
            line = line[:start] + f"【伏せ：{kind}】" + line[end:]
        parts[index] = line
    return "".join(parts)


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
