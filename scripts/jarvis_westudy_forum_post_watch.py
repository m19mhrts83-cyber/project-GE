#!/usr/bin/env python3
"""Glucon WeStudy 投稿 watch — KeepAlive 常駐。

Dashboard「e-STUDYに投稿」で status=queued になったら、Realtime UPDATE で即ドレインする
（2時間待ち／手動 worker 不要）。ポーリングは保険:
- Realtime 購読中は 30 秒ごと（JARVIS_WESTUDY_FORUM_FALLBACK_POLL_SEC）
- Realtime が落ちている間だけ 3 秒ごと（JARVIS_WESTUDY_FORUM_POLL_SEC）
- Supabase が失敗（402 制限・オフライン等）している間は 2 倍ずつ最大 300 秒まで間を空ける
- sync_meta への heartbeat 書き込みは 300 秒に1回（ローカル state は毎回）
（2026-11-07 314: 3 秒×3 リクエストを 402 中も打ち続け egress を押し上げていたため）

使い方
------
起動（本番は launchd/westudy_forum_post_runner.sh が KeepAlive で起動する。
手で動かすと queued の下書きが実際に投稿されるので注意）:

  cd <リポ> && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_westudy_forum_post_watch.py

入力:
- 環境変数 JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密。runner が
  .env.jarvis_private を source して渡す。このスクリプトは値を表示しない）。無ければ idle。
- Supabase の glucon_report_drafts（status=queued の件数）と sync_meta の kick
  （key=westudy_forum_post_kick）。Realtime で glucon_report_drafts の INSERT/UPDATE を購読。
- SIGUSR1 で即ドレイン、SIGTERM / SIGINT で停止。

出力:
- queued があれば scripts/jarvis_westudy_forum_post_worker.py --i-confirm-post --limit N を
  子プロセスで起動（投稿そのものは worker が Playwright で行う）。
- ローカル state: <状態フォルダ>/westudy_forum_post_watch.json（heartbeat）と .pid（二重起動防止）
- Supabase sync_meta の key=westudy_forum_post_watch に heartbeat を upsert。
- 標準出力に「# ...」形式のログ（worker の出力末尾 30 行も転記）。

設定（すべて環境変数・省略可。見本は config/jarvis_westudy_forum_post_watch.example.env）:
- JARVIS_WESTUDY_FORUM_PYTHON  worker を動かす Python（既定: JARVIS_PYTHON →
  $HOME/selenium_env/venv/bin/python → それも無ければ今の Python）
- JARVIS_WESTUDY_FORUM_STATE_DIR  state と pid の置き場（既定: <リポ>/.jarvis_state）
- JARVIS_WESTUDY_FORUM_POLL_SEC（既定 3）/ JARVIS_WESTUDY_FORUM_FALLBACK_POLL_SEC（既定 30）
- JARVIS_WESTUDY_FORUM_MAX_BACKOFF_SEC（既定 300）  失敗時の最大間隔
- JARVIS_WESTUDY_FORUM_HEARTBEAT_DB_SEC（既定 300）  sync_meta へ書く間隔
- JARVIS_WESTUDY_FORUM_DRAIN_LIMIT（既定 5）  1回に worker が処理する上限
- JARVIS_WESTUDY_FORUM_DRAIN_TIMEOUT_SEC（既定 1900）  worker の打ち切り秒
- JARVIS_WESTUDY_FORUM_WAKE_WAIT_SEC（既定 4）  起動直後にネットワークを待つ秒

画面（headless）:
- このスクリプト自体はブラウザを使わない。worker は Playwright（Selenium ではない）で、
  --show を渡さない限り headless。watch は --show を渡さないので画面なしで動く。
- WeStudy へのログインは worker が WESTUDY_USER / WESTUDY_PASS（秘密の .env）で毎回行う。
  キーチェーン・画面ロック解除・ブラウザのプロファイルには頼らない。ログイン画面が変わる・
  追加認証が出ると worker が失敗する（watch は終了コードを heartbeat に残して動き続ける）。
  その時は worker を --dry-run --show で手元確認する。

依存: Python 3.9+、supabase（create_client / create_async_client）。worker 側に playwright。
テスト: python -m unittest scripts/tests/test_jarvis_westudy_forum_post_watch.py（ネットに出ない）
"""
from __future__ import annotations

