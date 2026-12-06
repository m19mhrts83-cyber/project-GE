#!/usr/bin/env python3
"""画像文字を AI（Claude Code・定額の枠内）に 1 回だけ読ませる既定の読み手。

  JARVIS_CAPTCHA_AI_CMD="python scripts/jarvis_captcha_ai_reader.py"   # 最後の引数が画像のパス
  → 標準出力に答え（英数字だけ）を 1 行。読めなければ何も出さず終了コード 1。

渡す物は画像 1 枚と固定の指示文だけ。作業は画像と同じ一時フォルダ（空）で行い、読み取りの道具だけ許可する
（編集・実行・ネット・MCP は許可しない）。口座名・URL・パスワードは渡さない。
従量課金の API は使わない（claude コマンドのログイン済みの定額枠）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROMPT = (
    "次のファイルは画像です。画像に写っている文字（英数字）だけを、記号や空白を除いて1行で答えてください。"
    "読めない場合は UNREADABLE とだけ答えてください。説明は書かないでください。ファイル: {path}"
)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        return 2
    img = Path(args[-1])
    if not img.is_file():
        return 2
    proc = subprocess.run(
        ["claude", "-p", PROMPT.format(path=img.name), "--allowedTools", "Read", "--model", "sonnet",
         "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"],
        capture_output=True, text=True, timeout=80, cwd=str(img.parent),
    )
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out or "UNREADABLE" in out.upper():
        return 1
    print(out.splitlines()[-1].strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
