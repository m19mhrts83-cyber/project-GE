#!/usr/bin/env python3
"""正常のため投稿しなかった報告の控え（2026-12-11 松野さん「報告を減らす枠組み」）。

Slack には異常だけを出す。止めた本文は .jarvis_state/quiet_reports.jsonl に1行ずつ残し、
夜のまとめ・🔴見張りが読めるようにする（非公開・gitignore 済み。JARVIS_STATE_DIR があればそちら）。
本文には実額が混じり得るので、標準出力（公開される Actions のログ）には出さない。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
FILE_NAME = "quiet_reports.jsonl"


def path() -> Path:
    base = (os.environ.get("JARVIS_STATE_DIR") or "").strip()
    return (Path(base).expanduser() if base else REPO / ".jarvis_state") / FILE_NAME


def record(source: str, text: str) -> bool:
    """控えを追記する。失敗しても本線は止めない（False を返すだけ）。"""
    row = {"at": datetime.now(JST).isoformat(timespec="seconds"), "source": source, "text": text}
    try:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"⚠️ 控えを保存できません（{source}）: {type(e).__name__}")
        return False
    print(f"# 正常のため投稿しない（{source}）→ .jarvis_state/{FILE_NAME}")
    return True