import atexit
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

REPO = Path(__file__).resolve().parents[1]


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"# {name} が数字でないので既定 {default} を使います", flush=True)
        return default


def _default_python() -> Path:
    for name in ("JARVIS_WESTUDY_FORUM_PYTHON", "JARVIS_PYTHON"):
        raw = (os.environ.get(name) or "").strip()
        if raw:
            return Path(raw).expanduser()
    return Path.home() / "selenium_env" / "venv" / "bin" / "python"


def _state_dir() -> Path:
    raw = (os.environ.get("JARVIS_WESTUDY_FORUM_STATE_DIR") or "").strip()
    return Path(raw).expanduser() if raw else REPO / ".jarvis_state"


PY = _default_python()
STATE_PATH = _state_dir() / "westudy_forum_post_watch.json"
LOCK_PATH = _state_dir() / "westudy_forum_post_watch.pid"
WORKER = REPO / "scripts" / "jarvis_westudy_forum_post_worker.py"
POLL_SEC = _env_int("JARVIS_WESTUDY_FORUM_POLL_SEC", 3)
FALLBACK_POLL_SEC = _env_int("JARVIS_WESTUDY_FORUM_FALLBACK_POLL_SEC", 30)
MAX_BACKOFF_SEC = _env_int("JARVIS_WESTUDY_FORUM_MAX_BACKOFF_SEC", 300)
HEARTBEAT_DB_EVERY_SEC = _env_int("JARVIS_WESTUDY_FORUM_HEARTBEAT_DB_SEC", 300)
WAKE_NETWORK_WAIT_SEC = _env_int("JARVIS_WESTUDY_FORUM_WAKE_WAIT_SEC", 4)
DRAIN_LIMIT = _env_int("JARVIS_WESTUDY_FORUM_DRAIN_LIMIT", 5)
DRAIN_TIMEOUT_SEC = _env_int("JARVIS_WESTUDY_FORUM_DRAIN_TIMEOUT_SEC", 1900)
KICK_META_KEY = "westudy_forum_post_kick"

_stop = False
_wake = threading.Event()
_drain_lock = threading.Lock()
_last_kick_seen: str | None = None
_realtime_ok = False
_sb_fail_streak = 0
_last_db_heartbeat = 0.0
_sb_cached = None


def _note_sb(ok: bool) -> None:
    global _sb_fail_streak
    _sb_fail_streak = 0 if ok else _sb_fail_streak + 1


