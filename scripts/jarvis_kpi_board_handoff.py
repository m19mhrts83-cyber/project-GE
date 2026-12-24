#!/usr/bin/env python3
"""KPI ボードの「担当に渡す」を拾う役（アイテム592・2026-12-23 大佐の指示で作り直し）。

Orca の定時（5分おき）が `check` を precheck に使い、渡す行がある時だけ大佐を起こす。
大佐は `list --json` で行を読み、アイテムにして担当へ振り、`mark` で結果を書く。
（docs/AIエージェントチーム/79_KPIボード_20261223.md の 6〜8）

このプログラムは orca を呼ばない。`orca orchestration send` は Orca のターミナルの外
（launchd・普通のシェル）からは送り手が決まらず通らないため、送る道そのものを置かない。
AI は呼ばない。外への送信・削除はしない。書くのは mark の1行だけ。

使い方:
  python3 scripts/jarvis_kpi_board_handoff.py check
      渡す行（action=handoff・handoff_state=pending）の件数だけを出す。
      1件以上＝exit 0／0件＝exit 1／読めない＝exit 2
  python3 scripts/jarvis_kpi_board_handoff.py list --json
      渡す行を JSON で出す（id・row_id・title・value・href・created_at）。読めない＝exit 2
  python3 scripts/jarvis_kpi_board_handoff.py mark --id <n> --sent --item <アイテムの番号> --to <担当の呼び名>
      渡せた。--item・--to を付けると、画面のその行に「渡した先: <担当>・アイテム<N>」と出る（締めの分 C1）。
      表に結果の列（handoff_to・handoff_item）がまだ無い時は sent だけを書き、標準エラーにそう出す（exit 0）。
  python3 scripts/jarvis_kpi_board_handoff.py mark --id <n> --failed --error '<短い理由>'
      行に結果を書く（handoff_state・handoff_at・handoff_tries・handoff_error）。
      書けた＝exit 0／その行は書けない（無い・渡す行でない・もう sent）＝exit 1／読めない・書けない＝exit 2
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))
TABLE = "kpi_board_actions"

def _hm(iso: str | None) -> str:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(JST)
    except (TypeError, ValueError):
        return "不明"
    return f"{d.month}/{d.day} {d.hour:02d}:{d.minute:02d}"


def safe_href(href: Any) -> str:
    """開く先はアプリの中の道だけ。それ以外はボードへ。"""
    h = str(href or "").strip()
    return h if h.startswith("/") and not h.startswith("//") else "/kpi"


LIST_FIELDS = ("id", "row_id", "title", "value", "href", "created_at")
ERROR_MAX = 300  # 表の handoff_error の長さの上限
TO_MAX = 40  # 表の handoff_to の長さの上限
RESULT_FIELDS = ("handoff_to", "handoff_item")


def list_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """list --json に出す形。決めた項目だけ・開く先は安全な道だけ。"""
    out = []
    for r in rows:
        d = {k: r.get(k) for k in LIST_FIELDS}
        d["href"] = safe_href(r.get("href"))
        out.append(d)
    return out


def check_exit(count: int) -> int:
    """precheck の約束: 1件以上＝0（起こす）／0件＝1（起こさない）。読めない時の 2 は呼び側が返す。"""
    return 0 if count > 0 else 1


def can_mark(row: dict[str, Any] | None) -> str | None:
    """結果を書いてよい行か。だめなら理由。sent の行は書き換えない（渡し済みを失敗に戻さない）。"""
    if not row:
        return "その id の行はありません"
    if row.get("action") != "handoff":
        return "「担当に渡す」の行ではありません"
    if row.get("handoff_state") == "sent":
        return "もう sent です（書き換えません）"
    if row.get("handoff_state") == "cancelled":
        return "松野さんが取り消した行です（書き換えません）"
    return None


def plan_mark(row: dict[str, Any], *, sent: bool, error: str | None, now: datetime) -> dict[str, Any]:
    """mark で行に書く値。試した回数は1つ増やし、試した時刻を handoff_at に入れる。"""
    return {
        "handoff_state": "sent" if sent else "failed",
        "handoff_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "handoff_tries": int(row.get("handoff_tries") or 0) + 1,
        "handoff_error": None if sent else (" ".join(str(error or "").split())[:ERROR_MAX] or "理由なし"),
    }


def plan_result(*, item: int | None, to: str | None) -> dict[str, Any]:
    """mark --sent に添える結果（渡した先・アイテムの番号）。無い物は書かない。"""
    out: dict[str, Any] = {}
    name = " ".join(str(to or "").split())[:TO_MAX]
    if name:
        out["handoff_to"] = name
    if item is not None:
        out["handoff_item"] = int(item)
    return out


def missing_result_column(e: Exception) -> bool:
    """結果の列がまだ無い表（SQL を当てる前）のエラーか。"""
    text = f"{getattr(e, 'code', '')} {getattr(e, 'message', '')} {e}"
    return ("42703" in text or "PGRST204" in text) and any(f in text for f in RESULT_FIELDS)


def _load_env_file() -> None:
    """~/git-repos/.env.jarvis_private を読む（値は出さない・既にある env は上書きしない）。"""
    for f in (Path.home() / "git-repos/.env.jarvis_private", Path(__file__).resolve().parents[1] / ".env.jarvis_private"):
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.replace("export ", "").strip()
            if k.startswith("JARVIS_SUPABASE_") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")
        return


def _client() -> Any | None:
    _load_env_file()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が未設定", file=sys.stderr)
        return None
    try:
        from supabase import create_client

        return create_client(url, key)
    except Exception as e:  # noqa: BLE001
        print(f"Supabase につなげませんでした: {type(e).__name__}", file=sys.stderr)
        return None


def _pending(sb: Any, limit: int) -> list[dict[str, Any]]:
    res = (sb.table(TABLE).select(",".join(LIST_FIELDS))
           .eq("action", "handoff").eq("handoff_state", "pending").order("created_at").limit(limit).execute())
    return list(res.data or [])


def _unreadable(e: Exception) -> int:
    # 読めない事を「渡す物が無い」と扱わない
    print(f"{TABLE} を読めませんでした: {type(e).__name__}", file=sys.stderr)
    return 2


def cmd_check(a: argparse.Namespace) -> int:
    sb = _client()
    if sb is None:
        return 2
    try:
        res = sb.table(TABLE).select("id", count="exact").eq("action", "handoff").eq("handoff_state", "pending").limit(1).execute()
        count = res.count if res.count is not None else len(res.data or [])
    except Exception as e:  # noqa: BLE001
        return _unreadable(e)
    print(count)
    return check_exit(count)


def cmd_list(a: argparse.Namespace) -> int:
    sb = _client()
    if sb is None:
        return 2
    try:
        rows = list_rows(_pending(sb, a.limit))
    except Exception as e:  # noqa: BLE001
        return _unreadable(e)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif not rows:
        print("渡す行はありません")
    else:
        for r in rows:
            print(f"id={r['id']} {_hm(r['created_at'])} {r['title'] or '（題なし）'}" + (f"（{r['value']}）" if r["value"] else "") + f" {r['href']}")
    return 0


def cmd_mark(a: argparse.Namespace) -> int:
    sb = _client()
    if sb is None:
        return 2
    try:
        res = sb.table(TABLE).select("id,action,handoff_state,handoff_tries").eq("id", a.id).limit(1).execute()
        row = (res.data or [None])[0]
    except Exception as e:  # noqa: BLE001
        return _unreadable(e)
    why = can_mark(row)
    if why:
        print(f"id={a.id}: {why}", file=sys.stderr)
        return 1
    upd = plan_mark(row, sent=a.sent, error=a.error, now=datetime.now(JST))
    result = plan_result(item=a.item, to=a.to) if a.sent else {}

    def write(values: dict[str, Any]) -> Any:
        return sb.table(TABLE).update(values).eq("id", a.id).eq("action", "handoff").in_("handoff_state", ["pending", "failed"]).execute()

    no_result = False
    try:
        try:
            done = write({**upd, **result})
        except Exception as e:  # noqa: BLE001
            if not (result and missing_result_column(e)):
                raise
            # 結果の列がまだ無い表: 渡せた事（sent）だけは必ず残す
            no_result = True
            done = write(upd)
    except Exception as e:  # noqa: BLE001
        print(f"{TABLE} に書けませんでした: {type(e).__name__}", file=sys.stderr)
        return 2
    if not (done.data or []):
        print(f"id={a.id}: 書けた行がありません", file=sys.stderr)
        return 2
    if no_result:
        print(f"id={a.id}: 表に結果の列（handoff_to・handoff_item）がまだ無いので、渡した先・アイテムの番号は書けていません（sent は書けた）", file=sys.stderr)
    tail = "".join(f"・{k}={v}" for k, v in result.items()) if result and not no_result else ""
    print(f"id={a.id} → {upd['handoff_state']}（{upd['handoff_tries']}回目）{tail}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="KPI ボードの「担当に渡す」を拾う役（AI も orca も呼ばない）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="渡す行の件数だけを出す（1件以上=0・無し=1・読めない=2）").set_defaults(fn=cmd_check)
    ls = sub.add_parser("list", help="渡す行を出す")
    ls.add_argument("--json", action="store_true", help="JSON で出す")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(fn=cmd_list)
    mk = sub.add_parser("mark", help="行に結果を書く")
    mk.add_argument("--id", type=int, required=True)
    g = mk.add_mutually_exclusive_group(required=True)
    g.add_argument("--sent", action="store_true", help="渡せた")
    g.add_argument("--failed", action="store_true", help="渡せなかった（--error に短い理由）")
    mk.add_argument("--error", default=None, help="--failed の短い理由（取引先名・金額は書かない）")
    mk.add_argument("--item", type=int, default=None, help="--sent の時: 作ったアイテムの番号（画面の行に出る）")
    mk.add_argument("--to", default=None, help="--sent の時: 渡した先の呼び名（担当のボットの名前。取引先名・人の名前は書かない）")
    mk.set_defaults(fn=cmd_mark)
    a = ap.parse_args(argv)
    if a.cmd == "mark" and a.failed and not (a.error or "").strip():
        ap.error("--failed には --error '<短い理由>' が要ります")
    if a.cmd == "mark" and a.sent and a.error:
        ap.error("--error は --failed の時だけ")
    if a.cmd == "mark" and a.failed and (a.item is not None or a.to):
        ap.error("--item・--to は --sent の時だけ")
    if a.cmd == "mark" and a.item is not None and a.item <= 0:
        ap.error("--item は 1 以上の番号")
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
