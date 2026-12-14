"""個人設定だけを環境変数か非公開 env から読む。値の実行・出力はしない。"""
from __future__ import annotations

import os
import shlex
from pathlib import Path


def personal_value(key: str) -> str:
    """明示した環境変数を優先し、未設定・空なら既存の非公開設定に戻る。"""
    if os.environ.get(key):
        return os.environ[key]
    repo = Path(__file__).resolve().parents[1]
    files = [repo / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"]
    if os.environ.get("JARVIS_ENV_FILE"):
        files.insert(0, Path(os.environ["JARVIS_ENV_FILE"]))
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            name, sep, raw = line.strip().removeprefix("export ").partition("=")
            if not sep or name.strip() != key:
                continue
            words = shlex.split(raw, comments=True)
            if len(words) == 1 and words[0]:
                return words[0]
    return ""
