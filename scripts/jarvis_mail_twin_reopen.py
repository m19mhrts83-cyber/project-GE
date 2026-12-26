#!/usr/bin/env python3
"""双子として一緒に閉じた行を pending に戻す（116 メール要対応・アイテム660）。

返信・見送り・回答済み・送信済み照合で、取込の経路が違う同じメールの pending の行も同じ状態にしている
（scripts/jarvis_mail_twin.py・apps/jarvis-dashboard/lib/mailTwin.ts）。判定を誤って別のメールを閉じた時に使う。

  python scripts/jarvis_mail_twin_reopen.py --by <閉じた側の行 id>            # 読むだけ（既定）
  python scripts/jarvis_mail_twin_reopen.py --by <閉じた側の行 id> --push     # pending に戻す
  python scripts/jarvis_mail_twin_reopen.py --id <戻したい行 id> --push       # 1行だけ

戻すのは payload.slack_ma_twin_closed があり、その時の status のままの行だけ（後で人が変えた行は触らない）。
印は消さず slack_ma_twin_reopened に移す（いつ・誰の分を戻したかを残す）。
双子として付けた「出し済み」の印（slack_ma_dedupe_via=same_mail_twin）も同じ所へ移し、116 が出し直せるようにする。
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

JST = timezone(timedelta(hours=9))


# 双子として「出し済み」にした印（jarvis_mail_action_slack_post.mark_twin_sibling）。
# 判定の誤りで閉じた行は、この印も誤りなので外し、116 がもう一度カードに出せるようにする。
SIBLING_KEYS = (
    "slack_ma_posted_at",
    "slack_ma_first_posted_at",
    "slack_ma_dedupe_sibling_of",
    "slack_ma_dedupe_via",
    "slack_ma_channel",
    "slack_ma_ts",
    "slack_ma_digest",
)


def reopen_payload(payload: dict[str, Any], *, at: str) -> dict[str, Any]:
    out = dict(payload or {})
    mark = out.pop("slack_ma_twin_closed", None)
    rec: dict[str, Any] = {**(mark or {}), "reopened_at": at}
    if out.get("slack_ma_dedupe_via") == "same_mail_twin":
        rec["sibling_mark"] = {k: out.pop(k) for k in SIBLING_KEYS if k in out}
    out["slack_ma_twin_reopened"] = rec
    return out


def reopen(sb: Any, rows: list[dict[str, Any]], *, push: bool, at: str | None = None) -> list[str]:
    at = at or datetime.now(JST).isoformat(timespec="seconds")
    done: list[str] = []
    for r in rows:
        pl = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        mark = pl.get("slack_ma_twin_closed")
        if not isinstance(mark, dict):
            continue
        st = str(r.get("status") or "")
        if st != str(mark.get("status") or ""):
            print(f"# skip id={r.get('id')}: いまの status={st} が閉じた時と違う（人が変えた）")
            continue
        print(f"# reopen id={r.get('id')} by={mark.get('by')} {st} → pending" + ("" if push else " (dry-run)"))
        if not push:
            continue
        upd = (
            sb.table("triage_items")
            .update({"status": "pending", "payload": reopen_payload(pl, at=at), "updated_at": at})
            .eq("id", r["id"])
            .eq("status", st)
            .execute()
        )
        if upd.data:
            done.append(str(r["id"]))
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--by", help="閉じた側（返信・見送りした行）の id")
    g.add_argument("--id", help="戻したい行の id")
    ap.add_argument("--push", action="store_true", help="書き込む（無ければ読むだけ）")
    args = ap.parse_args(argv)

    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    q = sb.table("triage_items").select("id,status,payload")
    q = q.eq("payload->slack_ma_twin_closed->>by", args.by) if args.by else q.eq("id", args.id)
    rows = list(q.limit(50).execute().data or [])
    done = reopen(sb, rows, push=args.push)
    print(f"# twin reopen: found={len(rows)} reopened={len(done)} push={bool(args.push)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
