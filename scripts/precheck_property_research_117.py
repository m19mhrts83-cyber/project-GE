#!/usr/bin/env python3
"""定時「117 物件調査代行（火木土日 8:00）」の事前チェック（アイテム484）。AI を呼ばない・外へ送らない・何も書かない。

調べる候補が無い朝は AI を起こさない。候補の数え方は 117 本体（scripts/jarvis_property_research_117.py）の
工程04 step04_select をそのまま使う（同じ物を数える。prepare は担当権を取ったり回の記録を書くので呼ばない）:
  - 手入れの候補 ~/.jarvis_state/117/input/candidates.json（人や見回りから渡された候補）
  - KURASHIFT deals の未調査の新着（week_plan.yaml の candidate_source。読むだけ）
  - 調べ済み（seen.json）・重なり・問合せ代行の滞留分は除く。上限は daily_limit
加えて、前の回で取り込めずに残った物（pending_imports.json）があれば起こす（finish で取り込み直すため）。

起こす: 候補が1件以上／取り込み待ちが1件以上／候補の元を読めない（「候補なし」と扱わない）
見送り: 読めて、候補も取り込み待ちも0件

本体と同じ環境で動かす（.env.jarvis_private の Supabase 接続と selenium_env の Python）:
  cd ~/git-repos && set -a && . ./.env.jarvis_private && set +a && \\
    ~/selenium_env/venv/bin/python scripts/precheck_property_research_117.py
この台本自身は標準ライブラリだけ。本体のモジュールを読み込んで使う。

終了コード: 0=AI を起こす 1=見送り
最後の行: seen=<読んだ候補の数> new=<今回の候補の数> pending=<取り込み待ち> [error=...]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def run(mod=None) -> tuple[str, int]:
    try:
        if mod is None:
            import jarvis_property_research_117 as mod  # noqa: PLC0415
        plan = mod.load_plan()
        pending = mod.read_json(mod.state_dir() / "pending_imports.json", [])
        pending_n = len(pending) if isinstance(pending, list) else 0
        run_rec = {"run_id": "precheck", "mode": "apply", "stages": {}}  # 記録は書かない（手元の dict だけ）
        targets = mod.step04_select(run_rec, plan, None)
        n05 = run_rec["stages"].get("n05") or {}
    except BaseException as e:  # noqa: BLE001  SystemExit（担当表が読めない）も含めて起こす
        if isinstance(e, KeyboardInterrupt):
            raise
        return f"seen=0 new=0 pending=0 error=117_{type(e).__name__}", 0
    from_deals = n05.get("from_deals") or {}
    sk = n05.get("skipped") or {}
    seen = len(targets) + sum(int(v or 0) for v in sk.values()) + sum(
        int(v or 0) for v in (from_deals.get("skipped") or {}).values())
    line = f"seen={seen} new={len(targets)} pending={pending_n}"
    if n05.get("result") == "だめ":
        return line + " error=candidates_unreadable", 0
    return line, 0 if (targets or pending_n) else 1


def main() -> int:
    line, code = run()
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
