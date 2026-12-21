#!/usr/bin/env python3
"""KURASHIFT job watch — KeepAlive 常駐。

何をする:
  Supabase の表 kurashift_jobs に積まれた queued のジョブを、Mac の worker
  （scripts/jarvis_kurashift_job_worker.py --limit 8）を子プロセスで起こして片付ける（ドレイン）。
  本線: 短いポーリング（既定 3秒）で queued をドレイン。
  加速: Supabase Realtime（async・INSERT）でキュー直後に起こす。
  手動キック: SIGUSR1 または scripts/jarvis_kurashift_job_kick.py
  起動／再接続時は即ドレイン。heartbeat を .jarvis_state に書く。
  この常駐自身は送信・削除をしない（ジョブの中身は worker が行う）。

入力:
  Supabase の kurashift_jobs（読むのは worker。ここは INSERT の知らせを受けるだけ）。

出力:
  <リポ>/.jarvis_state/kurashift_job_watch.json  心拍（最後のドレインの時刻・終了コード・末尾ログ）
  <リポ>/.jarvis_state/kurashift_job_watch.pid   二重起動よけのロック
  Supabase sync_meta の key=kurashift_job_watch に同じ心拍を upsert（鍵が無ければ飛ばす）
  標準出力: 「# drain start ...」など1行ずつ（launchd のログへ）

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密）
      環境変数から読むだけ。launchd/kurashift_job_worker_runner.sh が <リポ>/.env.jarvis_private を
      読み込んでから起動する。無ければ心拍の DB 書き込みと Realtime を飛ばし、ポーリングだけ続ける。
      値は表示しない。worker には環境変数をそのまま渡す。
  JARVIS_KURASHIFT_JOB_POLL_SEC（任意）ポーリング間隔の秒。既定 3。
  KURASHIFT_JOB_WORKER_PYTHON（任意）worker を動かす Python。無ければ
      $HOME/selenium_env/venv/bin/python（従来どおり）、それも無ければこの Python。

終了コード:
  0 SIGTERM／SIGINT で止まった（--dry-run は設定を表示しただけ）
  1 別の watch が動いている（「another watch running pid=…」を出して止まる）

画面:
  この常駐はブラウザ・Selenium・画面ロック解除を使わない（supabase と子プロセスだけ）。
  ssh や launchd からも同じに動く。画面を使うジョブがあるのは worker の側で、
  worker の KURASHIFT_FORM_FILL_MODE=headless は環境変数としてそのまま worker に届く。

起動例:
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_job_watch.py
  python3 scripts/jarvis_kurashift_job_watch.py --dry-run   # 設定・鍵の有無だけ表示（通信・ロックなし）
  （本番は launchd の KeepAlive。登録は launchd/install_kurashift_job_worker_launchd.sh）
"""
from __future__ import annotations

import atexit
import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Optional, Sequence

REPO = Path(__file__).resolve().parents[1]
# worker を動かす Python: KURASHIFT_JOB_WORKER_PYTHON → $HOME/selenium_env/venv/bin/python → この Python
WORKER_PYTHON_ENV = "KURASHIFT_JOB_WORKER_PYTHON"
WORKER_PYTHON_REL_DEFAULT = Path("selenium_env/venv/bin/python")
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
STATE_PATH = REPO / ".jarvis_state" / "kurashift_job_watch.json"
LOCK_PATH = REPO / ".jarvis_state" / "kurashift_job_watch.pid"
WORKER = REPO / "scripts" / "jarvis_kurashift_job_worker.py"
# Mac 操作時は「キューしたらすぐ」が欲しい。30s だと遅いので 3s。
POLL_SEC = int(os.environ.get("JARVIS_KURASHIFT_JOB_POLL_SEC") or "3")
DRAIN_LIMIT = 8
WAKE_NETWORK_WAIT_SEC = 4

_stop = False
_wake = threading.Event()
_drain_lock = threading.Lock()


