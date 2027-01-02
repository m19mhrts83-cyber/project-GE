#!/usr/bin/env python3
"""Grok 定型報告 → Slack（Drive inbox `action: slack_report`）。

都度の相談は Grok チャットのまま。定型（デイリー／夕方／週次／完了サマリ）だけ
`10_inbox_from_grok/` に MD を置くと、Jarvis が `#report` / `#consult` / `#ops` / `#ai-hub` へ投稿する。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_slack_report_apply.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_slack_report_apply.py --apply
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_slack_report_apply.py --apply --archive-done

Inbox 例:

---
action: slack_report
channel: report
source: hawk
bot: ホークアイ（参謀）
title: 週次統括 YYYY-MM-DD
---

Orca 側へ依頼する時（2026-11-27〜）: channel: ai-hub と mention: 大佐（または担当の隊長名）を付ける。
本文先頭に <@ID> のメンションが入る（ID は ORCA_MENTION_IDS。不明な名前は平文で「ID要確認」）。

本文（短く。秘密・トークン禁止）

iPhone 可読（必須・2026-10-19）: 先頭に📌要ボス最大3つ（無ければ「要ボス: なし」）／
1項目は2行以内・入れ子と長い（）は使わない／管理情報は末尾「参考」かスレッド／
変化なしは1行まとめ。正本: docs/AIエージェントチーム/33_Slack日次集約_第1段階_20261017.md「レイアウト」

物件の買い進めの経過（アイテム740）: channel: purchase と deal_id: <案件の id> を付ける。その物件のスレッドに出る。
SLACK_CHANNEL_PURCHASE が空・deal_id が無い・出せない時は #consult に出す。
変数が入っている間は、channel: deal（旧 #deal-active）も purchase と同じに扱う。

channel: consult のとき本文末尾に「次:」が無いと、橋渡し3行を補完する
（正本: docs/AIエージェントチーム/36_Slack_consult手渡し_次の担当_20261018.md）

#report の出し分け（2027-01-02〜・アイテム885）: 松野さんへの通知は「判断・答え・対応」だけ。
channel: report のうち、🔴／🟡・要ボスあり（「要ボス: なし」「要ボス：#consult 参照」以外）・問いの形（？・〜ますか・
でしょうか・どちら・A/B・案1〜案2・選択肢）を含まない定型報告は #report に出さない。
出さなかった物は 90_archive へ移し、実行ログ .jarvis_state/grok_slack_report_quiet_log.jsonl に1行残す。
#consult／#ops／#ai-hub／物件スレッドは今までどおり。戻し: JARVIS_GROK_SLACK_REPORT_QUIET=0（.env.jarvis_private）。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_bucho_bridge_lib import INBOX_STATE_PATH, folder, is_stale_request, list_queue_files  # noqa: E402

QUIET_ENV = "JARVIS_GROK_SLACK_REPORT_QUIET"  # 0 で旧の出し方（#report へ毎回）に戻す
QUIET_LOG_NAME = "grok_slack_report_quiet_log.jsonl"  # INBOX_STATE_PATH と同じ .jarvis_state に置く

REPO = Path(__file__).resolve().parents[1]
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"
ACTION = "slack_report"
BODY_LIMIT = 3500

# Orca 側ボットの Slack ユーザーID（メンション用）。IDは秘密ではない。
# 分からない隊長は入れない（「要確認」）。分かったらここへ足す。
# 決定 2026-11-27: ホーク(Grok)→Orca への依頼は #ai-hub で大佐か担当の隊長をメンション。
ORCA_MENTION_IDS: dict[str, str] = {
    "シャア大佐": "U0CLH5AARJT",
    "大佐": "U0CLH5AARJT",
    "番頭さん": "U0CM0MLFBGT",
}


def build_mention_line(raw: str) -> str:
    """frontmatter `mention: 大佐, ラスカル` → `<@ID> ＠ラスカル`。ID不明は平文（通知されない）。"""
    parts: list[str] = []
    for name in re.split(r"[,、，\s]+", (raw or "").strip()):
        name = name.strip().lstrip("@＠")
        if not name:
            continue
        uid = ORCA_MENTION_IDS.get(name)
        parts.append(f"<@{uid}>" if uid else f"＠{name}（ID要確認）")
    return " ".join(parts)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    raw = text[3:end].strip()
    meta: dict[str, str] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = v.strip().strip("\"'")
    return meta, text[end + 4 :].lstrip("\n")


def first_heading(body: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip()
    return ""


def normalize_channel(raw: str) -> str:
    ch = (raw or "report").strip().lstrip("#").lower()
    if ch in ("ai-hub", "ai_hub"):
        return "hub"
    if ch in ("deal-active", "deal_active"):
        return "deal"
    if ch in ("purchase", "物件購入"):
        return "purchase"
    if ch in ("report", "consult", "ops", "hub", "deal"):
        return ch
    return "report"


_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_SEP_CELL = re.compile(r":?-{2,}:?$")


def _inline_marks(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", r"*\1*", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", s)
    return s


def _is_sep_row(cells: list[str]) -> bool:
    return bool(cells) and all(_SEP_CELL.fullmatch(c or "") for c in cells)


def _render_table(block: list[str]) -> list[str]:
    """Markdown 表（| a | b |）を Slack 向けの箇条へ。iPhone の折返しでも崩れない。"""
    rows: list[list[str]] = []
    has_header = False
    for ln in block:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if _is_sep_row(cells):
            has_header = True
            continue
        rows.append(cells)
    if has_header and rows:
        rows = rows[1:]
    out: list[str] = []
    for cells in rows:
        cells = [_inline_marks(c) for c in cells]
        if len(cells) == 1:
            out.append(f"• {cells[0]}")
        elif len(cells) == 2:
            out.append(f"• {cells[0]}：{cells[1]}")
        else:
            out.append(f"• {cells[0]}：{' ／ '.join(cells[1:])}")
    return out


def _inline(line: str) -> str:
    m = re.match(r"^\s*(#{1,6})\s+(.*)$", line)
    if m:
        return f"*{_inline_marks(m.group(2))}*"
    if re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
        return "———"
    m2 = re.match(r"^(\s*)[-*]\s+(.*)$", line)
    if m2:
        return f"{m2.group(1)}• {_inline_marks(m2.group(2))}"
    return _inline_marks(line)


def markdown_to_slack(text: str) -> str:
    """Markdown を Slack mrkdwn へ（表→箇条、# → 太字、[t](u) → リンク）。"""
    lines = text.splitlines()
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        if _TABLE_ROW.match(lines[i]):
            block: list[str] = []
            while i < n and _TABLE_ROW.match(lines[i]):
                block.append(lines[i])
                i += 1
            out += _render_table(block)
            continue
        out.append(_inline(lines[i]))
        i += 1
    return "\n".join(out)


