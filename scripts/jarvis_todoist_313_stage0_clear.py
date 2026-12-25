#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""313 段階0 — 期日超過の棚卸し（提案→了承後のみ apply）.

何をする物か:
  Todoist の期日超過を古い順に番号付きで並べ、新しい期日の案を出す。目標は超過10件以下。
  題の言葉と超過日数だけで決め、AI は呼ばない。タスクの完了（close）・削除はしない。
  既定は提案のみ。--apply --select で選んだ分だけ、根拠コメントを付けて期日を動かす。
  案の決め方（今日から数える。土日は避けない）:
    題に 要ボス・要確認・検討・どうする・振込・解約 がある → 要確認（番号で選んでも動かさない）
    30日以上の超過 → 14日後／14〜29日 → 7日後／それより短い → 2日後
  週の本線は jarvis_todoist_313_weekly.py。これは手動用（定時からは呼ばれない）。

入力:
  引数なし（既定）           一覧と案を出す。Todoist は読むだけ
  --apply --select 1,3       その番号の期日を動かす
  --apply --select all-safe  要確認以外の全部を動かす
  --author NAME              根拠コメントの書き手（既定は TODOIST_313_AUTHOR、無ければ Jarvis）
  読む物: Todoist の期日超過タスク（最大200件）

出力:
  stdout に一覧（最大40件）と結果。
  .jarvis_state/todoist_313_stage0.json（リポ基準。--apply の有無によらず毎回上書き）。
  終了コード: 0=成功／1=--apply で対象なし／2=トークン未設定。API の失敗は例外で止まる。

使う前の注意:
  番号は実行のたびに取り直して振る。一覧を見てから --apply までに超過の顔ぶれが変わると番号がずれるので、
  直前に一覧を出し直してから選ぶ。
  超過の絞り込みは Todoist 側に任せ、こちらでは日付を見直さない。一覧に0日やマイナスの日数があれば --apply しない。
  期日は日付だけで上書きする。時刻付き・繰り返しのタスクは、選ぶ前に Todoist で期日を確かめる。

設定（秘密の値はコード・ログに出さない。雛形は config/personal.example.env）:
  他の環境で差し替える所
    TODOIST_API_TOKEN_OWNER   Todoist の本人権限トークン（無ければ TODOIST_API_TOKEN）。環境変数だけ
    TODOIST_313_AUTHOR        根拠コメントの書き手（任意）。環境変数だけ
    OWNER_NAME                「要確認（〇〇）」の呼び名（無ければ「オーナー」）。環境変数 → .env.jarvis_private の順
    NEED_CONFIRM_RE（下の定数） 要確認とみなす題の言葉

画面:
  ブラウザ・Selenium は使わない（selenium_env は Python の置き場の名前だけ）。画面なし・ロック中でも動く。

実行例:
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_313_stage0_clear.py
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_313_stage0_clear.py --apply --select 1,3

テスト: scripts/tests/test_jarvis_todoist_313_stage0_clear.py（ネットなし）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import jarvis_todoist_313_http as http313  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = ZoneInfo("Asia/Tokyo")
STATE = REPO / ".jarvis_state" / "todoist_313_stage0.json"
NEED_CONFIRM_RE = re.compile(r"(要ボス|要確認|検討|どうする|振込|解約)", re.I)


def _owner_name() -> str:
    """本人の呼び名（OWNER_NAME）。読めない・未設定なら「オーナー」。"""
    try:
        return personal_value("OWNER_NAME").strip() or "オーナー"
    except ValueError:  # 設定ファイルの引用符の閉じ忘れなど
        return "オーナー"


def _token() -> str:
    return (
        os.environ.get("TODOIST_API_TOKEN_OWNER")
        or os.environ.get("TODOIST_API_TOKEN")
        or ""
    ).strip()


def _api(method: str, path: str, body: dict | None = None) -> dict:
    tok = _token()
    if not tok:
        raise SystemExit("TODOIST_API_TOKEN がありません（.env.jarvis_private を source）")
    return http313.request(method, path, tok, body)


