#!/usr/bin/env python3
"""4者（大佐・番頭・ホーク・ジュゲム）の交代（代行）を1行で残す（AI なし・標準ライブラリだけ）。

  # 代わった時（誰の仕事を・誰が・どのモデルで・なぜ）
  python3 scripts/agent_handoff_log.py --task S1 --from ホーク --to Orca --model 'Claude Sonnet' \
      --reason '残量18%' --result done
  # 今いない／戻った（今日の当番の画面に効く）
  python3 scripts/agent_handoff_log.py --absent ホーク --reason '週枠切れ' --until 2026-12-08T09:00+09:00
  python3 scripts/agent_handoff_log.py --present ホーク
  # 試し（画面・週次の集計から外れる）
  python3 scripts/agent_handoff_log.py --task S1 --from ホーク --to Orca --reason 試し --test
  # 書かずに形だけ見る
  python3 scripts/agent_handoff_log.py ... --dry-run

書き先は Supabase の agent_handoffs（追加だけ）。JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY は
環境変数か .env.jarvis_private。値は表示しない。番頭（Linux VM）やボットは同じ形を REST で POST してよい
（手順は docs/AIエージェントチーム/49_ の R13）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
TABLE = "agent_handoffs"
HANDOFF_RESULTS = ("done", "partial", "failed", "skipped")

# 呼び名のゆれを1つにそろえる（集計が割れないように）
ALIASES = {
    "大佐": "大佐", "taisa": "大佐", "claude": "大佐", "000": "大佐",
    "番頭": "番頭", "番頭さん": "番頭", "banto": "番頭", "bantou": "番頭",
    "ホーク": "ホーク", "hawk": "ホーク", "grok": "ホーク",
    "ジュゲム": "ジュゲム", "jugem": "ジュゲム", "dot": "ジュゲム", "chatgpt": "ジュゲム",
    "orca": "Orca",
}


def norm_agent(name: str | None) -> str | None:
    if name is None:
        return None
    s = name.strip()
    if not s:
        return None
    return ALIASES.get(s.lower(), ALIASES.get(s, s))


def build_row(args: argparse.Namespace, now: datetime | None = None) -> dict[str, Any]:
    """CLI の引数から1行を作る。ネットワーク不要（テスト用）。"""
    now = now or datetime.now(timezone.utc)
    if args.absent or args.present:
        who = norm_agent(args.absent or args.present)
        row: dict[str, Any] = {
            "kind": "presence",
            "from_agent": who,
            "result": "absent" if args.absent else "present",
            "reason": args.reason,
            "until_at": args.until,
        }
    else:
        if not (args.task and args.from_agent and args.to_agent):
            raise ValueError("代行は --task --from --to が要る（不在は --absent 名前）")
        if args.result and args.result not in HANDOFF_RESULTS:
            raise ValueError(f"--result は {'/'.join(HANDOFF_RESULTS)} のどれか")
        row = {
            "kind": "handoff",
            "task": args.task.strip(),
            "from_agent": norm_agent(args.from_agent),
            "to_agent": norm_agent(args.to_agent),
            "model": args.model,
            "reason": args.reason,
            "result": args.result or "done",
        }
    row["happened_at"] = args.at or now.isoformat(timespec="seconds")
    row["source"] = args.source
    row["is_test"] = bool(args.test)
    minute = row["happened_at"][:16]
    row["idem_key"] = ":".join(str(x or "-") for x in (
        row["kind"], row.get("task"), row["from_agent"], row.get("to_agent"), row["result"], minute,
        "test" if row["is_test"] else ""))[:200]
    if args.note:
        row["payload"] = {"note": args.note[:500]}
    return {k: v for k, v in row.items() if v is not None}


def load_env() -> None:
    need = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if all(os.environ.get(k) for k in need):
        return
    for env in (REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"):
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip().removeprefix("export ")
            k, sep, v = line.partition("=")
            if sep and k.strip() in need and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"').strip("'")
        return


def post_row(row: dict[str, Any]) -> tuple[bool, str]:
    """PostgREST へ1行 POST。同じ idem_key は重ねない（ignore-duplicates）。"""
    load_env()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return False, "JARVIS_SUPABASE_* が無い"
    req = urllib.request.Request(
        f"{url}/rest/v1/{TABLE}?on_conflict=idem_key",
        data=json.dumps(row, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=ignore-duplicates,return=representation",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.loads(res.read().decode("utf-8") or "[]")
        if not body:
            return True, "同じ記録が既にある（重ねない）"
        return True, f"id={body[0].get('id')}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"[:200]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="4者の交代（代行）を1行で残す")
    ap.add_argument("--task", help="S1 / S2 / S9 / 食い違いチェック / 別の目線 など")
    ap.add_argument("--from", dest="from_agent", help="本来の担当（ホーク・ジュゲム・大佐・番頭）")
    ap.add_argument("--to", dest="to_agent", help="代わった者（Orca・番頭・大佐・ホーク）")
    ap.add_argument("--model", help="代わりに使ったモデル")
    ap.add_argument("--reason", help="なぜ（残量18%% など）")
    ap.add_argument("--result", help="done / partial / failed / skipped（既定 done）")
    ap.add_argument("--absent", metavar="名前", help="この者が今いない")
    ap.add_argument("--present", metavar="名前", help="この者が戻った")
    ap.add_argument("--until", help="不在の戻り見込み（ISO 8601）")
    ap.add_argument("--at", help="起きた時刻（ISO 8601。既定は今）")
    ap.add_argument("--note", help="補足（500字まで）")
    ap.add_argument("--source", default=os.environ.get("AGENT_HANDOFF_SOURCE", "cli"),
                    help="書いた者・経路（mac_cli / banto_vm など）")
    ap.add_argument("--test", action="store_true", help="試しの行（画面・週次の集計から外れる）")
    ap.add_argument("--dry-run", action="store_true", help="書かずに行を表示")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        row = build_row(args)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.dry_run:
        print(json.dumps(row, ensure_ascii=False, indent=1))
        return 0
    ok, msg = post_row(row)
    print(f"{'記録した' if ok else '記録できなかった'}: {msg}", file=sys.stderr if not ok else sys.stdout)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