_CONSULT_NEXT_RE = re.compile(r"(?m)^\s*次\s*[:：]")


def normalize_consult_handoff_spacing(body: str) -> str:
    """次／担当メモ／橋渡しの間に空行を入れる（Slack UI FB 2026-10-22）。"""
    text = (body or "").rstrip()
    # 次 → 担当メモ
    text = re.sub(
        r"(?m)^([ \t]*次\s*[:：][^\n]*)\n+(?=[ \t]*担当メモ\s*[:：])",
        r"\1\n\n",
        text,
    )
    # 担当メモ → 橋渡し
    text = re.sub(
        r"(?m)^([ \t]*担当メモ\s*[:：][^\n]*)\n+(?=[ \t]*橋渡し\s*[:：])",
        r"\1\n\n",
        text,
    )
    return text


def normalize_report_item_spacing(body: str) -> str:
    """箇条書き項目のあいだに空行（天気お知らせ等・Slack UI FB 2026-10-22）。"""
    text = (body or "").rstrip()
    # • / ・ / - で始まる行の直前に空行が無いとき挿入（先頭行は除く）
    text = re.sub(
        r"(?<!\n)\n(?=[ \t]*[•・\-\*][ \t]*\S)",
        "\n\n",
        text,
    )
    # 三重以上の空行は2つに
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


_WEATHER_SEP_RE = re.compile(r"[ \t]*[·･][ \t]*")


def split_weather_item_parts(body: str) -> str:
    """天気の1項目を「 · 」区切りで改行（iPhone で1行が長すぎる FB 2026-10-29）。"""
    out: list[str] = []
    for line in (body or "").splitlines():
        if re.match(r"[ \t]*[•・\-\*][ \t]*\S", line) and _WEATHER_SEP_RE.search(line):
            parts = [p.strip() for p in _WEATHER_SEP_RE.split(line) if p.strip()]
            out.extend(parts)
        else:
            out.append(line)
    return "\n".join(out)


