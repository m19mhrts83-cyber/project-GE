"""メール原文の完全性。要約による代用は禁止（ネットワークなし）。"""
from __future__ import annotations


def original_body_confirmed(row: dict) -> bool:
    body = str(row.get("original_body") or "")
    pl = row.get("payload") if isinstance(row.get("payload"), dict) else row
    if not body.strip() or pl.get("original_body_truncated") or pl.get("original_body_complete") is False:
        return False
    expected = pl.get("original_body_length")
    if expected is not None and expected != len(body):
        return False
    # 旧取り込みはちょうど 8000 字で切っていた。再取得まで判断を止める。
    return not (len(body) == 8000 and pl.get("original_body_complete") is not True)


def body_metadata(body: str, *, truncated: bool = False) -> dict:
    return {"original_body_complete": bool(body.strip()) and not truncated,
            "original_body_length": len(body), "original_body_truncated": truncated}


def plain_section(text: str) -> dict:
    return {"type": "section", "text": {"type": "plain_text", "text": text, "emoji": False}}


def body_sections(body: str) -> list[dict]:
    # 空行・引用・署名もそのまま。Slack の section 上限より小さく分ける。
    return [plain_section(body[i:i + 2800]) for i in range(0, len(body), 2800)]
