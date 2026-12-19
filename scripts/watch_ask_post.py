#!/usr/bin/env python3
"""判断 DM を「番号の文」で送る。既定は 30 分ごとの「まとめ通知」に積む（2026-12-19・アイテム554）。

  松野さん 12/19「通知がいっぱい来て反応するのが嫌になる。集約して、1個1個判断できる形で、30分に1回くらいに」
  → 呼び出し方（引数）は今のまま。既定は即送信をやめ、待ち行列（.jarvis_state/watch_ask/queue.jsonl）に積む。
    30分ごとに scripts/watch_ask_digest.py send が 1 通（5問まで）にまとめて送る。返事は「A1 B2」。
  → `--now` を付けた時だけ、今すぐ 1 通で送る（締切が今日の物・お知らせ見張り係の急ぎ用）。--buttons も今すぐ 1 通。
  以下は 1 通で送る時（--now）のカードの説明。

判断 DM を「番号の文」で送る。既定はボタン無し（2026-12-17 松野さん：ボタンは画面が切り替わってやりづらい）。

通知に出る先頭（カードの題と本文）に【ボット・アイテムN】問い と「1 …」「2 …」を出し、
「→ 番号か言葉で返信（音声でOK）」だけを添える。番号で返信した時は、DM の返事でボットが起きる（watch-ask の「受ける」）。
--buttons を付けた時だけ、iPhone 用の URL ボタンも付ける（署名の鍵が要る）。押せば
/api/g/wa/… が記録し、ボットの定時（scripts/watch_ask_inbox.py）がアイテムへ届ける。

使い方（ボットのチャットから。orca slack post はそのボットの Slack アプリで送る）:
  python3 scripts/watch_ask_post.py --bot-id 001 --bot-name 大佐 --item 392 \
      --question "問い" --option "選択A" --option "選択B" --recommend 1
  試し: --item test（題は【大佐・試し】）
  --buttons: iPhone 用のボタンも付ける（既定は付けない）
  --now: まとめを待たず、今すぐ 1 通で送る（急ぎだけ）。付けなければ待ち行列に積む
  --dry-run: カードを作って表示するだけ（署名は伏せる）。送らない・積まない

宛先: 既定は .env.jarvis_private の MATSUNO_SLACK_USER_ID（値はリポに書かない）。--to で上書き。

答えた DM の印（2026-12-10・松野さん「答えたものは識別してほしい」）:
  送ると Slack の参照（ref）を Mac の台帳 ~/git-repos/.jarvis_state/watch_ask/sent.jsonl に残す。
  答えが来たら元の DM を「✅ 回答済み：<番号> <選択肢>」の文に直し（ボタンは載せない）、✅ を付ける。
  ボタンの答えは watch_ask_inbox.py done が自動で付ける。番号・声の返信はボットが次を打つ:
    python3 scripts/watch_ask_post.py mark-answered --bot-id 001 --item 392 --choice 1
    （--ask-id wa-… でも可。自由回答は --text "言葉"）
  取り下げ（アイテムが閉じた等）: withdraw --bot-id 001 --item 392 --reason "アイテムが閉じた"
  期限切れ（7日・ボタンの期限と同じ）をまとめて: expire --bot-id 001
  開いている問いを見る: list --bot-id 001
  どれも orca slack edit/react を使うので、そのボットのチャットか定時の回から打つ。

判断デスクの行との紐付け（2026-12-12）:
  メール等の判断デスクの行（triage_items.id）についての問いは --triage-id <id> を付けて送る（繰り返し可）。
  答えが記録されると（ボタン・mark-answered）、紐付けがちょうど 1 つに決まる時だけ、その行を「回答済み」にする。
  付けない・2 つ以上付けた時は自動で閉じない（デスクの行はそのまま残る）。詳細は watch_ask_triage.py。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402
import watch_ask_triage as triage  # noqa: E402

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
    buttons: bool = False,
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
    if buttons:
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
        "blocks": ([{"type": "links", "links": links}] if buttons else [])
        + [{"type": "text", "text": "→ 番号か言葉で返信（音声でOK）。iPhone はボタンでも" if buttons else "→ 番号か言葉で返信（音声でOK）", "muted": True}],
    }


def masked(card: dict[str, Any]) -> str:
    """表示用（署名を伏せる）。"""
    return re.sub(r"([?&]s=)[0-9a-fA-F]{10}\.\d+", r"\1…", json.dumps(card, ensure_ascii=False, indent=2))


REF_RE = re.compile(r"slack:[A-Za-z0-9:._-]+")


def ref_of(stdout: str) -> str:
    """orca slack post --json の出力から、送った投稿の ref（slack:T…:C…:…）を取る。"""
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if isinstance(data, dict):
        res = data.get("result") if isinstance(data.get("result"), dict) else data
        tgt = res.get("target") if isinstance(res, dict) else None
        if isinstance(tgt, dict) and str(tgt.get("ref", "")).startswith("slack:"):
            return str(tgt["ref"])
    m = REF_RE.search(stdout or "")
    return m.group(0) if m else ""


def post(to: str, card: dict[str, Any], runner: Any = None) -> tuple[int, str]:
    """送って (終了コード, ref)。ref が取れない時は空文字。"""
    runner = runner or subprocess.run
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="slack-card-", delete=False, encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False)
        path = f.name
    try:
        r = runner(["orca", "slack", "post", to, "--card-file", path, "--json"], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.returncode != 0:
        print(err or out or f"orca slack post が失敗（exit {r.returncode}）", file=sys.stderr)
        return r.returncode, ""
    ref = ref_of(out)
    print(f"Posted: {ref}" if ref else (out or "Posted."))
    return 0, ref


def sent_record(ask_id: str, bot_id: str, bot_name: str, item: str, card: dict[str, Any], options: list[str], recommend: int | None, ref: str, triage_ids: list[str] | None = None, question: str = "", queued: bool = False) -> dict[str, Any]:
    rec = {
        "ask_id": ask_id,
        "event": "sent",
        "bot": bot_id,
        "bot_name": bot_name,
        "item": item,
        "title": card["title"],
        "options": [o.strip() for o in options],
        "recommend": recommend,
        "ref": ref,
        "posted_at": lib.now_iso(),
    }
    if question:
        rec["question"] = question.strip()
    if queued:
        rec["queued"] = True
    if triage_ids:
        rec["triage_ids"] = list(triage_ids)
    return rec


# ---------------------------------------------------------------- 印（回答済み・取り下げ）


def _age_days(posted_at: str, now: float) -> float:
    try:
        t = time.mktime(time.strptime(posted_at[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        return 0.0
    return (now - t) / 86400


def mark_main(argv: list[str], ledger: lib.Ledger | None = None, runner: Any = None, now: float | None = None, closer: Any = None) -> int:
    cmd = argv[0]
    ap = argparse.ArgumentParser(prog=f"watch_ask_post.py {cmd}")
    ap.add_argument("--bot-id")
    ap.add_argument("--item")
    ap.add_argument("--ask-id")
    if cmd == "mark-answered":
        g = ap.add_mutually_exclusive_group(required=True)
        g.add_argument("--choice", type=int, help="選んだ番号")
        g.add_argument("--text", help="番号に当たらない自由回答の言葉")
        ap.add_argument("--via", default="reply", choices=["reply", "button"])
    if cmd == "withdraw":
        ap.add_argument("--reason", default="", help="例 アイテムが閉じた")
    if cmd == "expire":
        ap.add_argument("--days", type=float, default=lib.LINK_TTL_SEC / 86400)
    if cmd == "list":
        ap.add_argument("--all", action="store_true", help="答え済み・取り下げも出す")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv[1:])
    ledger = ledger or lib.Ledger()
    now = time.time() if now is None else now

    if cmd in ("list", "expire"):
        if not a.bot_id:
            print("--bot-id が要る", file=sys.stderr)
            return 2
        asks = [x for x in ledger.asks().values() if x.get("bot") == a.bot_id]
        if cmd == "list":
            for x in sorted(asks, key=lambda x: x.get("posted_at", "")):
                if a.all or x["state"] == "open":
                    print(json.dumps({k: x.get(k) for k in ("ask_id", "item", "title", "options", "state", "posted_at")}, ensure_ascii=False))
            return 0
        old = [x for x in asks if x["state"] == "open" and _age_days(str(x.get("posted_at", "")), now) >= a.days]
        rc = 0
        for x in old:
            res, msg = lib.apply_mark(ledger, x, "withdrawn", reason="期限切れ", runner=runner, dry_run=a.dry_run)
            print(f"{x['ask_id']} アイテム{x.get('item')}: {msg}")
            rc = max(rc, 3 if res == "edit_failed" else 0)
        print(f"期限切れ {len(old)} 件")
        return rc

    if not a.ask_id and not (a.bot_id and a.item):
        print("--ask-id か、--bot-id と --item の組が要る", file=sys.stderr)
        return 2
    if a.ask_id and not lib.ASK_ID_RE.match(a.ask_id):
        print("ask_id の形が違う（wa-＋16桁）", file=sys.stderr)
        return 2
    ask = ledger.find(a.ask_id, a.bot_id, a.item)
    if not ask:
        print("台帳に見つからない（この仕組みより前の DM か、別の Mac で送った）", file=sys.stderr)
        return 1
    if cmd == "withdraw":
        res, msg = lib.apply_mark(ledger, ask, "withdrawn", reason=a.reason.strip(), runner=runner, dry_run=a.dry_run)
    else:
        options = list(ask.get("options") or [])
        if a.choice is not None:
            if not 1 <= a.choice <= len(options):
                print(f"--choice は 1〜{len(options)}", file=sys.stderr)
                return 2
            choice, label = a.choice, options[a.choice - 1]
        else:
            choice, label = None, a.text.strip()[:40]
        res, msg = lib.apply_mark(ledger, ask, "answered", choice=choice, label=label, via=a.via, runner=runner, dry_run=a.dry_run)
        if res not in ("already", "dry_run"):
            c_res, c_msg = (closer or triage.close_for_candidates)(triage.candidates_for_ask(ask), via=a.via, item=str(ask.get("item") or ""))
            if c_res != "no_link":
                print(f"判断デスクの行: {c_msg}")
    print(f"{ask['ask_id']} アイテム{ask.get('item')}: {msg}")
    return {"marked": 0, "dry_run": 0, "already": 0, "no_ref": 1, "edit_failed": 3}[res]


MARK_CMDS = ("mark-answered", "withdraw", "expire", "list")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in MARK_CMDS:
        return mark_main(args)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bot-id", required=True, help="ボット番号（例 001）。届け先の絞り込みに使う")
    ap.add_argument("--bot-name", required=True, help="題に出す名前（例 大佐）")
    ap.add_argument("--item", required=True, help="アイテム番号。試しは test")
    ap.add_argument("--question", required=True)
    ap.add_argument("--option", action="append", default=[], required=True)
    ap.add_argument("--recommend", type=int)
    ap.add_argument("--triage-id", action="append", default=[], help="紐付ける判断デスクの行（triage_items.id）。繰り返し可。1つだけの時、答えで自動で回答済みになる")
    ap.add_argument("--to", help=f"宛先（user:… など）。既定は {TO_ENV} から")
    ap.add_argument("--now", action="store_true", help="まとめを待たず今すぐ 1 通で送る（急ぎだけ）")
    ap.add_argument("--buttons", action="store_true", help="iPhone 用の URL ボタンも付ける（既定は付けない。署名の鍵が要る）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(args)

    lib.load_private_env()
    tids = triage.valid_ids(a.triage_id)
    if len(tids) != len(a.triage_id):
        print("--triage-id の形が違う（英数字・._:- の 6〜80 字）", file=sys.stderr)
        return 2
    if tids and a.item == "test":
        print("試し（test）には --triage-id を付けられない", file=sys.stderr)
        return 2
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
            buttons=a.buttons,
        )
    except (ValueError, RuntimeError) as e:
        print(f"作れません: {e}", file=sys.stderr)
        return 2
    if a.dry_run:
        print(masked(card))
        print(f"ask_id={ask_id}（送っていない）")
        return 0
    if not (a.now or a.buttons or a.to):
        # 既定：まとめ通知の待ち行列に積む（送るのは watch_ask_digest.py）
        ledger, queue = lib.Ledger(), lib.Queue()
        ledger.append(sent_record(ask_id, a.bot_id, a.bot_name, a.item, card, a.option, a.recommend, "", tids, a.question, queued=True))
        queue.enqueue(ask_id, a.bot_id, a.item)
        old = lib.supersede(ledger, queue, a.bot_id, a.item, keep=ask_id)
        print(f"Queued: 次のまとめ（30分ごと・夜は7時）で送る。急ぎは --now{f'（同じアイテムの古い問い {len(old)} 件は外した）' if old else ''}")
        print(f"ask_id={ask_id}")
        return 0
    to = (a.to or "").strip()
    if not to:
        uid = (os.environ.get(TO_ENV) or "").strip()
        if not uid:
            print(f"宛先が無い（.env.jarvis_private に {TO_ENV} を入れるか --to）", file=sys.stderr)
            return 2
        to = f"user:{uid}"
    rc, ref = post(to, card)
    if rc == 0:
        ledger = lib.Ledger()
        ledger.append(sent_record(ask_id, a.bot_id, a.bot_name, a.item, card, a.option, a.recommend, ref, tids, a.question))
        lib.supersede(ledger, lib.Queue(), a.bot_id, a.item, keep=ask_id)  # 同じアイテムの古い積みは外す
        print(f"ask_id={ask_id}")
        if not ref:
            print("（Slack の参照が取れず、答えた時の印は付けられない）", file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