def next_poll_delay() -> float:
    """次のポーリングまでの秒数。Realtime 購読中は保険の間隔、失敗が続けば倍々で空ける。"""
    base = FALLBACK_POLL_SEC if _realtime_ok else POLL_SEC
    if _sb_fail_streak <= 0:
        return float(base)
    return float(min(MAX_BACKOFF_SEC, base * (2 ** min(_sb_fail_streak, 10))))


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sb_client():
    global _sb_cached
    if _sb_cached is not None:
        return _sb_cached
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    from supabase import create_client

    _sb_cached = create_client(url, key)
    return _sb_cached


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
    STATE_PATH.write_text(
        json.dumps(prev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    global _last_db_heartbeat
    if time.time() - _last_db_heartbeat < HEARTBEAT_DB_EVERY_SEC and not extra:
        return
    if _sb_fail_streak > 0 and not extra:
        return
    _last_db_heartbeat = time.time()
    try:
        sb = sb_client()
        if sb:
            sb.table("sync_meta").upsert(
                {
                    "key": "westudy_forum_post_watch",
                    "value": json.dumps(prev, ensure_ascii=False),
                    "updated_at": now_iso(),
                }
            ).execute()
    except Exception as e:
        print(f"# heartbeat db skip: {type(e).__name__}: {e}", flush=True)


def acquire_lock() -> None:
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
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


def queued_count() -> int:
    sb = sb_client()
    if not sb:
        return 0
    try:
        r = (
            sb.table("glucon_report_drafts")
            .select("id", count="exact")
            .eq("status", "queued")
            .limit(1)
            .execute()
        )
        _note_sb(True)
        if getattr(r, "count", None) is not None:
            return int(r.count or 0)
        return len(r.data or [])
    except Exception as e:
        _note_sb(False)
        print(f"# queued_count fail: {type(e).__name__}: {e}", flush=True)
        return 0


def kick_meta_changed() -> bool:
    """Dashboard が sync_meta に書いた kick を検知。"""
    global _last_kick_seen
    sb = sb_client()
    if not sb:
        return False
    try:
        r = (
            sb.table("sync_meta")
            .select("value,updated_at")
            .eq("key", KICK_META_KEY)
            .limit(1)
            .execute()
        )
        _note_sb(True)
        rows = r.data or []
        if not rows:
            return False
        row = rows[0] or {}
        stamp = str(row.get("updated_at") or row.get("value") or "")
        if not stamp:
            return False
        if _last_kick_seen is None:
            _last_kick_seen = stamp
            return False
        if stamp != _last_kick_seen:
            _last_kick_seen = stamp
            return True
    except Exception as e:
        _note_sb(False)
        print(f"# kick_meta skip: {type(e).__name__}: {e}", flush=True)
    return False


def drain_once(*, reason: str = "poll") -> int:
    if not _drain_lock.acquire(blocking=False):
        print(f"# drain skipped (busy) reason={reason}", flush=True)
        return -1
    try:
        n = queued_count()
        if n <= 0 and reason in ("poll", "realtime"):
            write_heartbeat(last_idle_at=now_iso(), queued=0)
            return 0
        print(f"# drain start reason={reason} queued={n}", flush=True)
        py = str(PY if PY.exists() else sys.executable)
        proc = subprocess.run(
            [py, str(WORKER), "--i-confirm-post", "--limit", str(DRAIN_LIMIT)],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=DRAIN_TIMEOUT_SEC,
            env=os.environ.copy(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        for line in out.splitlines()[-30:]:
            print(line, flush=True)
        write_heartbeat(
            last_drain_at=now_iso(),
            last_drain_exit=proc.returncode,
            last_drain_reason=reason,
            last_drain_queued=n,
            last_drain_tail=out[-1500:],
        )
        return proc.returncode
    finally:
        _drain_lock.release()


def request_drain(reason: str) -> None:
    _wake.reason = reason  # type: ignore[attr-defined]
    _wake.set()


def realtime_thread_main() -> None:
    global _realtime_ok
    try:
        asyncio.run(_realtime_async())
    except Exception as e:
        _realtime_ok = False
        print(f"# realtime thread end: {type(e).__name__}: {e}", flush=True)
        write_heartbeat(realtime=f"end:{type(e).__name__}")


async def _realtime_async() -> None:
    global _realtime_ok
    from supabase import create_async_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        write_heartbeat(realtime="skip:no_env")
        return

    sb = await create_async_client(url, key)
    ch = sb.channel("glucon_forum_post_watch")

    def _on_change(_payload: object) -> None:
        print("# realtime change → wake", flush=True)
        request_drain("realtime")

    ch.on_postgres_changes(
        "UPDATE",  # type: ignore[arg-type]
        callback=_on_change,
        schema="public",
        table="glucon_report_drafts",
    )
    ch.on_postgres_changes(
        "INSERT",  # type: ignore[arg-type]
        callback=_on_change,
        schema="public",
        table="glucon_report_drafts",
    )
    await ch.subscribe()
    _realtime_ok = True
    write_heartbeat(realtime="subscribed")
    print("# realtime subscribed (glucon_report_drafts)", flush=True)
    while not _stop:
        await asyncio.sleep(1)
    _realtime_ok = False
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


def main() -> int:
    global _stop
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
        f"# westudy forum post watch start pid={os.getpid()} poll={POLL_SEC}s",
        flush=True,
    )
    drain_once(reason="startup")

    rt = threading.Thread(target=realtime_thread_main, name="realtime", daemon=True)
    rt.start()

    next_poll = time.time() + next_poll_delay()
    while not _stop:
        timeout = max(0.2, next_poll - time.time())
        woke = _wake.wait(timeout=timeout)
        reason = "poll"
        if woke:
            reason = getattr(_wake, "reason", "wake")
            _wake.clear()
        elif time.time() < next_poll:
            continue
        else:
            if kick_meta_changed():
                reason = "kick_meta"
            elif queued_count() <= 0:
                write_heartbeat()
                next_poll = time.time() + next_poll_delay()
                continue
        drain_once(reason=reason)
        write_heartbeat()
        next_poll = time.time() + next_poll_delay()
    release_lock()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
