#!/usr/bin/env python3
"""判断 DM を「Watch 用の番号の文」＋「iPhone 用のボタン」の 1 通で送る（2026-12-09・試行）。

Watch の通知はカードのボタンを押せないので、通知に出る先頭（カードの題と本文）に
【ボット・アイテムN】問い と「1 …」「2 …」を出す。iPhone ではボタンを押せば
/api/g/wa/… が記録し、ボットの定時（scripts/watch_ask_inbox.py）がアイテムへ届ける。
番号で返信した時は、今までどおり DM の返事でボットが起きる（watch-ask の「受ける」）。

使い方（ボットのチャットから。orca slack post はそのボットの Slack アプリで送る）:
  python3 scripts/watch_ask_post.py --bot-id 001 --bot-name 大佐 --item 392 \
      --question "問い" --option "選択A" --option "選択B" --recommend 1
  試し: --item test（題は【大佐・試し】）
  --dry-run: カードを作って表示するだけ（署名は伏せる）。送らない

宛先: 既定は .env.jarvis_private の MATSUNO_SLACK_USER_ID（値はリポに書かない）。--to で上書き。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402

TO_ENV = "MATSUNO_SLACK_USER_ID"
STAR = "⭐"


def item_tag(item: str) -> str:
    return "試し" if item == "test" else f"アイテム{item}"


def build_card(
    *,
    ask_id: str,
    bot_id: str,
    bot_name: str,
    item: str,
    question: str,
    options: list[str],
    recommend: int | None,
    now: float | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not lib.CODE_RE.match(bot_id) or not lib.CODE_RE.match(item):
        raise ValueError("bot-id と item は英数字・-・_ の 20 字まで（試しは test）")
    if not 2 <= len(options) <= 4:
        raise ValueError("選択肢は 2〜4 個")
    if recommend is not None and not 1 <= recommend <= len(options):
        raise ValueError("--recommend は選択肢の番号")
    labels = [o.strip() for o in options]
    if any(not 1 <= len(o) <= 40 for o in labels):
        raise ValueError("選択肢は 1〜40 字")
    lines = [f"{i} {o}{STAR + 'おすすめ' if recommend == i else ''}" for i, o in enumerate(labels, 1)]
    links = []
    for i, o in enumerate(labels, 1):
        url = lib.button_url(ask_id, bot_id, item, i, o, now=now, env=env)
        if not url:
            raise RuntimeError("署名の鍵が無い（WATCH_ASK_ACTION_TOKEN か PROPERTY_GATE_ACTION_TOKEN）")
        links.append({"label": f"{i} {o}{STAR if recommend == i else ''}"[:75], "url": url})
    title = f"【{bot_name}・{item_tag(item)}】{question.strip()}"
    if len(title) > 150:
        raise ValueError("題（【ボット・番号】＋問い）が 150 字を超える")
    return {
        "title": title,
        "subtitle": "\n".join(lines),
        "blocks": [
            {"type": "links", "links": links},
            {"type": "text", "text": "→ 番号か言葉で返信（音声でOK）。iPhone はボタンでも", "muted": True},
        ],
    }


def masked(card: dict[str, Any]) -> str:
    """表示用（署名を伏せる）。"""
    return re.sub(r"([?&]s=)[0-9a-fA-F]{10}\.\d+", r"\1…", json.dumps(card, ensure_ascii=False, indent=2))


def post(to: str, card: dict[str, Any]) -> int:
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="slack-card-", delete=False, encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False)
        path = f.name
    try:
        r = subprocess.run(["orca", "slack", "post", to, "--card-file", path], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if out:
        print(out)
    if r.returncode != 0:
        print(err or f"orca slack post が失敗（exit {r.returncode}）", file=sys.stderr)
    return r.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bot-id", required=True, help="ボット番号（例 001）。届け先の絞り込みに使う")
    ap.add_argument("--bot-name", required=True, help="題に出す名前（例 大佐）")
    ap.add_argument("--item", required=True, help="アイテム番号。試しは test")
    ap.add_argument("--question", required=True)
    ap.add_argument("--option", action="append", default=[], required=True)
    ap.add_argument("--recommend", type=int)
    ap.add_argument("--to", help=f"宛先（user:… など）。既定は {TO_ENV} から")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    lib.load_private_env()
    ask_id = lib.new_ask_id()
    try:
        card = build_card(
            ask_id=ask_id,
            bot_id=a.bot_id,
            bot_name=a.bot_name,
            item=a.item,
            question=a.question,
            options=a.option,
            recommend=a.recommend,
        )
    except (ValueError, RuntimeError) as e:
        print(f"作れません: {e}", file=sys.stderr)
        return 2
    if a.dry_run:
        print(masked(card))
        print(f"ask_id={ask_id}（送っていない）")
        return 0
    to = (a.to or "").strip()
    if not to:
        uid = (os.environ.get(TO_ENV) or "").strip()
        if not uid:
            print(f"宛先が無い（.env.jarvis_private に {TO_ENV} を入れるか --to）", file=sys.stderr)
            return 2
        to = f"user:{uid}"
    rc = post(to, card)
    if rc == 0:
        print(f"ask_id={ask_id}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