def ensure_consult_handoff_footer(body: str) -> str:
    """#consult 用。末尾に「次:」が無いとき橋渡し3行を補完（忘却防止）。"""
    text = (body or "").rstrip()
    if _CONSULT_NEXT_RE.search(text):
        return normalize_consult_handoff_spacing(text)
    stub = (
        "\n\n次: 人判断のみ\n"
        "\n担当メモ: （Grok未記入・Jarvisが補完）了承後に担当を決めて一声\n"
        "\n橋渡し: 松野が了承したら Grok／大佐 へ一声（当面は人が橋）"
    )
    return normalize_consult_handoff_spacing(text + stub)


def build_text(meta: dict[str, str], body: str, name: str) -> str:
    bot = meta.get("bot") or meta.get("source") or "Grok"
    title = meta.get("title") or first_heading(body) or name
    if meta.get("supersedes"):
        title = f"【訂正版】{title}"
    channel = normalize_channel(meta.get("channel") or "report")
    kind = meta.get("kind") or "定型報告"
    body_clean = body.strip()
    if channel == "consult":
        body_clean = ensure_consult_handoff_footer(body_clean)
    is_weather = "天気" in (meta.get("bot") or "") + title
    if is_weather:
        body_clean = split_weather_item_parts(body_clean)
    # 天気・定型の箇条書きは項目間空行（見やすさ）
    if channel in {"report", "consult"} or is_weather:
        body_clean = normalize_report_item_spacing(body_clean)
    if len(body_clean) > BODY_LIMIT:
        body_clean = body_clean[: BODY_LIMIT - 1] + "…"
    # 秘密っぽい行を落とす（値は出さない）
    filtered: list[str] = []
    for line in body_clean.splitlines():
        low = line.lower()
        if any(
            x in low
            for x in (
                "password",
                "api_key",
                "api-key",
                "secret",
                "token=",
                "webhook",
                "hooks.slack.com",
            )
        ):
            continue
        filtered.append(line)
    body_clean = "\n".join(filtered).strip() or "（本文なし）"
    body_clean = markdown_to_slack(body_clean)
    mention_line = build_mention_line(meta.get("mention", ""))
    if mention_line and channel == "hub":
        body_clean = f"{mention_line}\n{body_clean}"
    if is_weather:
        # 種別／ch の行は天気では読まないので題だけ（Slack FB 2026-10-29）
        return f"【Grok定型報告】{bot}\n*{title}*\n\n{body_clean}"
    return (
        f"【Grok定型報告】{bot}\n"
        f"・種別: {kind}\n"
        f"・題: {title}\n"
        f"・ch: #{channel}\n"
        f"\n{body_clean}"
    )


# --- #report の出し分け（アイテム885） -------------------------------------------
_RED_RE = re.compile(r"🔴|🟡|🚨|:red_circle:|:large_yellow_circle:")
_BOSS_RE = re.compile(r"要ボス([^\n]*)")
# 「要ボス: なし」「要ボス：なし（…）」「*要ボス*: なし」「要ボスなし」だけを「無し」と読む
_BOSS_NONE_RE = re.compile(r"^[\s*_]*(?:[:：][\s*_]*)?(?:なし|無し|ナシ)")
# 「要ボス：#consult 参照」だけの行（中身は #consult 側に出ている）も「無し」と読む。
# 同じ行に別の用件が続く時（「#consult 参照、ほかに〇〇」）は「あり」のまま（括弧の補足だけは可）
_BOSS_POINTER_RE = re.compile(
    r"^[\s*_]*[:：]?[\s*_]*(?:<#[A-Z0-9]+\|)?[#＃]?consult>?[\s*_]*(?:を|の)?[\s*_]*参照"
    r"[\s*_。．.]*(?:[（(][^）)\n]*[）)])?[\s*_。．.]*$",
    re.I,
)
# 問いの形。報告の本文は ①② や 1. 2. を箇条に使うので、それだけでは問いに数えない（317 より狭い）
# 半角 ? は ?diag=1 のような引数を除く。「どちらも」は問いではない
_QUESTION_RE = re.compile(
    r"？|\?(?![\w=])|(?:ます|ません|です)か(?!ら)|でしょうか|どちら(?!も)|選択肢"
    r"|(?<![A-Za-z])[AＡ]\s*(?:[/／]|か|or)\s*[BＢ](?![A-Za-z])"
    r"|案\s*[1１AＡ].*案\s*[2２BＢ]",
    re.S,
)
_URL_RE = re.compile(r"https?://[!-~]+")
_CODE_RE = re.compile(r"`[^`\n]*`")


