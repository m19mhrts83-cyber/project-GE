#!/usr/bin/env python3
"""利用枠の声かけ定時の事前チェック（アイテム484）。AI を呼ばない・外へ送らない・何も書かない。

対象の定時と、定時の文面から読み取った線（線は引数で渡す。文面を変えたら引数も合わせる）:
  週枠 残り24時間の声かけ（火 7:05）        --tool claude --within-hours 30
      文面「claude の週枠の回復まで30時間を切っていなければ NO_REPLY」
  Codex 週枠 残り24時間の声かけ（金 14:00） --tool codex --within-hours 30 --min-left-pct 15
      文面「回復まで30時間を超える、または残りが15%以下なら NO_REPLY」
  ホークの利用枠 水曜の見張り（50%）         --tool grok --over-used-pct 50
      文面「50% 以下なら NO_REPLY。読めなければ『読めなかった』と1行出す」

読む物:
  claude・codex … `~/.local/bin/ai-usage --json`（--usage-json で JSON ファイルを渡すこともできる）
  grok        … Grok Bot アプリの weekly-usage キャッシュ（scripts/grok_usage.py の read_app_cache と同じ読み方）

起こす条件: 渡した線をすべて満たした時だけ。
  --within-hours H   週枠の回復まで H 時間以内
  --min-left-pct P   残り（100-使用率）が P% より多い
  --over-used-pct P  使用率が P% より多い

終了コード: 0=AI を起こす（線を越えた／読めない・形が違う・回復時刻を過ぎた古い値で判断できない） 1=見送り
最後の行: seen=<読めた枠の数> new=<起こす数> tool=<名前> ...
標準ライブラリのみ。60秒以内（ai-usage は40秒で打ち切る）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

AI_USAGE = Path.home() / ".local" / "bin" / "ai-usage"
TIMEOUT_SEC = 40


class Unreadable(Exception):
    pass


def read_ai_usage(tool: str, usage_json: str | None, ai_usage: Path) -> dict:
    """{used_percent, resets_at_ts, age_min} を返す。読めない時は Unreadable。"""
    try:
        if usage_json:
            data = json.loads(Path(usage_json).read_text(encoding="utf-8"))
        else:
            r = subprocess.run([str(ai_usage), "--json"], capture_output=True, text=True, timeout=TIMEOUT_SEC)
            if r.returncode != 0:
                raise Unreadable("ai_usage_rc")
            data = json.loads(r.stdout)
    except Unreadable:
        raise
    except Exception as e:  # noqa: BLE001  読めない＝起こす
        raise Unreadable(f"ai_usage_{type(e).__name__}") from e
    sec = data.get(tool) if isinstance(data, dict) else None
    if not isinstance(sec, dict):
        raise Unreadable(f"{tool}_missing")
    if sec.get("error"):
        raise Unreadable(f"{tool}_error")
    w = sec.get("weekly")
    if not isinstance(w, dict) or not isinstance(w.get("used_percent"), (int, float)):
        raise Unreadable(f"{tool}_weekly_missing")
    return {"used_percent": float(w["used_percent"]),
            "resets_at_ts": float(w["resets_at_ts"]) if isinstance(w.get("resets_at_ts"), (int, float)) else None,
            "age_min": sec.get("age_min")}


def read_grok(grok_dir: str | None) -> dict:
    import grok_usage

    g = grok_usage.read_app_cache(Path(grok_dir)) if grok_dir else grok_usage.read_app_cache()
    if g is None:
        raise Unreadable("grok_cache")
    return {"used_percent": float(g["used_percent"]), "resets_at_ts": g.get("resets_at_ts"),
            "age_min": round((time.time() - g["read_at_ts"]) / 60) if g.get("read_at_ts") else None}


def judge(u: dict, now: float, within_hours: float | None, min_left: float | None,
          over_used: float | None) -> tuple[bool, list[str]]:
    """(起こすか, 出力に足す項目)。回復時刻が要るのに無い・過ぎた時は Unreadable。"""
    used = u["used_percent"]
    parts = [f"used={round(used, 1):g}", f"left={round(100 - used, 1):g}"]
    hit = True
    if within_hours is not None:
        rst = u.get("resets_at_ts")
        if rst is None:
            raise Unreadable("resets_at_missing")
        hours = (rst - now) / 3600
        if hours <= 0:
            raise Unreadable("resets_at_passed")  # 古い値。回復の時刻がずれた週は AI が見る
        parts.insert(0, f"hours_left={hours:.1f}")
        hit = hit and hours <= within_hours
    if min_left is not None:
        hit = hit and (100 - used) > min_left
    if over_used is not None:
        hit = hit and used > over_used
    if u.get("age_min") is not None:
        parts.append(f"age_min={u['age_min']}")
    return hit, parts


def run(tool: str, *, within_hours=None, min_left=None, over_used=None, usage_json=None,
        grok_dir=None, ai_usage: Path = AI_USAGE, now: float | None = None) -> tuple[str, int]:
    now = time.time() if now is None else now
    try:
        u = read_grok(grok_dir) if tool == "grok" else read_ai_usage(tool, usage_json, ai_usage)
        hit, parts = judge(u, now, within_hours, min_left, over_used)
    except Unreadable as e:
        return f"seen=0 new=0 tool={tool} error={e}", 0
    except Exception as e:  # noqa: BLE001
        return f"seen=0 new=0 tool={tool} error={type(e).__name__}", 0
    return f"seen=1 new={1 if hit else 0} tool={tool} " + " ".join(parts), 0 if hit else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="利用枠の声かけ定時の事前チェック")
    ap.add_argument("--tool", required=True, choices=("claude", "codex", "grok"))
    ap.add_argument("--within-hours", type=float, help="週枠の回復まで、この時間以内なら起こす")
    ap.add_argument("--min-left-pct", type=float, help="残りがこの%%より多い時だけ起こす")
    ap.add_argument("--over-used-pct", type=float, help="使用率がこの%%より多い時だけ起こす")
    ap.add_argument("--usage-json", help="ai-usage --json の代わりに読む JSON ファイル")
    ap.add_argument("--grok-dir", help="Grok Bot のキャッシュの場所（既定はアプリの場所）")
    a = ap.parse_args(argv)
    if a.within_hours is None and a.min_left_pct is None and a.over_used_pct is None:
        ap.error("線を1つ以上渡す（--within-hours / --min-left-pct / --over-used-pct）")
    line, code = run(a.tool, within_hours=a.within_hours, min_left=a.min_left_pct, over_used=a.over_used_pct,
                     usage_json=a.usage_json, grok_dir=a.grok_dir)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