def resolve_worker_python(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> str:
    """worker 用の Python。指定（または従来の置き場）が在ればそれ、無ければ今の Python。"""
    env = os.environ if env is None else env
    val = (env.get(WORKER_PYTHON_ENV) or "").strip()
    cand = Path(val).expanduser() if val else (home or Path.home()) / WORKER_PYTHON_REL_DEFAULT
    return str(cand if cand.exists() else sys.executable)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def write_heartbeat(**extra: object) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_heartbeat_at": now_iso(),
        "pid": os.getpid(),
        "mode": "keepalive_poll_plus_realtime",
        "poll_sec": POLL_SEC,
        **extra,
    }
    prev: dict = {}
    if STATE_PATH.is_file():
        try:
            prev = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    prev.update(payload)
    STATE_PATH.write_text(json.dumps(prev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        from supabase import create_client

        url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
        key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if url and key:
            sb = create_client(url, key)
            sb.table("sync_meta").upsert(
                {
                    "key": "kurashift_job_watch",
                    "value": json.dumps(prev, ensure_ascii=False),
                    "updated_at": now_iso(),
                }
            ).execute()
    except Exception as e:
        print(f"# heartbeat db skip: {type(e).__name__}: {e}", flush=True)


def acquire_lock() -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.is_file():
        try:
            old = int(LOCK_PATH.read_text(encoding="utf-8").strip() or "0")
        except ValueError:
            old = 0
        if old and old != os.getpid():
            try:
                os.kill(old, 0)
            except OSError:
                pass
            else:
                raise SystemExit(f"another watch running pid={old}")
    LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")


def release_lock() -> None:
    try:
        if LOCK_PATH.is_file() and LOCK_PATH.read_text(encoding="utf-8").strip() == str(
            os.getpid()
        ):
            LOCK_PATH.unlink()
    except OSError:
        pass


def drain_once(*, reason: str = "poll") -> int:
    """同時ドレインを1本にまとめる。"""
    if not _drain_lock.acquire(blocking=False):
        print(f"# drain skipped (busy) reason={reason}", flush=True)
        return -1
    try:
        print(f"# drain start reason={reason}", flush=True)
        py = resolve_worker_python()
        env = os.environ.copy()
        proc = subprocess.run(
            [py, str(WORKER), "--limit", str(DRAIN_LIMIT)],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=1900,
            env=env,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        for line in out.splitlines()[-20:]:
            print(line, flush=True)
        write_heartbeat(
            last_drain_at=now_iso(),
            last_drain_exit=proc.returncode,
            last_drain_reason=reason,
            last_drain_tail=out[-1500:],
        )
        return proc.returncode
    finally:
        _drain_lock.release()


def request_drain(reason: str) -> None:
    """メインループ／Realtime／SIGUSR1 から起こす。"""
    _wake.reason = reason  # type: ignore[attr-defined]
    _wake.set()


def realtime_thread_main() -> None:
    """async Realtime INSERT → 即ドレイン要求。失敗してもスレッド終了のみ。"""
    try:
        asyncio.run(_realtime_async())
    except Exception as e:
        print(f"# realtime thread end: {type(e).__name__}: {e}", flush=True)
        write_heartbeat(realtime=f"end:{type(e).__name__}")


async def _realtime_async() -> None:
    from supabase import create_async_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        write_heartbeat(realtime="skip:no_env")
        return

    sb = await create_async_client(url, key)
    ch = sb.channel("kurashift_jobs_watch")

    def _on_change(_payload: object) -> None:
        print("# realtime change → wake", flush=True)
        request_drain("realtime")

    # realtime-py: event は文字列 'INSERT' 等
    ch.on_postgres_changes(
        "INSERT",  # type: ignore[arg-type]
        callback=_on_change,
        schema="public",
        table="kurashift_jobs",
    )
    await ch.subscribe()
    write_heartbeat(realtime="subscribed")
    print("# realtime subscribed (accel)", flush=True)
    while not _stop:
        await asyncio.sleep(1)
    try:
        await sb.remove_channel(ch)
    except Exception:
        pass


def on_signal(signum: int, _frame: object) -> None:
    global _stop
    if signum in (signal.SIGTERM, signal.SIGINT):
        print(f"# signal {signum} stop", flush=True)
        _stop = True
        _wake.set()
    elif signum == signal.SIGUSR1:
        print("# SIGUSR1 kick → wake", flush=True)
        request_drain("sigusr1")


def describe_config(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """--dry-run 用。パスと鍵の有無だけ（値は出さない）。"""
    env = os.environ if env is None else env
    keys = ", ".join(
        f"{k}={'あり' if (env.get(k) or '').strip() else 'なし'}" for k in SUPABASE_KEYS
    )
    return [
        f"# worker python: {resolve_worker_python(env)}",
        f"# worker: {WORKER}",
        f"# state: {STATE_PATH}",
        f"# lock: {LOCK_PATH}",
        f"# poll_sec: {POLL_SEC}",
        f"# supabase: {keys}",
    ]


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="KURASHIFT job watch（KeepAlive 常駐）")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="設定・鍵の有無だけ表示して終わる（通信・ロック・ドレインなし）",
    )
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    global _stop
    args = parse_args(argv)
    if args.dry_run:
        for line in describe_config():
            print(line, flush=True)
        return 0
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        signal.signal(signal.SIGUSR1, on_signal)
    except (ValueError, OSError):
        pass
    acquire_lock()
    atexit.register(release_lock)

    time.sleep(WAKE_NETWORK_WAIT_SEC)
    write_heartbeat(started_at=now_iso(), realtime="starting")
    print(
        f"# kurashift job watch start pid={os.getpid()} poll={POLL_SEC}s",
        flush=True,
    )
    drain_once(reason="startup")

    rt = threading.Thread(target=realtime_thread_main, name="realtime", daemon=True)
    rt.start()

    next_poll = time.time() + POLL_SEC
    while not _stop:
        # ポーリング or Realtime/SIGUSR1 のどちらかで起こす
        timeout = max(0.2, next_poll - time.time())
        woke = _wake.wait(timeout=timeout)
        reason = "poll"
        if woke:
            reason = getattr(_wake, "reason", "wake")
            _wake.clear()
        elif time.time() < next_poll:
            continue
        drain_once(reason=reason)
        write_heartbeat()
        next_poll = time.time() + POLL_SEC
    release_lock()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
