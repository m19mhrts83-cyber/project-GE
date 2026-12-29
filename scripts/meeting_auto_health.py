#!/usr/bin/env python3
"""会議の固定台本・plist・読み込み状態を読むだけで点検する（録音・送信はしない）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import subprocess

LABEL = "com.matsunoma.jarvis.meeting-auto"
RUNTIME_REL = ".local/share/jarvis/meeting"
SCRIPTS = ("meeting_auto_handoff.py", "meeting_hq_transcribe.py", "jarvis_speaker_id_poc.py")


def check(home: Path | None = None, runner=None) -> tuple[str, str]:
    home = home or Path.home()
    runner = runner or subprocess.run
    runtime = home / RUNTIME_REL
    absent = [name for name in SCRIPTS if not (runtime / "scripts" / name).is_file()]
    if absent:
        return "stale", "固定先の台本なし: " + ", ".join(absent)
    if not (home / ".venvs/speaker_id/bin/python").is_file():
        return "stale", "書き起こし用の Python なし"
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    try:
        data = plistlib.loads(plist.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return "stale", "plist がない・読めない"
    script = str(runtime / "scripts" / SCRIPTS[0])
    if (not isinstance(data, dict) or data.get("Label") != LABEL
            or data.get("ProgramArguments") != ["/usr/bin/python3", script]
            or data.get("WorkingDirectory") != str(runtime)):
        return "stale", "plist が固定先を指していない"
    try:
        result = runner(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
                        capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return "unknown", "launchd の読み込み状態を確認できない"
    if result.returncode:
        return "stale", "launchd に読み込まれていない"
    # plist だけ直して再読み込みを忘れた場合も拾う。
    if script not in result.stdout or f"working directory = {runtime}" not in result.stdout:
        return "stale", "launchd が古い実行先を読み込んでいる"
    return "ok", "固定台本・plist・launchd 読み込みを確認"


if __name__ == "__main__":
    status, why = check()
    print(json.dumps({"status": status, "why": why}, ensure_ascii=False))
    raise SystemExit(0 if status == "ok" else 1)
