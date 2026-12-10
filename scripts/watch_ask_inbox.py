#!/usr/bin/env python3
"""判断 DM のボタンで押された選択を、Orca のボットへ届ける（2026-12-09・試行）。

`orca bot item comment` はボットのチャットからしか打てない（precheck やターミナルからは断られる）。
そこで 2 段にする:
  1. check（AI なし・ボットの定時 automation の --precheck）:
       watch_ask_picks にこのボットの未届けがあれば exit 0（回を起こす）、無ければ exit 1（回を飛ばす）
  2. ボットの回（チャット）で:
       pending  未届けを 1 行ずつ JSON で出す
       → 各行を `orca bot item comment <item> --text "…"` してから
       done <ask_id> --note "<結果>"  届けた印（同じ行は二度届けない）
         あわせて元の DM を「✅ 回答済み：<番号> <選択肢>（ボタン）」に直し ✅ を付ける（2026-12-10）。
         orca slack edit/react はボットのチャットからしか打てないので、precheck ではなくここで付ける。
         DM の印が付かなくても届けた印は残る（出力に「DM の印: …」と分けて書く）。--no-mark で付けない。

  例（大佐・5分おき）:
    orca automations create --bot 001 --name "判断ボタンの受け取り" --trigger "*/5 * * * *" \
      --runs-in chat --precheck "python3 <repo>/scripts/watch_ask_inbox.py check --bot 001" \
      --prompt "python3 <repo>/scripts/watch_ask_inbox.py pending --bot 001 の各行を…"
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402


def comment_text(row: dict) -> str:
    return f"判断ボタンで受けました：{row.get('choice')} {row.get('choice_label')}（{row.get('picked_at', '')}・ask_id={row.get('ask_id')}）"


def mark_dm(row: dict, ledger: lib.Ledger | None = None, runner=None) -> str:
    """届けた行の元 DM に「✅ 回答済み」を付ける。結果は 1 行の説明（失敗しても例外にしない）。"""
    ledger = ledger or lib.Ledger()
    ask = ledger.find(str(row.get("ask_id") or ""))
    if not ask:
        return "台帳に無い DM（この仕組みより前に送った）ので印は付けない"
    try:
        choice = int(row.get("choice") or 0) or None
    except (TypeError, ValueError):
        choice = None
    _, msg = lib.apply_mark(ledger, ask, "answered", choice=choice, label=str(row.get("choice_label") or ""), via="button", runner=runner)
    return msg


def main(argv: list[str] | None = None, picks: lib.Picks | None = None, ledger: lib.Ledger | None = None, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "pending"):
        p = sub.add_parser(name)
        p.add_argument("--bot", required=True)
    d = sub.add_parser("done")
    d.add_argument("ask_id")
    d.add_argument("--note", default="item comment")
    d.add_argument("--no-mark", action="store_true", help="元の DM に ✅ の印を付けない")
    a = ap.parse_args(argv)

    if picks is None:
        lib.load_private_env()
        try:
            picks = lib.Picks()
        except RuntimeError:
            print("Supabase の設定が無い", file=sys.stderr)
            return 2  # check でも 0 以外＝回を起こさない

    try:
        if a.cmd == "check":
            n = len(picks.pending(a.bot))
            print(f"未届け {n} 件")
            return 0 if n else 1
        if a.cmd == "pending":
            for row in picks.pending(a.bot):
                print(json.dumps({**row, "comment": comment_text(row)}, ensure_ascii=False))
            return 0
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row = picks.mark_delivered(a.ask_id, a.note, now)
        print("届けた印を付けた" if row else "もう届け済みか、見つからない")
        if row and not a.no_mark:
            print(f"DM の印: {mark_dm(row if isinstance(row, dict) else {'ask_id': a.ask_id}, ledger, runner)}")
        return 0 if row else 1
    except ValueError as e:
        print(f"引数が正しくない: {e}", file=sys.stderr)
        return 2
    except OSError as e:  # urllib のエラー（URLError は OSError）
        print(f"Supabase に届かない: {type(e).__name__}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