def _propose(days: int, title: str) -> dict:
    today = datetime.now(JST).date()
    need = bool(NEED_CONFIRM_RE.search(title))
    if need:
        return {
            "action": "ask",
            "label": f"要確認（{_owner_name()}）",
            "new_due": (today + timedelta(days=7)).isoformat(),
        }
    if days >= 30:
        return {
            "action": "reschedule",
            "label": "長期超過→2週間後へ",
            "new_due": (today + timedelta(days=14)).isoformat(),
        }
    if days >= 14:
        return {
            "action": "reschedule",
            "label": "2週超→1週間後へ",
            "new_due": (today + timedelta(days=7)).isoformat(),
        }
    return {
        "action": "reschedule",
        "label": "短期超過→2営業日後",
        "new_due": (today + timedelta(days=2)).isoformat(),
    }


def inventory() -> list[dict]:
    today = datetime.now(JST).date()
    raw = _api("GET", "/tasks?filter=overdue&limit=200")
    tasks = raw.get("results", raw) if isinstance(raw, dict) else raw
    rows: list[dict] = []
    for i, t in enumerate(tasks or [], start=1):
        due = (t.get("due") or {}).get("date") or ""
        try:
            d0 = date.fromisoformat(due[:10])
        except ValueError:
            continue
        days = (today - d0).days
        title = str(t.get("content") or "")
        prop = _propose(days, title)
        rows.append({
            "n": i,
            "task_id": str(t.get("id") or ""),
            "title": title,
            "days_over": days,
            "due": due[:10],
            **prop,
        })
    rows.sort(key=lambda r: -int(r["days_over"]))
    for i, r in enumerate(rows, start=1):
        r["n"] = i
    return rows


def apply_one(row: dict, author: str) -> bool:
    tid = row["task_id"]
    if row["action"] == "ask":
        print(f"  skip #{row['n']} 要確認: {row['title'][:40]}")
        return False
    due = row["new_due"]
    comment = (
        f"【{author}】\nサマリ: 313段階0棚卸し — {row['label']}（due→{due}）\n"
        f"アウトプット:\n- [該当](https://app.todoist.com/app/task/{tid})\n"
    )
    _api("POST", "/comments", {"task_id": tid, "content": comment[:1900]})
    _api("POST", f"/tasks/{tid}", {"due_date": due})
    print(f"  ok #{row['n']} → {due} {row['title'][:40]}")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--select", default="", help="番号 1,3 または all-safe")
    ap.add_argument("--author", default=os.environ.get("TODOIST_313_AUTHOR") or "Jarvis")
    args = ap.parse_args(argv)

    if not _token():
        print("❌ TODOIST_API_TOKEN 未設定", file=sys.stderr)
        return 2

    rows = inventory()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(
            {"at": datetime.now(JST).isoformat(timespec="seconds"), "rows": rows},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(f"📎 313段階0棚卸し: 超過 {len(rows)} 件（目標≤10）")
    for r in rows[:40]:
        flag = "⚠要確認" if r["action"] == "ask" else r["action"]
        print(
            f"  #{r['n']:02d} {r['days_over']:2d}日 [{flag}] "
            f"{r['title'][:50]} → {r.get('new_due')}"
        )
    if len(rows) > 40:
        print(f"  …他 {len(rows) - 40} 件")

    if not args.apply:
        print("了承後: --apply --select 1,2,5 または --select all-safe（要確認以外）")
        return 0

    if args.select.strip().lower() == "all-safe":
        targets = [r for r in rows if r["action"] != "ask"]
    else:
        nums = {int(x) for x in re.findall(r"\d+", args.select)}
        targets = [r for r in rows if r["n"] in nums]

    if not targets:
        print("対象なし")
        return 1

    ok = 0
    for r in targets:
        if apply_one(r, args.author):
            ok += 1

    left = inventory()
    print(f"✅ 適用 {ok} 件 / 残り超過 {len(left)} 件")
    if len(left) > 10:
        print(f"⚠️ まだ10件超。要確認分は{_owner_name()}判断、または cleanup 3択へ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
