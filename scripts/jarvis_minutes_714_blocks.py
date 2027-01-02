#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""714 議事録整理係 — 52_ の型の Markdown を Notion のブロックにする（通信なし）。

見出し・箇条書き・番号つき・表・区切り線・太字を Notion の形にする。「## 参考…」の節はトグルに畳む。
入れ子は Notion が1回で受け付ける2段まで（トグル→表→行、トグル→箇条→子の箇条）。
"""
from __future__ import annotations

import re
from typing import Any

TEXT_MAX = 1900   # Notion の1つの文字の上限（2000）より少し小さく
ARRAY_MAX = 100   # 子ブロック・rich_text の1回ぶんの上限
TOTAL_MAX = 1000  # 子も含めた1回の書き込みのブロック数の上限

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^(\s*)(?:[-*+]\s+|・\s*)(.+)$")
NUMBER_RE = re.compile(r"^(\s*)\d{1,3}[.)]\s+(.+)$")
SEPARATOR_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$")


def split_title(body: str) -> tuple[str, str]:
    """本文の最初の「# 見出し」をページの題にし、本文からはその行を抜く。無ければ題は空。"""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if m and len(m[1]) == 1:
            return m[2].replace("**", ""), "\n".join(lines[:i] + lines[i + 1:])
    return "", body


def _rich(text: str) -> list[dict[str, Any]]:
    parts = re.split(r"\*\*(.+?)\*\*", text)
    out: list[dict[str, Any]] = []
    for i, part in enumerate(parts):
        for off in range(0, len(part), TEXT_MAX):
            item: dict[str, Any] = {"type": "text", "text": {"content": part[off:off + TEXT_MAX]}}
            if i % 2:
                item["annotations"] = {"bold": True}
            out.append(item)
    return out


def _block(kind: str, **data: Any) -> dict[str, Any]:
    return {"object": "block", "type": kind, kind: data}


def _text_blocks(kind: str, text: str) -> list[dict[str, Any]]:
    """長い文は同じ種類のブロックに分ける（切り捨てない）。"""
    if len(text) <= TEXT_MAX:
        rich = _rich(text)  # 太字が多くて 100 を超える時は、切らずにブロックを分ける
        return [_block(kind, rich_text=rich[o:o + ARRAY_MAX]) for o in range(0, len(rich), ARRAY_MAX)]
    return [_block(kind, rich_text=[{"type": "text", "text": {"content": text[o:o + TEXT_MAX]}}])
            for o in range(0, len(text), TEXT_MAX)]


def _cells(line: str) -> list[str]:
    inner = line.strip()[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", inner)]


def _cell(text: str) -> list[dict[str, Any]]:
    rich = _rich(text)
    if len(rich) > ARRAY_MAX:  # 表の升は分けられない
        raise ValueError("a table cell has too many text runs (over 100); reduce bold before saving")
    return rich


def _tables(lines: list[str]) -> list[dict[str, Any]]:
    has_header = len(lines) > 1 and bool(SEPARATOR_RE.match(lines[1].strip()))
    rows = [_cells(x) for i, x in enumerate(lines) if not (has_header and i == 1)]
    width = max(len(r) for r in rows)
    built = [_block("table_row", cells=[_cell(c) for c in r + [""] * (width - len(r))]) for r in rows]
    head, rest = (built[:1], built[1:]) if has_header else ([], built)
    size = ARRAY_MAX - len(head)
    chunks = [rest[i:i + size] for i in range(0, len(rest), size)] or [[]]
    return [_block("table", table_width=width, has_column_header=has_header, has_row_header=False,
                   children=head + chunk) for chunk in chunks]


def _convert(lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    parent: dict[str, Any] | None = None  # 直前の一番上の箇条（字下げした箇条の親）
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        if s.startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            out += _tables(lines[i:j])
            parent, i = None, j
            continue
        i += 1
        item = BULLET_RE.match(line) or NUMBER_RE.match(line)
        if item and not re.fullmatch(r"[-*_ ]{3,}", s):
            kind = "bulleted_list_item" if BULLET_RE.match(line) else "numbered_list_item"
            blocks = _text_blocks(kind, item[2])
            if item[1] and parent is not None:
                kids = parent[parent["type"]].setdefault("children", [])
                if len(kids) + len(blocks) <= ARRAY_MAX:
                    kids += blocks
                    continue
            out += blocks
            parent = blocks[-1]
            continue
        parent = None
        heading = HEADING_RE.match(s)
        if heading:
            out += _text_blocks(f"heading_{min(len(heading[1]), 3)}", heading[2])
        elif re.fullmatch(r"-{3,}|\*{3,}|_{3,}", s):
            out.append(_block("divider"))
        else:
            out += _text_blocks("paragraph", line)
    return out


def to_blocks(body: str) -> list[dict[str, Any]]:
    """本文をブロックにする。「## 参考…」から次の同じ高さの見出しまではトグルの中へ。"""
    lines = body.splitlines()
    out: list[dict[str, Any]] = []
    start = i = 0
    while i < len(lines):
        m = HEADING_RE.match(lines[i].strip())
        if not (m and len(m[1]) == 2 and m[2].startswith("参考")):
            i += 1
            continue
        out += _convert(lines[start:i])
        j = i + 1
        while j < len(lines):
            n = HEADING_RE.match(lines[j].strip())
            if n and len(n[1]) <= 2:
                break
            j += 1
        inner = _convert(lines[i + 1:j])
        if not inner:
            out.append(_block("toggle", rich_text=_rich(m[2])))
        for off in range(0, len(inner), ARRAY_MAX):
            out.append(_block("toggle", rich_text=_rich(m[2]), children=inner[off:off + ARRAY_MAX]))
        start = i = j
    return out + _convert(lines[start:])


def count(blocks: list[dict[str, Any]]) -> int:
    """子も含めたブロックの数。"""
    return sum(1 + count(b[b["type"]].get("children") or []) for b in blocks)


def shape(blocks: list[dict[str, Any]]) -> str:
    """書く予定の形を1行ずつ（中身の文字は出さない）。"""
    lines: list[str] = []

    def walk(items: list[dict[str, Any]], depth: int) -> None:
        run: list[tuple[str, int]] = []

        def flush() -> None:
            for kind, n in run:
                lines.append("  " * depth + f"- {kind} × {n}")
            run.clear()

        for b in items:
            kind = b["type"]
            data = b[kind]
            if data.get("children"):
                flush()
                if kind == "table":
                    lines.append("  " * depth + f"- table（{data['table_width']} 列 × {len(data['children'])} 行）")
                else:
                    lines.append("  " * depth + f"- {kind}（子あり）")
                    walk(data["children"], depth + 1)
            elif run and run[-1][0] == kind:
                run[-1] = (kind, run[-1][1] + 1)
            else:
                run.append((kind, 1))
        flush()

    walk(blocks, 0)
    return "\n".join(lines)
