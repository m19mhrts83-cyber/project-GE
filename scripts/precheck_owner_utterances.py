#!/usr/bin/env python3
"""Orca 定時「松野さんの発言から判断を拾う（毎朝6:50）」の事前チェック。

前日分の発言を collect --print（ファイルに書かない）で数える。
終了コード: 0=AIを起こす（1件以上／呼び出し失敗） 1=見送り（0件）
最後の行: seen=<件数> new=<件数>。AIを呼ばない・何も書かない。
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path.home() / "git-repos"
PY = Path.home() / "selenium_env/venv/bin/python"


def main():
    try:
        r = subprocess.run([str(PY), "scripts/jarvis_owner_utterances_collect.py", "--print"],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError("rc")
        out = r.stdout
        n = len(json.loads(out[out.index("{"):])["utterances"])
    except Exception:
        print("seen=0 new=0 error=collect")
        return 0
    print(f"seen={n} new={n}")
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main())
