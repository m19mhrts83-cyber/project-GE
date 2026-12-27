#!/usr/bin/env python3
"""Cursor の state.vscdb から古いチャット・Agent の履歴だけを消して小さくする。

何をする物か
------------
state.vscdb は Cursor の SQLite DB。容量のほとんどは設定ではなく、表 cursorDiskKV に入った
チャット・Agent の履歴。--keep-days（既定30日）より前から触っていないチャットを消し、VACUUM で縮める。

残る物:
- ItemTable（設定・画面の好み・MCP の参照など）は一切触らない
- --keep-days 以内に触ったチャットの本文（bubbleId）と見出し（composerData・composerHeaders）
- 日付が読めない composerData（安全側に倒して残す）

消える物（--apply の時だけ）:
- 古いチャットの bubbleId・composerData・composerHeaders と、見出しの無い bubbleId
- checkpointId 全部（新しいチャットの分も。巻き戻し用の控え。--no-purge-checkpoints で残せる）
- 差分表示などの付随キャッシュ全部（ANCILLARY_PATTERNS。新しいチャットの分も）
- agentKv 全部は --also-purge-agentkv を付けた時だけ（一番縮むが、チャットが Loading のままになることがある）

前提
----
- --apply の前に Cursor を完全に終了する（Mac は Cmd+Q）。動いている時・動いているか確かめられない時は
  何もせず終了コード 3。--dry-run は Cursor を開いたままでもよい。
- 空き容量: バックアップと VACUUM の作業用に、DB の大きさの2倍ほど。
- 標準ライブラリだけで動く（Python 3.9 以上・追加インストール不要）。ブラウザも画面操作も使わない。
- Cursor を開いたまま済ませるなら、コマンドパレットの「Developer: Delete Old Chats...」と
  「Developer: GC Agent KV Blobs」を先に試す。

使い方
------
  python3 scripts/jarvis_cursor_state_vscdb_prune.py --dry-run                # 消える件数と量を見るだけ
  python3 scripts/jarvis_cursor_state_vscdb_prune.py --apply --keep-days 30   # バックアップを取ってから消す

--dry-run と --apply を両方付けると --dry-run が優先。どちらも無ければ何もせず終了コード 2。

DB の場所（上から順に使う）:
1. --db <パス>
2. 環境変数 JARVIS_CURSOR_STATE_DB
3. ~/Library/Application Support/Cursor/User/globalStorage/state.vscdb（Mac の既定。他の OS は 1 か 2 で渡す）

戻し方
------
--apply は消す前に、DB と同じフォルダへ <DB名>.jarvis-prune-backup.<日時> を必ず作る（-wal があればそれも）。
戻す時は Cursor を終了し、次の順で行う。
1. 今の state.vscdb-wal と state.vscdb-shm があれば消す
2. バックアップを state.vscdb へ上書きコピーする
3. バックアップに -wal が付いた物もあれば、state.vscdb-wal へコピーする
バックアップは自動では消えない。Cursor の動きを確かめてから手で消す（消すまで空き容量は増えない）。

終了コード: 0=済み／1=DB が無い／2=引数の誤り／3=Cursor が動いている・確かめられない

テスト: python3 -m unittest scripts/tests/test_jarvis_cursor_state_vscdb_prune.py（一時フォルダの DB だけを使う）
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
DB_ENV = "JARVIS_CURSOR_STATE_DB"

# チャットに付随するキャッシュ。新しいチャットの分も消す
ANCILLARY_PATTERNS = (
    "codeBlockPartialInlineDiffFates:%",
    "ofsContent:%",
    "inlineDiff:%",
    "composerVirtualRowHeights:%",
    "patch-graph:%",
)


def default_db() -> Path:
    """環境変数 JARVIS_CURSOR_STATE_DB → Mac の Cursor の既定の場所。"""
    raw = (os.environ.get(DB_ENV) or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "Library/Application Support/Cursor/User/globalStorage/state.vscdb"


def human(n: int) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def cursor_running() -> bool | None:
    """Cursor が動いているか。確かめられない時は None（呼び出し側は動いている扱いにする）。"""
    # Mac の pgrep は既定で自分の親プロセスを省く。Cursor の中のターミナルから実行しても見つかるよう -a を付ける
    try:
        rc = subprocess.run(
            ["pgrep", "-a", "-x", "Cursor|cursor"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
    except OSError:
        return None
    return {0: True, 1: False}.get(rc)


def composer_ts_ms(obj: dict) -> int | None:
    for k in ("lastUpdatedAt", "createdAt", "updatedAt"):
        v = obj.get(k)
        if isinstance(v, (int, float)) and v > 1e12:
            return int(v)
        if isinstance(v, (int, float)) and v > 1e9:
            return int(v * 1000)
    return None


def collect_keep_ids(con: sqlite3.Connection, keep_days: int) -> set[str]:
    cutoff_ms = int((datetime.now(JST) - timedelta(days=keep_days)).timestamp() * 1000)
    keep: set[str] = set()

    # composerHeaders (if present)
    try:
        for cid, created, updated in con.execute(
            "SELECT composerId, createdAt, lastUpdatedAt FROM composerHeaders"
        ):
            ts = updated or created
            if ts and int(ts) >= cutoff_ms:
                keep.add(str(cid))
    except sqlite3.Error:
        pass

    # composerData JSON
    for key, value in con.execute(
        "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%'"
    ):
        cid = key.split(":", 1)[1]
        try:
            if isinstance(value, bytes):
                text = value.decode("utf-8", errors="replace")
            else:
                text = str(value)
            obj = json.loads(text)
            ts = composer_ts_ms(obj) if isinstance(obj, dict) else None
            if ts is None or ts >= cutoff_ms:
                keep.add(cid)
        except Exception:
            # parse failure → keep (safer)
            keep.add(cid)
    return keep


def estimate(con: sqlite3.Connection, keep: set[str]) -> dict:
    stats = {
        "bubble_delete_rows": 0,
        "bubble_delete_bytes": 0,
        "composer_delete_rows": 0,
        "composer_delete_bytes": 0,
        "checkpoint_rows": 0,
        "checkpoint_bytes": 0,
        "agentkv_rows": 0,
        "agentkv_bytes": 0,
        "ancillary_rows": 0,
        "ancillary_bytes": 0,
        "keep_composers": len(keep),
    }
    for key, n in con.execute(
        "SELECT key, COALESCE(LENGTH(value), 0) FROM cursorDiskKV WHERE key LIKE 'bubbleId:%'"
    ):
        parts = key.split(":")
        cid = parts[1] if len(parts) >= 2 else ""
        if cid not in keep:
            stats["bubble_delete_rows"] += 1
            stats["bubble_delete_bytes"] += n
    for key, n in con.execute(
        "SELECT key, COALESCE(LENGTH(value), 0) FROM cursorDiskKV WHERE key LIKE 'composerData:%'"
    ):
        cid = key.split(":", 1)[1]
        if cid not in keep:
            stats["composer_delete_rows"] += 1
            stats["composer_delete_bytes"] += n
    for n, in con.execute(
        "SELECT COALESCE(LENGTH(value), 0) FROM cursorDiskKV WHERE key LIKE 'checkpointId:%'"
    ):
        stats["checkpoint_rows"] += 1
        stats["checkpoint_bytes"] += n
    for n, in con.execute(
        "SELECT COALESCE(LENGTH(value), 0) FROM cursorDiskKV WHERE key LIKE 'agentKv:%'"
    ):
        stats["agentkv_rows"] += 1
        stats["agentkv_bytes"] += n
    for pattern in ANCILLARY_PATTERNS:
        for n, in con.execute(
            "SELECT COALESCE(LENGTH(value), 0) FROM cursorDiskKV WHERE key LIKE ?", (pattern,)
        ):
            stats["ancillary_rows"] += 1
            stats["ancillary_bytes"] += n
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--db", type=Path, default=None, help=f"state.vscdb path (default: ${DB_ENV}, then the macOS location)"
    )
    ap.add_argument("--keep-days", type=int, default=30)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument(
        "--also-purge-agentkv",
        action="store_true",
        help="Also DELETE all agentKv:* (largest reclaim; chat UI may show Loading for purged chats)",
    )
    ap.add_argument(
        "--also-purge-checkpoints",
        action="store_true",
        default=True,
        help="DELETE checkpointId:* (default on)",
    )
    ap.add_argument("--no-purge-checkpoints", action="store_true")
    args = ap.parse_args(argv)
    if args.keep_days < 0:
        ap.error("--keep-days must be 0 or more")
    if args.no_purge_checkpoints:
        args.also_purge_checkpoints = False

    if not args.dry_run and not args.apply:
        print("Specify --dry-run or --apply", file=sys.stderr)
        return 2

    db: Path = args.db.expanduser() if args.db else default_db()
    if not db.is_file():
        print(f"DB not found: {db}", file=sys.stderr)
        return 1

    size_before = db.stat().st_size
    print(f"DB: {db}")
    print(f"Size before: {human(size_before)}")
    print(f"Keep chats touched within: {args.keep_days} days")

    if args.apply and not args.dry_run:
        running = cursor_running()
        if running is None:
            print("ERROR: could not check whether Cursor is running (pgrep failed).", file=sys.stderr)
            return 3
        if running:
            print(
                "ERROR: Cursor.app is running. Fully quit Cursor (Cmd+Q) before --apply.",
                file=sys.stderr,
            )
            return 3

    # Always open read-only first for plan
    con = sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True)
    keep = collect_keep_ids(con, args.keep_days)
    stats = estimate(con, keep)
    con.close()

    reclaim_est = (
        stats["bubble_delete_bytes"]
        + stats["composer_delete_bytes"]
        + stats["ancillary_bytes"]
        + (stats["checkpoint_bytes"] if args.also_purge_checkpoints else 0)
        + (stats["agentkv_bytes"] if args.also_purge_agentkv else 0)
    )
    print("--- plan ---")
    print(f"keep composers: {stats['keep_composers']}")
    print(
        f"delete bubbleId: {stats['bubble_delete_rows']:,} rows / {human(stats['bubble_delete_bytes'])}"
    )
    print(
        f"delete composerData: {stats['composer_delete_rows']:,} rows / {human(stats['composer_delete_bytes'])}"
    )
    if args.also_purge_checkpoints:
        print(
            f"delete checkpointId: {stats['checkpoint_rows']:,} rows / {human(stats['checkpoint_bytes'])}"
        )
    print(
        f"delete ancillary caches: {stats['ancillary_rows']:,} rows / {human(stats['ancillary_bytes'])}"
    )
    if args.also_purge_agentkv:
        print(
            f"delete agentKv: {stats['agentkv_rows']:,} rows / {human(stats['agentkv_bytes'])}"
        )
    else:
        print(
            f"agentKv left in place: {stats['agentkv_rows']:,} rows / {human(stats['agentkv_bytes'])} "
            "(run Cursor 'Developer: GC Agent KV Blobs' afterward, or re-run with --also-purge-agentkv)"
        )
    print(f"estimated value bytes removed: {human(reclaim_est)} (+ VACUUM returns free pages)")

    if args.dry_run:
        print("dry-run only; no changes")
        return 0

    # Backup beside DB
    stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
    backup = db.with_name(f"{db.name}.jarvis-prune-backup.{stamp}")
    print(f"Copying backup → {backup} (may take a few minutes)")
    shutil.copy2(db, backup)
    # also copy wal/shm if present so backup is consistent-ish when Cursor was quit
    for suf in ("-wal", "-shm"):
        p = Path(str(db) + suf)
        if p.exists():
            shutil.copy2(p, Path(str(backup) + suf))

    con = sqlite3.connect(str(db))
    con.execute("PRAGMA journal_mode=DELETE")
    con.execute("BEGIN IMMEDIATE")
    # Delete old bubbles
    # SQLite can't easily "NOT IN keep" for 30+ ids efficiently with LIKE; do per-composer or scan.
    cur = con.cursor()
    deleted_bubbles = 0
    deleted_composers = 0
    # materialize keys to delete
    bubble_keys = [
        k
        for (k,) in cur.execute("SELECT key FROM cursorDiskKV WHERE key LIKE 'bubbleId:%'")
        if (k.split(":")[1] if ":" in k else "") not in keep
    ]
    for i in range(0, len(bubble_keys), 500):
        chunk = bubble_keys[i : i + 500]
        cur.executemany("DELETE FROM cursorDiskKV WHERE key = ?", [(k,) for k in chunk])
        deleted_bubbles += len(chunk)

    composer_keys = [
        k
        for (k,) in cur.execute("SELECT key FROM cursorDiskKV WHERE key LIKE 'composerData:%'")
        if k.split(":", 1)[1] not in keep
    ]
    for i in range(0, len(composer_keys), 500):
        chunk = composer_keys[i : i + 500]
        cur.executemany("DELETE FROM cursorDiskKV WHERE key = ?", [(k,) for k in chunk])
        deleted_composers += len(chunk)

    # composerHeaders rows for old ids
    try:
        old_header_ids = [
            cid
            for (cid,) in cur.execute("SELECT composerId FROM composerHeaders")
            if str(cid) not in keep
        ]
        for i in range(0, len(old_header_ids), 500):
            chunk = old_header_ids[i : i + 500]
            cur.executemany("DELETE FROM composerHeaders WHERE composerId = ?", [(c,) for c in chunk])
    except sqlite3.Error:
        pass

    if args.also_purge_checkpoints:
        cur.execute("DELETE FROM cursorDiskKV WHERE key LIKE 'checkpointId:%'")
    if args.also_purge_agentkv:
        cur.execute("DELETE FROM cursorDiskKV WHERE key LIKE 'agentKv:%'")

    # ancillary caches tied to chats
    for pattern in ANCILLARY_PATTERNS:
        cur.execute("DELETE FROM cursorDiskKV WHERE key LIKE ?", (pattern,))

    con.commit()
    print(f"deleted bubbles={deleted_bubbles:,} composerData={deleted_composers:,}")
    print("VACUUM (compacting; can take several minutes)...")
    t0 = time.time()
    con.execute("VACUUM")
    con.close()
    print(f"VACUUM done in {time.time() - t0:.1f}s")

    size_after = db.stat().st_size
    print(f"Size after:  {human(size_after)}")
    print(f"Freed:       {human(size_before - size_after)}")
    print(f"Backup kept: {backup}")
    print("Done. You can reopen Cursor.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
