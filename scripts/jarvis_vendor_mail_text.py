#!/usr/bin/env python3
"""業者からのメール本文を「読む用」に整える（純粋関数・ネットワークなし）。

- 過去メールの引用（`>` 行・「-----Original Message-----」以降・「On … wrote:」以降など）を外す
- 末尾の署名（区切り線のあとに TEL／〒／URL などが並ぶ数行）を外す
- HTML だけのメールはタグを外して文字にする
- Slack の section（上限 3000 字）に入る長さで分ける

使う所:
  scripts/jarvis_vendor_reply_slack_post.py … #consult の業者返信カードに全文を出す
  scripts/jarvis_vendor_thread_folder.py    … OneDrive の 5.やり取り.md にスレッドで残す
同じ規則の TypeScript 版: apps/jarvis-dashboard/lib/vendorMailText.ts（ダッシュボードのスレッド表示）

正本: docs/KURASHIFT_業者返信_Slack操作_20261019.md「全文表示とスレッド（2026-12-04）」
"""
from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass

# 引用の始まり（この行から下は過去メールの引用として畳む）
_QUOTE_HEADER_RES = [
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*(元のメッセージ|転送されたメッセージ|Forwarded message)\s*-{2,}\s*$", re.I),
    re.compile(r"^\s*On .{4,200}wrote:\s*$", re.I),
    # Gmail 日本語: 「2026年12月3日(水) 10:00 松野真治 <a@b>:」（折り返しで「:」が次行のこともある）
    re.compile(r"^\s*\d{4}年\d{1,2}月\d{1,2}日.{0,40}\d{1,2}:\d{2}.{0,120}(<[^>]+@[^>]+>|@).{0,10}[:：]?\s*$"),
    re.compile(r"^\s*\d{4}[/-]\d{1,2}[/-]\d{1,2}.{0,40}\d{1,2}:\d{2}.{0,120}<[^>]+@[^>]+>.{0,20}[:：]\s*$"),
]
# 「From: / 差出人:」は、直後に送信日時・件名などが続く時だけ引用の始まりとみなす
_FROM_LINE_RE = re.compile(r"^\s*(From|差出人|送信者)\s*[:：]", re.I)
_FROM_FOLLOW_RE = re.compile(r"^\s*(Sent|Date|To|Subject|送信日時|日時|宛先|件名)\s*[:：]", re.I)

# 区切り線だけの行（━━━ / ---- / ＝＝＝ など 8 文字以上）
_SEPARATOR_RE = re.compile(r"^\s*[━─—－\-=＝_＿*＊~〜・･]{8,}\s*$")
# 署名らしさ（区切り線より下にこれがあれば署名として畳む）
_SIG_MARK_RE = re.compile(r"(TEL|ＴＥＬ|電話|〒|FAX|ＦＡＸ|URL|http|MAIL|E-mail|株式会社|有限会社|\(株\)|（株）)", re.I)
_SIG_MAX_LINES = 15

SLACK_SECTION_LIMIT = 2800  # Slack section.text の上限 3000 字より少し小さく
SLACK_MAX_SECTIONS = 12


@dataclass
class CleanedMail:
    text: str
    quoted_lines: int = 0
    signature_lines: int = 0

    def folded_note(self) -> str:
        parts = []
        if self.quoted_lines:
            parts.append(f"過去メールの引用 {self.quoted_lines} 行")
        if self.signature_lines:
            parts.append(f"署名 {self.signature_lines} 行")
        return "・".join(parts) + "を省略" if parts else ""


def html_to_text(body: str) -> str:
    """HTML だけのメールを読める文字にする（完全でなくてよい）。"""
    s = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", "", body)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|tr|li|h\d)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    return re.sub(r"\n{3,}", "\n\n", s)


def _looks_html(body: str) -> bool:
    head = body[:2000].lower()
    return "<html" in head or "<body" in head or len(re.findall(r"</?(div|p|br|table|td|span)\b", head)) >= 5


def _is_quote_header(lines: list[str], i: int) -> bool:
    ln = lines[i]
    if any(r.match(ln) for r in _QUOTE_HEADER_RES):
        return True
    if _FROM_LINE_RE.match(ln):
        for nxt in lines[i + 1 : i + 5]:
            if _FROM_FOLLOW_RE.match(nxt):
                return True
    return False


def clean_mail_body(body: str | None) -> CleanedMail:
    """引用と署名を外した本文。外した行数も返す（Slack・md に「省略」と書くため）。"""
    raw = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    if _looks_html(raw):
        raw = html_to_text(raw)
    lines = raw.split("\n")

    # 1) 引用ヘッダから下を落とす
    cut = len(lines)
    for i in range(len(lines)):
        if _is_quote_header(lines, i):
            cut = i
            break
    quoted = sum(1 for ln in lines[cut:] if ln.strip())
    lines = lines[:cut]

    # 2) `>` で始まる行を落とす
    kept: list[str] = []
    for ln in lines:
        if ln.lstrip().startswith((">", "＞")):
            quoted += 1
            continue
        kept.append(ln)
    lines = kept

    # 3) 署名: 「-- 」行、または区切り線のうち下に署名らしい短い塊があるもの（下から探す）
    sig_cut = None
    for i, ln in enumerate(lines):
        if ln.rstrip() in ("--", "-- "):
            sig_cut = i
            break
    if sig_cut is None:
        for i in range(len(lines) - 1, -1, -1):
            if not _SEPARATOR_RE.match(lines[i]):
                continue
            rest = [x for x in lines[i + 1 :] if x.strip() and not _SEPARATOR_RE.match(x)]
            if rest and len(rest) <= _SIG_MAX_LINES and any(_SIG_MARK_RE.search(x) for x in rest):
                sig_cut = i
                break
    signature = 0
    if sig_cut is not None:
        signature = sum(1 for ln in lines[sig_cut:] if ln.strip() and not _SEPARATOR_RE.match(ln))
        lines = lines[:sig_cut]

    text = "\n".join(lines)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        # 全部落ちたら元の本文を返す（引用だけのメールで何も見えないのを避ける）
        return CleanedMail(text=(body or "").strip(), quoted_lines=0, signature_lines=0)
    return CleanedMail(text=text, quoted_lines=quoted, signature_lines=signature)


def slack_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def split_for_slack(text: str, limit: int = SLACK_SECTION_LIMIT, max_parts: int = SLACK_MAX_SECTIONS) -> tuple[list[str], bool]:
    """行の切れ目で limit 字以内に分ける。戻り値は（分けた文字列, 打ち切ったか）。"""
    parts: list[str] = []
    cur = ""
    for ln in (text or "").split("\n"):
        while len(ln) > limit:  # 1 行が長すぎる時は字数で切る
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(ln[:limit])
            ln = ln[limit:]
        cand = f"{cur}\n{ln}" if cur else ln
        if len(cand) > limit:
            parts.append(cur)
            cur = ln
        else:
            cur = cand
    if cur.strip():
        parts.append(cur)
    truncated = len(parts) > max_parts
    return parts[:max_parts], truncated
