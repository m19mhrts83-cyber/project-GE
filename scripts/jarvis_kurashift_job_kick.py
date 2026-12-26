#!/usr/bin/env python3
"""KURASHIFT job watch を即ドレイン（SIGUSR1）。

何をする:
  常駐の job watch（scripts/jarvis_kurashift_job_watch.py）が生きていれば SIGUSR1 を送り、
  キューのポーリングを待たずにすぐ起こす。watch が死んでいれば
  worker（scripts/jarvis_kurashift_job_worker.py --once）を直接1回だけ動かす。

入力:
  <リポ>/.jarvis_state/kurashift_job_watch.pid（watch が書くロック。中身は pid の数字）
  引数は --dry-run だけ（無しでも従来どおり動く）。

出力:
  標準出力に「# kicked watch pid=… SIGUSR1」「# watch not running → worker --once」など1行ずつ。
  終了コード: watch を起こせたら 0。worker を動かした時は worker の終了コード。
  --dry-run は何も送らず・動かさず、判断の材料（pid・生死・使う Python）を表示して 0。

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  KURASHIFT_JOB_WORKER_PYTHON（任意）worker を動かす Python。watch と同じ設定を使う。
      無ければ $HOME/selenium_env/venv/bin/python（従来どおり）、それも無ければこの Python。
  秘密（Supabase の鍵など）はこのスクリプトでは読まない。worker には環境変数をそのまま渡す。

画面:
  このスクリプトはブラウザ・Selenium・画面を使わない（シグナル送信と子プロセスだけ）。
  画面を使うジョブがあるのは worker の側で、worker の KURASHIFT_FORM_FILL_MODE=headless は
  環境変数としてそのまま worker に届く。ssh や launchd からも同じに動く。

実行例:
  cd <リポ>
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_job_kick.py
  python3 scripts/jarvis_kurashift_job_kick.py --dry-run   # 送らず・動かさず、状態だけ表示
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

REPO = Path(__file__).resolve().parents[1]
PID_PATH = REPO / ".jarvis_state" / "kurashift_job_watch.pid"
WORKER = REPO / "scripts" / "jarvis_kurashift_job_worker.py"
# worker を動かす Python: KURASHIFT_JOB_WORKER_PYTHON → $HOME/selenium_env/venv/bin/python → この Python
# （jarvis_kurashift_job_watch.py と同じ決まり）
WORKER_PYTHON_ENV = "KURASHIFT_JOB_WORKER_PYTHON"
WORKER_PYTHON_REL_DEFAULT = Path("selenium_env/venv/bin/python")


def resolve_worker_python(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> str:
    """worker 用の Python。指定（または従来の置き場）が在ればそれ、無ければ今の Python。"""
    env = os.environ if env is None else env
    val = (env.get(WORKER_PYTHON_ENV) or "").strip()
    cand = Path(val).expanduser() if val else (home or Path.home()) / WORKER_PYTHON_REL_DEFAULT
    return str(cand if cand.exists() else sys.executable)


def read_pid(path: Path = PID_PATH) -> int:
    """pid ファイルの数字。無い・空・数字でない時は 0。"""
    if not path.is_file():
        return 0
    try:
        return int(path.read_text(encoding="utf-8").strip() or "0")
    except (ValueError, OSError):
        return 0


def is_alive(pid: int, kill: Callable[[int, int], None] = os.kill) -> bool:
    """signal 0 で生死だけ確かめる（何も送らない）。"""
    if pid <= 0:
        return False
    try:
        kill(pid, 0)
        return True
    except OSError:
        return False


def kick(
    pid_path: Path = PID_PATH,
    *,
    kill: Callable[[int, int], None] = os.kill,
    call: Callable[..., int] = subprocess.call,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    pid = read_pid(pid_path)
    if pid:
        try:
            kill(pid, 0)
            kill(pid, signal.SIGUSR1)
            print(f"# kicked watch pid={pid} SIGUSR1")
            return 0
        except OSError as e:
            print(f"# watch pid={pid} not alive: {e}")
    py = resolve_worker_python(env)
    print("# watch not running → worker --once")
    return call([py, str(WORKER), "--once"], cwd=str(REPO))


def describe(
    pid_path: Path = PID_PATH,
    *,
    kill: Callable[[int, int], None] = os.kill,
    env: Optional[Mapping[str, str]] = None,
) -> list[str]:
    """--dry-run 用。何も送らず・動かさず、判断の材料だけ。"""
    pid = read_pid(pid_path)
    alive = is_alive(pid, kill)
    action = f"SIGUSR1 を pid={pid} へ送る" if alive else "worker --once を動かす"
    return [
        f"# pid file: {pid_path}",
        f"# watch pid: {pid or 'なし'}（{'生きている' if alive else '動いていない'}）",
        f"# worker python: {resolve_worker_python(env)}",
        f"# worker: {WORKER}",
        f"# 本番なら: {action}",
    ]


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="KURASHIFT job watch を即ドレイン（SIGUSR1）")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="シグナルを送らず worker も動かさず、pid・生死・使う Python だけ表示",
    )
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.dry_run:
        for line in describe(PID_PATH):
            print(line)
        return 0
    return kick(PID_PATH)


if __name__ == "__main__":
    raise SystemExit(main())
