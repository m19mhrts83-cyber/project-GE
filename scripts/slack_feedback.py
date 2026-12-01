#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Slack の報告への松野さんの指摘を判断ログ（owner_decisions）に貯めて読む。AI は呼ばない。

使い方:
  python scripts/slack_feedback.py add --bot 300 --quote "<松野さんの言葉そのまま>" \
      --fix "<次の直し方>" --thread <SlackスレッドURL> [--subject <要点>]
  python scripts/slack_feedback.py list [--days 30] [--bot 300]   # 投稿前に読む
  python scripts/slack_feedback.py weekly                         # 直近7日・繰り返しを先頭に

鍵は環境変数か .env.jarvis_private の JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY。
値は出力しない。決まりは docs/AIエージェントチーム/62_ボット共通ルール入口_20261123.md（11 の Slack の節）。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jarvis_owner_decision_log import contract_row, log_owner_decision  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
ENV_FILES = (REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private")
ENV_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
KIND = "slack_feedback"


# ---------- 純粋関数（テスト対象・ネットワーク無し） ----------

def thread_ts_of(url: str) -> str:
    """Slack の URL からスレッドの ts を取る。thread_ts があれば優先、無ければ p1234567890123456。"""
    u = (url or "").strip()
    q = parse_qs(urlparse(u).query)
    if q.get("thread_ts"):
        return q["thread_ts"][0]
    m = re.search(r"/p(\d{10})(\d{6})", u)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    return u[-60:] or "-"


def idem_key_of(thread_url: str, bot: str) -> str:
    return f"{KIND}:{thread_ts_of(thread_url)}:{bot.strip()}"


def feedback_row(*, bot: str, quote: str, fix: str, thread: str, subject: str | None = None,
                 now: float | None = None) -> dict[str, Any]:
    """owner_decisions の1行（契約 v1）。言葉は note にそのまま入れる（AI で補わない）。"""
    kw = feedback_kwargs(bot=bot, quote=quote, fix=fix, thread=thread, subject=subject)
    return contract_row(**kw, now=now)


def feedback_kwargs(*, bot: str, quote: str, fix: str, thread: str,
                    subject: str | None = None) -> dict[str, Any]:
    return {
        "surface": KIND,
        "action": "rule_accept",
        "source": "slack",
        "target_type": "slack_thread",
        "target_id": thread.strip(),
        "employee": bot.strip(),
        "subject": (subject or quote).strip()[:80],
        "note": quote,
        "ai_proposal": fix,
        "payload": {"kind": KIND},
        "idem_key": idem_key_of(thread, bot),
    }


def _date_jst(created_at: str | None) -> str:
    if not created_at:
        return "----"
    try:
        dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return created_at[:10]
    return dt.astimezone(JST).strftime("%m/%d")


def _one_line(s: str | None, n: int) -> str:
    t = " ".join((s or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def format_list(rows: list[dict[str, Any]]) -> str:
    """iPhone で読める短い形。1件2行＋空行。"""
    if not rows:
        return "直近の指摘：0件"
    out = [f"直近の指摘：{len(rows)}件", ""]
    for r in rows:
        out.append(f"{_date_jst(r.get('created_at'))} {r.get('employee') or '-'}「{_one_line(r.get('note'), 60)}」")
        out.append(f"→ {_one_line(r.get('ai_proposal'), 60)}")
        out.append("")
    return "\n".join(out).rstrip()


def group_key(r: dict[str, Any]) -> str:
    """同じ指摘とみなすキー。subject（要点）の空白を詰めた物。"""
    return re.sub(r"\s+", "", (r.get("subject") or r.get("note") or "")).lower()


def format_weekly(rows: list[dict[str, Any]]) -> str:
    """直近7日分。同じ指摘が2回以上の物を先頭（共通ルールへ入れる候補）。"""
    if not rows:
        return "週の指摘まとめ：0件"
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[group_key(r)].append(r)
    ordered = sorted(groups.values(), key=lambda g: (-len(g), min(str(x.get("created_at")) for x in g)))
    repeat = [g for g in ordered if len(g) >= 2]
    single = [g for g in ordered if len(g) < 2]
    out = [f"週の指摘まとめ：{len(rows)}件（繰り返し {len(repeat)}）", ""]
    if repeat:
        out.append("■ 繰り返し（決まりに上げる候補）")
        for g in repeat:
            bots = "・".join(sorted({str(x.get("employee") or "-") for x in g}))
            out.append(f"{len(g)}回 {bots}「{_one_line(g[0].get('subject') or g[0].get('note'), 50)}」")
            out.append(f"→ {_one_line(g[-1].get('ai_proposal'), 60)}")
            out.append("")
    if single:
        out.append("■ 1回だけ")
        for g in single:
            r = g[0]
            out.append(f"{_date_jst(r.get('created_at'))} {r.get('employee') or '-'}「{_one_line(r.get('note'), 50)}」")
            out.append(f"→ {_one_line(r.get('ai_proposal'), 60)}")
            out.append("")
    return "\n".join(out).rstrip()


# ---------- ネットワーク ----------

def ensure_env() -> bool:
    missing = [k for k in ENV_KEYS if not (os.environ.get(k) or "").strip()]
    if not missing:
        return True
    for path in ENV_FILES:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$", line)
            if m and m.group(1) in missing and not line.lstrip().startswith("#"):
                os.environ[m.group(1)] = m.group(2).strip().strip("\"'")
        missing = [k for k in ENV_KEYS if not (os.environ.get(k) or "").strip()]
        if not missing:
            return True
    print("鍵が見つからない: " + ", ".join(missing), file=sys.stderr)
    return False


def fetch_rows(days: int, bot: str | None = None) -> list[dict[str, Any]]:
    from supabase import create_client

    sb = create_client(os.environ["JARVIS_SUPABASE_URL"], os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"])
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    q = (
        sb.table("owner_decisions")
        .select("created_at,employee,subject,note,ai_proposal,target_id")
        .eq("payload->>kind", KIND)
        .gte("created_at", since)
        .order("created_at", desc=True)
        .limit(200)
    )
    if bot:
        q = q.eq("employee", bot)
    return list(q.execute().data or [])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Slack の報告への指摘を判断ログに貯めて読む")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="指摘を1行記録")
    a.add_argument("--bot", required=True, help="指摘を受けたボット（例: 300）")
    a.add_argument("--quote", required=True, help="松野さんの言葉そのまま")
    a.add_argument("--fix", required=True, help="次の直し方")
    a.add_argument("--thread", required=True, help="Slack スレッドの URL")
    a.add_argument("--subject", help="要点（同じ指摘をまとめる時のキー）")
    a.add_argument("--dry-run", action="store_true", help="書かずに行の形だけ出す")
    ls = sub.add_parser("list", help="直近の指摘（投稿前に読む）")
    ls.add_argument("--days", type=int, default=30)
    ls.add_argument("--bot")
    sub.add_parser("weekly", help="直近7日のまとめ（繰り返しを先頭）")
    args = ap.parse_args(argv)

    if args.cmd == "add" and args.dry_run:
        import json

        row = feedback_row(bot=args.bot, quote=args.quote, fix=args.fix, thread=args.thread, subject=args.subject)
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return 0
    if not ensure_env():
        return 2
    if args.cmd == "add":
        ok = log_owner_decision(**feedback_kwargs(
            bot=args.bot, quote=args.quote, fix=args.fix, thread=args.thread, subject=args.subject))
        print("記録しました" if ok else "記録できませんでした（上のエラーを見る）")
        return 0 if ok else 1
    try:
        if args.cmd == "list":
            print(format_list(fetch_rows(args.days, args.bot)))
        else:
            print(format_weekly(fetch_rows(7)))
    except Exception as e:  # noqa: BLE001
        # 読めなかった時は「指摘なし」と扱わない（0件と区別する）
        print(f"読み取り失敗（指摘0件ではない）: {type(e).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
