#!/usr/bin/env python3
"""定時「物件の詳しい調査（/deals の依頼・9:30/16:30）」の事前チェック（アイテム589）。

依頼の一覧（scripts/loopware_deal_requests.py list・読むだけ）を見て、待っている依頼がある時だけ AI を起こす。
一覧が読めない時は「依頼なし」と分け、起こしたうえで、定時の見張りに error を残す。

終了コード: 0=AI を起こす（依頼あり／読めない） 1=見送り（読めて、依頼が0件）
最後の行: seen=<見た依頼の件数。済みも含む・最大50> new=<待っている依頼の件数。読めない時は1> [error=<理由>]
  error: timeout=時間切れ／list=一覧の取得が失敗（接続・鍵など）／shape=出力の形が違う／それ以外は例外の名前

--beat-job <定時ID> を付けると、読めない時だけ書き込み口（jarvis_heartbeat.py）に error を1行残す。
  見張りは「起きた回」を正常に数えるので、起こすだけでは画面が 🟢 のままになるため。
  付けなければ何も書かない（手で確かめる時）。
AI を呼ばない・外へ送らない・依頼の表は書き換えない。標準ライブラリのみ。60秒以内（一覧25秒＋心拍30秒で打ち切る）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

# 差し替え: supabase の入った Python
VENV_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
LIST_TOTAL_SEC = 25
BEAT_SEC = 30


class Unreadable(Exception):
    """一覧が読めない。引数は短い理由（秘密・物件名を入れない）。"""


def list_requests(status: str, timeout: float) -> list[dict[str, Any]]:
    """deep_research の依頼の一覧。status が空なら全部。読めなければ Unreadable。"""
    try:
        r = subprocess.run([str(VENV_PY), str(REPO / "scripts" / "loopware_deal_requests.py"),
                            "list", "--kind", "deep_research", "--status", status],
                           cwd=str(REPO), capture_output=True, text=True, timeout=max(timeout, 1))
    except subprocess.TimeoutExpired:
        raise Unreadable("timeout") from None
    if r.returncode != 0:
        raise Unreadable("list")
    try:
        rows = json.loads(r.stdout)
    except ValueError:
        raise Unreadable("shape") from None
    if not isinstance(rows, list) or not all(isinstance(x, dict) and x.get("status") for x in rows):
        raise Unreadable("shape")
    return rows


def run(list_fn: Callable[[str, float], list[dict[str, Any]]] = list_requests) -> tuple[str, int, str | None]:
    """(最後の行, 終了コード, 読めない理由)。"""
    end = time.monotonic() + LIST_TOTAL_SEC
    try:
        # 一覧は古い順に50件までなので、待ちは全部の一覧から数えず、別に取る
        waiting = len(list_fn("requested", end - time.monotonic()))
        seen = max(waiting, len(list_fn("", end - time.monotonic())))
    except Exception as e:  # noqa: BLE001  読めない＝起こす
        why = str(e) if isinstance(e, Unreadable) else type(e).__name__
        return f"seen=0 new=1 error={why}", 0, why
    return f"seen={seen} new={waiting}", 0 if waiting else 1, None


def beat_error(job: str, why: str) -> None:
    """見張りに error を残す。表に届かなければ書き込み口が Mac の控えに残し、次の収集が拾う。"""
    try:
        subprocess.run([sys.executable, str(REPO / "scripts" / "jarvis_heartbeat.py"), "--job", job,
                        "--result", "error", "--note", f"事前チェック: 依頼の一覧が読めない（{why}）"],
                       capture_output=True, timeout=BEAT_SEC)
    except Exception as e:  # noqa: BLE001  書けなくても起こす
        print(f"heartbeat: 書けなかった（{type(e).__name__}）", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="物件の詳しい調査の事前チェック")
    ap.add_argument("--beat-job", help="読めない時に error を残す定時ID（例 orca:1234abcd）")
    a = ap.parse_args(argv)
    try:
        from jarvis_heartbeat import load_env

        load_env()  # JARVIS_SUPABASE_* だけ。無ければ一覧が失敗して「読めない」になる
        line, code, why = run()
    except Exception as e:  # noqa: BLE001  判定できない＝起こす（例外のままだと終了コード1＝見送りになる）
        why = type(e).__name__
        line, code = f"seen=0 new=1 error={why}", 0
    if why and a.beat_job:
        beat_error(a.beat_job, why)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
