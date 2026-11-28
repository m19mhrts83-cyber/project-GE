#!/usr/bin/env python3
"""ホーク（Grok）専用 Slack アプリのメンション受付リスナー（Socket Mode・常駐）。

app_mention を受けたら ①👀 ②JSONL キューに積む ③スレッドに受付返信を1回だけ。
キューからホークへ渡す口は `hand_off_to_hawk()` 1つ（未決のため今は積むだけ）。

トークン（キーチェーン）が無ければ分かる1行を出して止まる。値は出さない。
キュー: ~/Library/Logs/hawk_slack/queue.jsonl（HAWK_SLACK_LOG_DIR で変更可）

  ~/selenium_env/venv/bin/python scripts/hawk_slack_listener.py          # 常駐
  ~/selenium_env/venv/bin/python scripts/hawk_slack_listener.py --check  # トークン確認だけ
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hawk_slack_lib as hawk  # noqa: E402

# 受け付ける送信者（Slack ユーザーID。ID は秘密ではない）
ALLOWED_SENDERS: dict[str, str] = {
    "U0C7X79N4P7": "松野さん",
    "U0CM0MLFBGT": "番頭さん",
    "U0CLH5AARJT": "大佐",
    "U0CL28WBAA2": "隊長",
    "U0CKVN9L2BC": "隊長",
    "U0CLCPC7XU7": "隊長",
    "U0CL1QRK0SV": "隊長",
}
ACK_TEXT = "受け付けました。ホークが次に起きた時に答えます"
# ボット同士の応酬の歯止め: 同じスレッドで bot 送信者から積むのは最大この件数
BOT_THREAD_CAP = 3
SEEN_MAX = 2000


def log_dir() -> Path:
    return Path(os.environ.get("HAWK_SLACK_LOG_DIR") or (Path.home() / "Library" / "Logs" / "hawk_slack"))


def queue_path() -> Path:
    return log_dir() / "queue.jsonl"


def read_queue() -> list[dict[str, Any]]:
    p = queue_path()
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def enqueue(entry: dict[str, Any]) -> None:
    p = queue_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def hand_off_to_hawk(entry: dict[str, Any]) -> None:
    """キューからホークへ渡す口（未決: Drive 受け箱に MD か、Grok を外から起こすか）。

    今は何もしない（キューに積むだけ）。決まったらここだけ差し替える。
    """
    return None


def should_handle(event: dict[str, Any], own_user_id: str, queue: list[dict[str, Any]]) -> tuple[bool, str]:
    """受け付けるか。(可否, 理由)。"""
    user = event.get("user") or ""
    if event.get("bot_id") and not user:
        return False, "bot_id のみ（送信者不明）"
    if user and user == own_user_id:
        return False, "自分の投稿"
    if user not in ALLOWED_SENDERS:
        return False, "許可外の送信者"
    ts = event.get("ts")
    if any(q.get("ts") == ts and q.get("channel") == event.get("channel") for q in queue):
        return False, "処理済み（再配信）"
    if event.get("bot_id"):
        thread = event.get("thread_ts") or ts
        n = sum(1 for q in queue if q.get("thread_ts") == thread and q.get("from_bot"))
        if n >= BOT_THREAD_CAP:
            return False, f"ボット応酬の歯止め（同スレッド {BOT_THREAD_CAP} 件）"
    return True, "ok"


def handle_mention(event: dict[str, Any], client: Any, own_user_id: str) -> str:
    """app_mention 1件を処理する。戻りは結果ラベル（ログ・テスト用）。"""
    queue = read_queue()
    ok, why = should_handle(event, own_user_id, queue)
    if not ok:
        hawk.log(f"無視: {why} (user={event.get('user')})")
        return f"ignored:{why}"
    channel, ts = event["channel"], event["ts"]
    thread_ts = event.get("thread_ts") or ts
    try:
        client.reactions_add(channel=channel, timestamp=ts, name="eyes")
    except Exception as e:  # 失敗しても積む（already_reacted 等）
        hawk.log(f"👀 失敗: {type(e).__name__}")
    entry = {
        "received_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "channel": channel,
        "ts": ts,
        "thread_ts": thread_ts,
        "user": event.get("user"),
        "sender": ALLOWED_SENDERS.get(event.get("user") or "", ""),
        "from_bot": bool(event.get("bot_id")),
        "text": event.get("text") or "",
    }
    first_in_thread = not any(q.get("thread_ts") == thread_ts for q in queue)
    enqueue(entry)
    if first_in_thread:
        try:
            client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=ACK_TEXT)
        except Exception as e:
            hawk.log(f"受付返信 失敗: {type(e).__name__}")
    hand_off_to_hawk(entry)
    return "queued"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="トークンの有無だけ確認して終わる")
    args = ap.parse_args()

    bot, app = hawk.get_bot_token(), hawk.get_app_token()
    missing = [n for n, v in (("slack-hawk-bot-token", bot), ("slack-hawk-app-token", app)) if not v]
    if missing:
        print(f"[hawk-slack] トークンが無いので起動しません（キーチェーンに未登録: {', '.join(missing)}）", file=sys.stderr)
        return 2
    if args.check:
        print("[hawk-slack] トークン2本あり（値は表示しません）")
        return 0
    try:
        from slack_bolt import App
        from slack_bolt.adapter.socket_mode import SocketModeHandler
    except ImportError:
        print("[hawk-slack] slack_bolt が入っていません（pip install slack_bolt）", file=sys.stderr)
        return 3

    app_ = App(token=bot)
    own_id = app_.client.auth_test().get("user_id", "")

    @app_.event("app_mention")
    def on_mention(event, client):  # noqa: ANN001
        handle_mention(event, client, own_id)

    @app_.event("message")
    def on_message(event):  # noqa: ANN001
        return None  # message.* は購読するが処理しない（app_mention のみ）

    hawk.log(f"起動 own={own_id} queue={queue_path()}")
    SocketModeHandler(app_, app).start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