def quiet_on() -> bool:
    """新ルールが効いているか。JARVIS_GROK_SLACK_REPORT_QUIET=0 で旧の出し方に戻す。"""
    return (os.environ.get(QUIET_ENV) or "").strip().lower() not in ("0", "false", "no", "off")


def has_boss_ask(text: str) -> bool:
    """要ボスの欄に中身があるか。「要ボス」見出しだけ・「要ボス判断」も「あり」と読む（取りこぼし防止）。

    「要ボス: なし」と「要ボス：#consult 参照」だけの行は無しと読む（判断は #consult 側で出る）。
    """
    return any(
        not (_BOSS_NONE_RE.match(m.group(1)) or _BOSS_POINTER_RE.match(m.group(1)))
        for m in _BOSS_RE.finditer(text or "")
    )


def report_keep_reason(meta: dict[str, str], body: str) -> str:
    """#report に出す理由（空なら正常の定型報告＝出さない）。判断・答え・対応が要る物は落とさない。"""
    if not quiet_on():
        return "rollback_env"
    text = "\n".join([meta.get("title", ""), meta.get("kind", ""), body or ""])
    if _RED_RE.search(text):
        return "red"
    if has_boss_ask(text):
        return "boss"
    if _QUESTION_RE.search(_URL_RE.sub(" ", _CODE_RE.sub(" ", text))):  # URL・`コード` の ? は問いに数えない
        return "question"
    return ""


def log_quiet(meta: dict[str, str], body: str, name: str, *, dry_run: bool) -> dict[str, Any]:
    """出さなかった正常の定型報告を実行ログへ1行。本文は 90_archive に残るので題だけ書く。"""
    row = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "file": name,
        "bot": meta.get("bot") or meta.get("source") or "",
        "title": meta.get("title") or first_heading(body) or name,
        "kind": meta.get("kind") or "",
        "why": "quiet_normal_no_boss",
    }
    res: dict[str, Any] = {"ok": True, "quiet": True, "channel": "report", "reason": "quiet_normal_no_boss"}
    if dry_run:
        return {**res, "dry_run": True}
    path = INBOX_STATE_PATH.parent / QUIET_LOG_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:  # 記録できない時は出さずに黙って捨てない。inbox に残して次回に回す
        return {"ok": False, "quiet": True, "error": f"quiet_log_write_failed: {e}"[:200]}
    return {**res, "log": str(path)}


def iter_targets() -> list[tuple[Path, dict[str, str], str]]:
    inbox = folder("inbox_from_grok")
    out: list[tuple[Path, dict[str, str], str]] = []
    for path in list_queue_files(inbox):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        meta, body = parse_frontmatter(text)
        if (meta.get("action") or "").strip() != ACTION:
            continue
        out.append((path, meta, body))
    return out


def archive_path(path: Path) -> Path:
    arch = folder("archive")
    dest = arch / path.name
    if dest.exists():
        stem, suf = path.stem, path.suffix
        dest = arch / f"{stem}_archived{suf}"
    path.rename(dest)
    return dest


def post_slack(channel: str, text: str, *, dry_run: bool, notification_kind: str | None = None) -> dict[str, Any]:
    if dry_run:
        return {"ok": True, "dry_run": True, "channel": channel, "chars": len(text)}
    if not POST.is_file():
        return {"ok": False, "error": "jarvis_slack_webhook_post.py missing"}
    cmd = [
        str(PY),
        str(POST),
        "--channel",
        channel,
        "--text",
        text,
        "--username",
        "Grok via Jarvis",
        "--agent",
        "hawk",
    ]
    if notification_kind:
        cmd.extend(['--notification-kind', notification_kind])
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=60)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    return {
        "ok": r.returncode == 0,
        "suppressed": r.returncode == 0 and '"mode": "quiet"' in (r.stdout or '') or r.returncode == 0 and '"mode": "digest"' in (r.stdout or ''),
        "returncode": r.returncode,
        "stdout": (r.stdout or "")[-300:],
        "stderr": (r.stderr or "")[-300:],
        "channel": channel,
    }


