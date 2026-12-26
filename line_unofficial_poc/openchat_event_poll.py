"""常駐監視の取りこぼし対策: PUSH の合図を待たず、前回の続きの Square イベントを読む。

PUSH の合図が届かないままイベントがサーバーに溜まることがある（2026-12-27 に確認）。
続きの位置（syncToken）はファイルに残し、再起動をまたいで引き継ぐ。
CHRLINE に依存しないのでテストできる。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

# 29=通知メッセージ、54=専用スレッド（本文を持つ種類だけ）
MESSAGE_EVENT_TYPES = (29, 54)
MAX_PAGES = 5


def load_token(path: Path) -> str:
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return token if token.isdigit() else ""


def save_token(path: Path, token: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(token, encoding="utf-8")
    tmp.replace(path)


def poll_once(
    cl: Any,
    token_path: Path,
    subscription_id: int,
    handle: Callable[[Any, int], None],
) -> int:
    """続きのイベントを読んで handle に渡し、位置を進める。戻り値は渡した件数。

    位置が無い初回は、過去分を流し込まず現在の位置だけを記録する。
    handle が例外を出したら位置を進めない（次回やり直す。重複は呼び出し側で除く）。
    """
    token = load_token(token_path)
    continuation = None
    handled = 0
    for _ in range(MAX_PAGES):
        resp = cl.fetchMyEvents(
            subscription_id, token or None, continuationToken=continuation, limit=100
        )
        next_token = cl.checkAndGetValue(resp, "syncToken", 3)
        if token:
            for event in cl.checkAndGetValue(resp, "events", 2) or []:
                event_type = cl.checkAndGetValue(event, "type", 3)
                if event_type in MESSAGE_EVENT_TYPES:
                    handle(event, event_type)
                    handled += 1
        continuation = cl.checkAndGetValue(resp, "continuationToken", 4) if token else None
        if not continuation:
            break
    # ページが残った場合も、この応答の位置まで進める（残りはバッチ取り込みが拾う）
    if isinstance(next_token, str) and next_token.isdigit():
        save_token(token_path, next_token)
    return handled
