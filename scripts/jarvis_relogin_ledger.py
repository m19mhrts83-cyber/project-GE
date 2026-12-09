#!/usr/bin/env python3
"""財務連携の再ログイン 台帳（アイテム321 P0）。

サイトごとの「自動で試した回数」と「止めたか」を持つ。
  - 1 サイト 1 日 2 回まで（既存の冷却 20 時間はそのまま残す。これは追加の上限）
  - 22:00〜7:00 は試さない
  - 止めたサイト（stop）は、人が clear_stop するまで試さない
  - 全体停止: 環境変数 JARVIS_RELOGIN_DISABLE=1

値（パスワード・コード）は持たない。置き場: <state>/relogin_ledger.json（非公開）。
読めない・壊れている台帳は「試してよい」にしない（安全側で止める）。
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from jarvis_relogin_audit import state_dir

JST = ZoneInfo("Asia/Tokyo")
DEFAULT_DAILY_LIMIT = 2
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 7
KEEP_DAYS = 14


@dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str = ""  # ok のときは空。stopped / global_off / night / daily_limit / ledger_unreadable


def ledger_path() -> Path:
    return state_dir() / "relogin_ledger.json"


def _lock_path() -> Path:
    return state_dir() / "relogin_ledger.lock"


@contextmanager
def _locked() -> Iterator[None]:
    _lock_path().parent.mkdir(parents=True, exist_ok=True)
    with _lock_path().open("a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


class LedgerUnreadable(RuntimeError):
    pass


def _load() -> dict[str, Any]:
    p = ledger_path()
    if not p.is_file():
        return {"sites": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise LedgerUnreadable("ledger_unreadable") from e
    if not isinstance(data, dict) or not isinstance(data.get("sites", {}), dict):
        raise LedgerUnreadable("ledger_unreadable")
    data.setdefault("sites", {})
    return data


def _save(data: dict[str, Any]) -> None:
    p = ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def _parse(at: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(at).replace("+0900", "+09:00"))
    except ValueError:
        return None


def _site(data: dict[str, Any], site: str) -> dict[str, Any]:
    row = data["sites"].setdefault(site, {})
    row.setdefault("attempts", [])
    return row


def is_night(now: datetime) -> bool:
    h = now.astimezone(JST).hour
    return h >= NIGHT_START_HOUR or h < NIGHT_END_HOUR


def check(
    site: str,
    *,
    now: datetime | None = None,
    daily_limit: int = DEFAULT_DAILY_LIMIT,
    enforce_night: bool = True,
) -> Decision:
    """いま試してよいか。読めない台帳は不可。"""
    now = (now or datetime.now(JST)).astimezone(JST)
    if os.environ.get("JARVIS_RELOGIN_DISABLE", "").strip() in ("1", "true", "yes"):
        return Decision(False, "global_off")
    if enforce_night and is_night(now):
        return Decision(False, "night")
    try:
        with _locked():
            data = _load()
    except LedgerUnreadable:
        return Decision(False, "ledger_unreadable")
    row = data["sites"].get(site) or {}
    if row.get("stopped"):
        return Decision(False, "stopped")
    today = now.date()
    n = 0
    for a in row.get("attempts") or []:
        dt = _parse(a.get("at", ""))
        if dt and dt.astimezone(JST).date() == today:
            n += 1
    if n >= max(0, daily_limit):
        return Decision(False, "daily_limit")
    return Decision(True)


def attempts_today(site: str, *, now: datetime | None = None) -> int:
    now = (now or datetime.now(JST)).astimezone(JST)
    try:
        with _locked():
            data = _load()
    except LedgerUnreadable:
        return 0
    n = 0
    for a in (data["sites"].get(site) or {}).get("attempts") or []:
        dt = _parse(a.get("at", ""))
        if dt and dt.astimezone(JST).date() == now.date():
            n += 1
    return n


def record_attempt(
    site: str, result: str, *, run_id: str = "", now: datetime | None = None
) -> int:
    """試行を 1 回数えて、その日の通算回数を返す。値は受け取らない。"""
    now = (now or datetime.now(JST)).astimezone(JST)
    with _locked():
        try:
            data = _load()
        except LedgerUnreadable:
            data = {"sites": {}}  # 壊れた台帳は作り直す（check は不可を返し続けていた）
        row = _site(data, site)
        cutoff = now - timedelta(days=KEEP_DAYS)
        row["attempts"] = [
            a
            for a in row["attempts"]
            if (_parse(a.get("at", "")) or now).astimezone(JST) >= cutoff
        ]
        row["attempts"].append(
            {
                "at": now.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "result": str(result)[:40],
                "run_id": str(run_id)[:60],
            }
        )
        _save(data)
        return sum(
            1
            for a in row["attempts"]
            if (_parse(a.get("at", "")) or now).astimezone(JST).date() == now.date()
        )


def stop(site: str, reason: str, *, run_id: str = "", now: datetime | None = None) -> None:
    """そのサイトの自動を止める。解除は clear_stop（人の選択か、直った証拠がある時だけ）。"""
    now = (now or datetime.now(JST)).astimezone(JST)
    with _locked():
        try:
            data = _load()
        except LedgerUnreadable:
            data = {"sites": {}}
        row = _site(data, site)
        row["stopped"] = {
            "at": now.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "reason": str(reason)[:40],
            "run_id": str(run_id)[:60],
        }
        _save(data)


def clear_stop(site: str) -> bool:
    with _locked():
        data = _load()
        row = data["sites"].get(site)
        if not row or not row.get("stopped"):
            return False
        row["stopped"] = None
        _save(data)
        return True