def deliver(meta: dict[str, str], body: str, name: str, *, dry_run: bool) -> dict[str, Any]:
    """行き先へ1件。物件購入だけは物件のスレッドへ出し、出せなければ #consult に倒す。"""
    channel = normalize_channel(meta.get("channel") or "report")
    on = bool((os.environ.get("SLACK_CHANNEL_PURCHASE") or "").strip())
    opts = {'notification_kind': meta['notification_kind']} if meta.get('notification_kind') else {}
    if channel != "purchase" and not (channel == "deal" and on):
        return post_slack(channel, build_text(meta, body, name), dry_run=dry_run, **opts)
    # Decide before a routing fallback to consult can turn routine progress into an approval.
    from jarvis_notification_policy import gate
    policy = gate(build_text(meta, body, name), 'purchase', 'hawk', meta.get('notification_kind'), dry_run=dry_run)
    if not policy['send']:
        return {'ok': policy['recorded'], 'suppressed': True, 'channel': 'purchase', 'policy': policy}
    why = "purchase_off" if not on else "" if meta.get("deal_id") else "no_deal_id"
    if not why and dry_run:
        return {"ok": True, "dry_run": True, "channel": "purchase"}
    if not why:
        try:
            import jarvis_purchase_route as purchase
            from jarvis_mail_action_dio import client

            text = build_text({**meta, "channel": "purchase"}, body, name)
            ts = purchase.post_note(client(), meta["deal_id"].strip(), text, name)
            return {"ok": True, "channel": "purchase", "ts": ts}
        except (SystemExit, Exception) as e:  # noqa: BLE001 — 出せない物を黙って落とさない
            why = type(e).__name__
    res = post_slack("consult", build_text({**meta, "channel": "consult"}, body, name), dry_run=dry_run, **opts)
    return {**res, "purchase_fallback": why}


def report_version(meta: dict[str, str], name: str) -> tuple[str, str, int] | None:
    """週・版が無い既存形式は対象外。名前の週・版は明示値が無い時だけ補完。"""
    match = re.search(r"(?:^|_)(\d{4}-W\d{2})_rev([1-9]\d*)(?=_|\.|$)", name)
    week = meta.get("week_id") or (match.group(1) if match else "")
    rev = meta.get("rev") or (match.group(2) if match else "")
    if not week and not rev:
        return None
    sender = meta.get("source") or meta.get("bot") or ""
    if not week or not re.fullmatch(r"[1-9]\d*", rev) or not sender:
        raise ValueError("versioned report requires source (or bot), week_id and positive integer rev")
    return sender, week, int(rev)


def load_report_state() -> dict[str, Any]:
    # 破損時に空として続行すると旧版が再配信されるため、読み取り失敗は止める。
    if not INBOX_STATE_PATH.exists():
        return {}
    state = json.loads(INBOX_STATE_PATH.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("slack_report_versions", {}), dict):
        raise ValueError("invalid inbox report state")
    for record in state.get("slack_report_versions", {}).values():
        if not isinstance(record, dict) or type(record.get("rev")) is not int or record["rev"] < 1:
            raise ValueError("invalid delivered report revision")
    return state


