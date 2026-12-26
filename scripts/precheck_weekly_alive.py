#!/usr/bin/env python3
"""週次の生存確認の定時の事前チェック（アイテム484）。AI を呼ばない・外へ送らない・何も書かない。

対象: 300室 週次の生存確認（金曜21:20）… --room 300
      週次の生存確認（100番台・毎週金曜21:30）… --room 100

読む物: 定時の見張り（docs/AIエージェントチーム/72_・scripts/jarvis_schedule_watch.py）が30分ごとに書く
  .jarvis_state/schedule_watch.json の rows。label の先頭が室番号（例「300 jarvis.todoist-318」）。
起こす: その室の定時に ⚫止まり（stopped）・🔴失敗（failed）が1本以上ある時。
  --include-yellow を付けると 🟡空振りの疑い も起こす理由に数える（既定は数えない）。
読めない扱い（起こす）: ファイルが無い・形が違う／checked_at が --max-age-hours 時間より前／
  errors（収集できなかった種類）がある／その室の行が0本。

終了コード: 0=AI を起こす 1=見送り（全員動いている週）
最後の行: seen=<その室の定時の数> new=<止まり・失敗の数> room=<室> [ids=...] [error=...]
標準ライブラリのみ。60秒以内。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
WATCH = REPO / ".jarvis_state" / "schedule_watch.json"


def run(room: str, *, path: Path = WATCH, now: datetime | None = None, max_age_hours: float = 3,
        include_yellow: bool = False) -> tuple[str, int]:
    now = now or datetime.now(JST)
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = d["rows"]
        checked = datetime.fromisoformat(str(d["checked_at"]).replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=JST)
        if not isinstance(rows, list):
            raise ValueError("rows")
    except Exception as e:  # noqa: BLE001
        return f"seen=0 new=0 room={room} error=schedule_watch_{type(e).__name__}", 0
    mine = [r for r in rows if isinstance(r, dict) and str(r.get("label") or "").split(" ", 1)[0] == room]
    bad = [r for r in mine if r.get("status") not in ("ok", None)
           or (include_yellow and r.get("state") == "yellow")]
    errs = []
    age_h = (now - checked).total_seconds() / 3600
    if age_h > max_age_hours:
        errs.append(f"schedule_watch_stale_{age_h:.0f}h")
    if d.get("errors"):
        errs.append("collect:" + ",".join(sorted(str(k) for k in d["errors"])))
    if not mine:
        errs.append("no_rows_for_room")
    line = f"seen={len(mine)} new={len(bad)} room={room}"
    if bad:
        line += " ids=" + ",".join(str(r.get("id")) for r in bad[:5]) + (" ほか" if len(bad) > 5 else "")
    if errs:
        line += " error=" + ";".join(errs)
    return line, 0 if (bad or errs) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="週次の生存確認の事前チェック")
    ap.add_argument("--room", required=True, help="室番号（300・100 など。label の先頭と比べる）")
    ap.add_argument("--path", default=str(WATCH), help="schedule_watch.json の場所")
    ap.add_argument("--max-age-hours", type=float, default=3, help="見張りの結果がこれより古ければ起こす（既定3時間）")
    ap.add_argument("--include-yellow", action="store_true", help="🟡空振りの疑いも起こす理由にする")
    a = ap.parse_args(argv)
    line, code = run(a.room, path=Path(a.path), max_age_hours=a.max_age_hours, include_yellow=a.include_yellow)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