def save_report_version(key: str, rev: int, name: str, *, status: str = 'sent') -> None:
    # poll の seen / pending 等を保ち、投稿成功直後（archive より先）に記録する。
    state = load_report_state()
    state.setdefault("slack_report_versions", {})[key] = {
        "rev": rev, "file": name, "status": status,
        ("posted_at" if status == 'sent' else "recorded_at"): datetime.now(timezone.utc).isoformat(),
    }
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=INBOX_STATE_PATH.parent, delete=False,
    ) as tmp:
        try:
            json.dump(state, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.close()
            Path(tmp.name).replace(INBOX_STATE_PATH)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def apply_reports(
    items: list[tuple[Path, dict[str, str], str]], *, dry_run: bool, archive_done: bool,
) -> list[dict[str, Any]]:
    """同一スナップショットの最大 rev と配信済み最大 rev を照合する。"""
    prepared = []
    newest: dict[str, int] = {}
    results: list[dict[str, Any]] = []
    for path, meta, body in items:
        try:
            version = report_version(meta, path.name)
        except ValueError as e:
            results.append({"file": path.name, "post": {"ok": False, "error": str(e)}})
            continue
        key = json.dumps(version[:2], ensure_ascii=False) if version else ""
        rev = version[2] if version else 0
        if version:
            newest[key] = max(newest.get(key, 0), rev)
        prepared.append((path, meta, body, key, rev))

    # 手動 apply と15分中継が重なっても、照合〜投稿〜記録を直列化する。
    if not dry_run:
        INBOX_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = nullcontext() if dry_run else INBOX_STATE_PATH.with_suffix(".slack-report.lock").open("a+")
    with lock as fh:
        if fh is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        state = load_report_state() if newest else {}
        delivered = dict(state.get("slack_report_versions", {}))
        # 新版を先に配信する。失敗した場合も同時到着の旧版へ戻さない。
        for path, meta, body, key, rev in sorted(prepared, key=lambda it: -it[4]):
            channel = normalize_channel(meta.get("channel") or "report")
            prior = delivered.get(key, {}).get("rev", 0)
            reason = ""
            if key and rev <= prior:
                reason = "already_delivered" if rev == prior else "older_than_delivered"
            elif key and rev < newest[key]:
                reason = "newer_in_inbox"
            if reason:
                posted = {"ok": True, "skipped": True, "reason": reason}
            elif channel == "report" and not report_keep_reason(meta, body):
                # 正常の定型報告（要ボスなし）は #report に出さず実行ログへ。版は「届けた」と同じに扱う
                posted = log_quiet(meta, body, path.name, dry_run=dry_run)
                if posted.get("ok") and key:
                    if not dry_run:
                        save_report_version(key, rev, path.name)
                    delivered[key] = {"rev": rev}
            else:
                posted = deliver(meta, body, path.name, dry_run=dry_run)
                if posted.get("ok") and key:
                    if not dry_run:
                        save_report_version(key, rev, path.name, status='suppressed' if posted.get('suppressed') else 'sent')
                    delivered[key] = {"rev": rev}
            entry: dict[str, Any] = {
                "file": path.name, "channel": channel,
                "bot": meta.get("bot") or meta.get("source"),
                "title": meta.get("title") or first_heading(body), "post": posted,
            }
            # 新版配信に失敗した時は旧版も inbox に残して再試行する。
            can_archive = not reason or delivered.get(key, {}).get("rev", 0) >= rev
            if posted.get("ok") and not dry_run and archive_done and can_archive:
                try:
                    entry["archived"] = str(archive_path(path))
                except OSError as e:
                    entry["archive_error"] = str(e)[:120]
            results.append(entry)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true", help="Slack 投稿を実行")
    ap.add_argument(
        "--archive-done",
        action="store_true",
        help="投稿成功した MD を 90_archive へ",
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not args.dry_run and not args.apply:
        args.dry_run = True

    if (os.environ.get("JARVIS_GROK_SLACK_REPORT_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        result = {"ok": True, "skipped": True, "reason": "JARVIS_GROK_SLACK_REPORT_DISABLE"}
        print(json.dumps(result, ensure_ascii=False) if args.json else f"📎 skipped: {result}")
        return 0

    found = iter_targets()
    # 古い報告は投稿しない（ファイルは残す）。12/19 に Drive の写しが戻り、過去の報告がまとめて再投稿された
    stale = [it[0].name for it in found if is_stale_request(it[0])]
    items = [it for it in found if it[0].name not in stale]
    results = apply_reports(items, dry_run=args.dry_run, archive_done=args.archive_done)

    summary = {
        "ok": all((r.get("post") or {}).get("ok") for r in results) if results else True,
        "count": len(results),
        "quiet": sum(1 for r in results if (r.get("post") or {}).get("quiet") and (r.get("post") or {}).get("ok")),
        "dry_run": bool(args.dry_run),
        "stale": stale,
        "items": results,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        mode = "dry-run" if args.dry_run else "apply"
        print(f"📎 Grok→Slack定型報告 ({mode}) count={summary['count']}")
        for r in results:
            st = "OK" if (r.get("post") or {}).get("ok") else "FAIL"
            if (r.get("post") or {}).get("quiet"):
                st += "・出さず記録"
            print(f"  - [{st}] #{r.get('channel')} {r.get('file')} — {r.get('title')}")
            if not (r.get("post") or {}).get("ok"):
                err = (r.get("post") or {}).get("stderr") or (r.get("post") or {}).get("error")
                if err:
                    print(f"    {err[:160]}")
        if stale:
            print(f"  （古い報告 {len(stale)} 件は投稿せず残しています）")
        if not results:
            print("  （対象なし）")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
