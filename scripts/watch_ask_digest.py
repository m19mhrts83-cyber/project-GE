#!/usr/bin/env python3
"""判断 DM の「まとめ通知」（2026-12-19・アイテム554・松野さん「30分に1回くらいに間引いて」）。

watch_ask_post.py は既定で問いを待ち行列（.jarvis_state/watch_ask/queue.jsonl）に積む。
この部品が、30分ごとに待ち行列から最大 5 問を 1 通にまとめて、大佐の Slack アプリで松野さんへ送る。

  send       待ち行列に 1 件以上ある時だけ 1 通送る（0 件なら何もしない）。5 問まで・古い順。
             同じアイテムの問いが 2 つ以上あれば新しい方だけ。夜 23:00〜7:00 は送らず 7:00 の回にまとめる。
             同じ案件（ボット＋アイテム）をその日もう出していれば、2回目以降は朝・夜の回（watch_ask_lib.DIGEST_SLOT_HOURS）
             まで待ち行列に置く（2027-01-02・アイテム889）。やり取りの最中（答えて2時間以内）は待たせない。
             orca slack post はボットのチャット／定時の回からしか打てない（launchd・precheck からは断られる。
             precheck は Orca 1.4.323 からボットとして動くので打てる見込み。入れ替え後に確かめるまで今の形のまま）
  precheck   定時の --precheck 用（AI なし）。送る物がある時だけ exit 0＝大佐の回を起こす。無ければ exit 1
  reply      まとめ DM への返事「A1 B2」「Aは1、Bは2」「エーいち」を読み、各問いの答えを watch_ask_picks へ入れる
             （ボタンと同じ道。各ボットの既存の受け取り定時がアイテムへコメントする）。
             答えた行に ✅ を付ける。読めない所は「聞き返し:」の 1 行を出す（大佐が返す）。
  status     待ち行列と開いているまとめの様子

形:
  【判断まとめ 3件】
  A 大佐337 調査票は見つかった？
    1見つかった⭐ 2まだ
  B ペド498 催促を送る？
    1送る⭐ 2待つ
  → 「A1 B2」で返信（音声OK・一部だけでも可）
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
import unicodedata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402
import watch_ask_post as post  # noqa: E402
import watch_ask_sync as sync  # noqa: E402

TO_ENV = "MATSUNO_SLACK_USER_ID"

# ---------------------------------------------------------------- 返事を読む

# 音声入力の文字の揺れ：アルファベットの読み
LETTER_READINGS = [
    ("エイチ", "H"), ("エフ", "F"), ("ジー", "G"), ("ディー", "D"), ("エー", "A"), ("ビー", "B"), ("シー", "C"), ("イー", "E"),
    ("えー", "A"), ("びー", "B"), ("しー", "C"), ("でぃー", "D"), ("いー", "E"), ("えふ", "F"), ("じー", "G"),
]
# 数字の読み（文字の直後だけで使う）。長い物から。
NUM_WORDS = [
    ("いち", 1), ("イチ", 1), ("一", 1), ("ひとつ", 1), ("さん", 3), ("サン", 3), ("三", 3), ("よん", 4), ("ヨン", 4), ("四", 4),
    ("に", 2), ("ニ", 2), ("二", 2),
]
# 「に」は助詞（「Aについて」）と紛れるので、続きがひらがななら数字として読まない
_NUM_ALT = "|".join(re.escape(w) + ("(?![ぁ-ん])" if w == "に" else "") for w, _ in NUM_WORDS)
TOKEN_RE = re.compile(rf"(?<![A-Z])([A-Z])\s*(?:は|を|に|で|が|:|=|-|→)?\s*(\d|{_NUM_ALT})\s*(?:番|ばん)?")
LABEL_RE = re.compile(r"(?<![A-Z])([A-Z])\s*(?:は|を|に|で|が|:|=|-|→)\s*([^A-Z\d、,。\s]+)")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    for k, v in LETTER_READINGS:
        t = t.replace(k, v)
    return re.sub(r"[a-z]", lambda m: m.group(0).upper(), t)


def parse_reply(text: str, open_asks: dict[str, dict[str, Any]]) -> tuple[list[tuple[str, int, str]], list[str]]:
    """返事から [(文字, 番号, 言葉)] と、読めなかった所の一覧を返す。open_asks は 文字→問い。

    「A1 B2」「Aは1、Bは2」「A1B2」「エーいち ビーに」「A 1」。文字の直後の数字だけ読む（普通の文の数字は拾わない）。
    番号でなく選択肢の言葉（「Aは見つかった」）でも、文字に続く言葉が選択肢に当たれば読む。
    """
    t = normalize(text)
    picks: dict[str, tuple[int, str]] = {}
    problems: list[str] = []
    spans = []
    for m in TOKEN_RE.finditer(t):
        letter, num = m.group(1), m.group(2)
        n = int(num) if num.isdigit() else dict(NUM_WORDS).get(num, 0)
        spans.append(m.span())
        ask = open_asks.get(letter)
        if not ask:
            problems.append(f"{letter} はありません")
        elif not 1 <= n <= len(ask.get("options") or []):
            problems.append(f"{letter}{n} の番号がありません")
        else:
            picks[letter] = (n, "")
    for m in LABEL_RE.finditer(t):
        if any(s <= m.start() < e for s, e in spans):
            continue
        letter, word = m.group(1), m.group(2)
        ask = open_asks.get(letter)
        if not ask or letter in picks:
            continue
        # 元の（正規化前でない）選択肢の言葉に当てる。長い選択肢を先に
        opts = list(ask.get("options") or [])
        hit = next((i for i, o in sorted(enumerate(opts, 1), key=lambda x: -len(x[1])) if o in word or word in o), 0)
        if hit:
            picks[letter] = (hit, "")
    return [(k, v[0], v[1]) for k, v in sorted(picks.items())], problems


# ---------------------------------------------------------------- 送る


def open_digested(ledger: lib.Ledger) -> dict[str, dict[str, Any]]:
    """まとめ DM に載っていて、まだ答え・取り下げの無い問い（文字→問い）。"""
    return {str(a["letter"]): a for a in ledger.asks().values() if a.get("digest_id") and a.get("state") == "open" and a.get("letter")}


def collect(ledger: lib.Ledger, queue: lib.Queue, limit: int = lib.DIGEST_MAX, now: float | None = None) -> tuple[list[dict[str, Any]], int]:
    """今回送る問い（古い順・limit まで）と、繰り越す数。閉じた物・古い重複は待ち行列から外す。
    同じ案件の2回目以降（その日もう出した案件）は朝・夜の回まで待ち行列に置く（外さない・繰り越しに数えない）。"""
    asks = ledger.asks()
    live: list[dict[str, Any]] = []
    for q in queue.pending():
        a = asks.get(q["ask_id"])
        if not a or a.get("state") != "open" or a.get("digest_id"):
            queue.dequeue(q["ask_id"], "closed")
            continue
        live.append(a)
    # 同じボット・アイテムは新しい方（後に積んだ方）だけ
    newest: dict[tuple[Any, Any], str] = {}
    for a in live:
        newest[(a.get("bot"), a.get("item"))] = a["ask_id"]
    keep = []
    for a in live:
        if a.get("item") == "test" or newest[(a.get("bot"), a.get("item"))] == a["ask_id"]:
            keep.append(a)
        else:
            ledger.append({"ask_id": a["ask_id"], "event": "withdrawn", "at": lib.now_iso(), "via": "digest", "reason": "同じアイテムの新しい問いに置き換え"})
            queue.dequeue(a["ask_id"], "superseded")
    keep = [a for a in keep if not lib.is_held(a, asks, now)]
    return keep[:limit], max(0, len(keep) - limit)


def assign_letters(ledger: lib.Ledger, asks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """開いているまとめの文字と重ならない文字を、A から順に振る（返事の文字が一意になる）。"""
    used = set(open_digested(ledger))
    free = [c for c in lib.LETTERS if c not in used]
    return [{**a, "letter": free[i]} for i, a in enumerate(asks[: len(free)])]


def post_text(to: str, text: str, runner: Any = None) -> tuple[int, str, str]:
    """(終了コード, ref, 出力)。"""
    runner = runner or subprocess.run
    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="watch-ask-digest-", delete=False, encoding="utf-8") as f:
        f.write(text)
        path = f.name
    try:
        r = runner(["orca", "slack", "post", to, "--text-file", path, "--json"], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.returncode != 0:
        return r.returncode, "", err or out or f"exit {r.returncode}"
    return 0, post.ref_of(out), out


def send(ledger: lib.Ledger | None = None, queue: lib.Queue | None = None, runner: Any = None, now: float | None = None, to: str | None = None, dry_run: bool = False, ignore_night: bool = False, out=print, reader: Any = None, logger: Any = None) -> int:
    ledger = ledger or lib.Ledger()
    queue = queue or lib.Queue(ledger.path.parent / "queue.jsonl")
    if lib.in_quiet_hours(now) and not ignore_night:
        n = len(queue.pending())
        out(f"夜（{lib.DIGEST_QUIET_FROM}:00〜{lib.DIGEST_QUIET_UNTIL}:00）なので送らない（待ち {n} 件は 7:00 の回にまとめる）")
        return 0
    if reader is not None and not dry_run:
        # 送る直前の点検（アイテム567）: アイテムで答え済み・閉じた問いは送らない（待ち行列から外す）
        gone = sync.settle_queued(ledger, reader, logger=logger, out=out)
        if gone:
            out(f"アイテムで済んだ {gone} 件は送らない")
    batch, carry = collect(ledger, queue, now=now)
    if not batch:
        out("待ち 0 件（または同じ案件の2回目以降で朝・夜の回まで待つ）。送らない")
        return 0
    batch = assign_letters(ledger, batch)
    if not batch:
        out("開いているまとめの文字が尽きた。答えを待つ")
        return 0
    text = lib.render_digest(batch)
    if dry_run:
        out(text)
        out(f"（送っていない。{len(batch)} 件・繰り越し {carry} 件）")
        return 0
    if not to:
        lib.load_private_env()
        uid = (os.environ.get(TO_ENV) or "").strip()
        if not uid:
            out(f"宛先が無い（.env.jarvis_private に {TO_ENV}）")
            return 2
        to = f"user:{uid}"
    rc, ref, msg = post_text(to, text, runner)
    if rc != 0:
        out(f"送れなかった（待ち行列に残す）：{msg}")
        return 3
    digest_id = "dg-" + time.strftime("%Y%m%d%H%M%S", time.localtime(time.time() if now is None else now))
    for a in batch:
        ledger.append({"ask_id": a["ask_id"], "event": "digested", "digest_id": digest_id, "letter": a["letter"], "ref": ref, "at": lib.now_iso()})
        queue.dequeue(a["ask_id"], "sent")
    out(f"Posted: {ref or '（参照なし）'} ・{len(batch)} 件・繰り越し {carry} 件 ・{digest_id}")
    if not ref:
        out("（Slack の参照が取れず、答えた行に ✅ は付けられない）")
    return 0


def precheck(ledger: lib.Ledger | None = None, queue: lib.Queue | None = None, now: float | None = None, out=print) -> int:
    """送る物がある時だけ 0（大佐の回を起こす）。夜は 1（7:00 の回で拾う）。
    send と同じ条件を、読み取りだけで見る（アイテム882・2027-01-02）: 閉じた問い・同じアイテムの古い問いは数えず、
    まとめの文字（A〜Z）が空いていなければ 1（返事待ちの間、毎回 AI を起こして空振りしていた）。
    待ち行列・台帳は書き換えない（外す作業は send の collect が行う）。"""
    ledger = ledger or lib.Ledger()
    queue = queue or lib.Queue(ledger.path.parent / "queue.jsonl")
    if lib.in_quiet_hours(now):
        out("夜は送らない")
        return 1
    asks = ledger.asks()
    live = []
    for q in queue.pending():
        a = asks.get(q["ask_id"])
        if a and a.get("state") == "open" and not a.get("digest_id"):
            live.append(a)
    newest: dict[tuple[Any, Any], str] = {}
    for a in live:
        newest[(a.get("bot"), a.get("item"))] = a["ask_id"]
    n = sum(1 for a in live if (a.get("item") == "test" or newest[(a.get("bot"), a.get("item"))] == a["ask_id"])
            and not lib.is_held(a, asks, now))  # 同じ案件の2回目以降は朝・夜の回まで AI を起こさない
    free = len(lib.LETTERS) - len(open_digested(ledger))
    out(f"まとめ待ち {n} 件・空き文字 {free}")
    if n and free <= 0:
        out("文字の空きが無い。返事を待つ（AI は起こさない）")
        return 1
    return 0 if n else 1


def _note_double(ledger: lib.Ledger, ask: dict[str, Any], kind: str, n: int, runner: Any) -> None:
    """両方で答えが来た記録。違う時だけ、まとめの該当行に ⚠ を 1 行足す（編集）。"""
    if kind == "conflict":
        lib.annotate(ledger, ask, f"⚠ Slack の「{n}」は後から。先のアイテムの答えを正", kind, runner=runner)
    else:
        ledger.append({"ask_id": ask["ask_id"], "event": "noted", "kind": kind, "note": "", "at": lib.now_iso()})


def closed_by_item(ledger: lib.Ledger, open_letters: set[str]) -> dict[str, dict[str, Any]]:
    """直近のまとめに載っていて、アイテムで先に答え済みになった問い（文字→問い）。開いている文字と重なる物は除く。"""
    out: dict[str, dict[str, Any]] = {}
    for a in sorted(ledger.asks().values(), key=lambda a: str(a.get("digest_id") or "")):
        if a.get("digest_id") and a.get("letter") and a.get("state") == "answered" and (a.get("last") or {}).get("via") == "item":
            out[str(a["letter"])] = a
        elif a.get("digest_id") and a.get("letter") in out:
            out.pop(str(a["letter"]), None)  # 新しいまとめで同じ文字が別の問いに使われた
    return {k: v for k, v in out.items() if k not in open_letters}


def reply(text: str, ledger: lib.Ledger | None = None, picks: Any = None, runner: Any = None, out=print, reader: Any = None, logger: Any = None) -> int:
    """0＝全部読めた、4＝読めない所がある（聞き返しの文を出す）、2＝使えない、3＝Supabase に届かない。"""
    ledger = ledger or lib.Ledger()
    opened = open_digested(ledger)
    by_item = closed_by_item(ledger, set(opened))
    if not opened and not by_item:
        out("開いているまとめ DM が無い（答え済みか、まとめを送っていない）")
        return 1
    found, problems = parse_reply(text, {**by_item, **opened})
    if not found and not problems:
        problems = ["読み取れません"]
    if any(f[0] in opened for f in found) and picks is None:
        lib.load_private_env()
        try:
            picks = lib.Picks()
        except RuntimeError:
            out("Supabase の設定が無い")
            return 2
    notes = []
    for letter, n, _ in found:
        if letter in by_item:
            # アイテムで先に答え済み（アイテム567）。Slack の答えは使わない。違う時だけ 1 行で知らせる
            ask = by_item[letter]
            last = ask.get("last") or {}
            kind = sync.compare(n, {"choice": ask.get("item_choice") or last.get("item_choice")})
            line = sync.second_answer_line(letter, kind, {"text": last.get("label") or ""}, str(ask["options"][n - 1]))
            out(line)
            if kind == "conflict":
                notes.append(line)
            if not ask.get("noted"):
                _note_double(ledger, ask, kind, n, runner)
                (logger or sync.no_log)(f"double_{kind}", ask, note=f"アイテム先「{last.get('label')}」／Slack 後「{n}」", first="item")
            continue
        ask = opened[letter]
        label = str(ask["options"][n - 1])
        if reader is not None:
            first = sync.item_first(ask, n, reader)
            if first:
                kind, v = first
                lib.apply_mark(ledger, ledger.asks()[ask["ask_id"]], "answered", choice=None, label=sync.short(v.get("text") or ""), via="item", runner=runner)
                (logger or sync.no_log)("item_to_slack", ask, note=f"アイテムで回答: {sync.short(v.get('text') or '')}")
                line = sync.second_answer_line(letter, kind, v, label)
                out(line)
                if kind == "conflict":
                    notes.append(line)
                _note_double(ledger, ledger.asks()[ask["ask_id"]], kind, n, runner)
                (logger or sync.no_log)(f"double_{kind}", ask, note=f"アイテム先「{sync.short(v.get('text') or '')}」／Slack 後「{n}{label}」", first="item")
                continue
        try:
            picks.insert(ask["ask_id"], str(ask["bot"]), str(ask["item"]), n, label)
        except OSError as e:
            out(f"{letter}: 答えを記録できなかった（{type(e).__name__}）。もう一度")
            return 3
        res, msg = lib.apply_mark(ledger, ledger.asks()[ask["ask_id"]], "answered", choice=n, label=label, via="reply", runner=runner)
        out(f"{letter} {lib.ask_tag(ask)} → {n} {label}（{msg}）")
    if notes:
        out(f"知らせ: {notes[0]}" + (f"（ほか {len(notes) - 1} 件）" if len(notes) > 1 else ""))
    if problems:
        left = " / ".join(f"{k} {lib.ask_tag(a)}" for k, a in sorted(opened.items()) if k not in {f[0] for f in found})
        out(f"聞き返し: 「{text.strip()[:30]}」は読み切れませんでした（{'・'.join(problems)}）。例「{next(iter(sorted(opened)))}1」。残り：{left or 'なし'}")
        return 4
    return 0


def status(ledger: lib.Ledger | None = None, queue: lib.Queue | None = None, out=print) -> int:
    ledger = ledger or lib.Ledger()
    queue = queue or lib.Queue(ledger.path.parent / "queue.jsonl")
    pend = queue.pending()
    out(f"待ち行列 {len(pend)} 件")
    for q in pend:
        a = ledger.asks().get(q["ask_id"], {})
        out(f"  {q['ask_id']} {lib.ask_tag(a) if a else q.get('item')} {lib.ask_question(a) if a else ''}")
    for k, a in sorted(open_digested(ledger).items()):
        out(f"開いている {k} {lib.ask_tag(a)} {lib.ask_question(a)}（{a.get('digest_id')}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--ignore-night", action="store_true", help="夜でも送る（試し用）")
    s.add_argument("--to")
    sub.add_parser("precheck")
    sub.add_parser("status")
    r = sub.add_parser("reply")
    r.add_argument("--text", required=True, help="松野さんの返事そのまま")
    a = ap.parse_args(argv)
    if a.cmd == "send":
        return send(dry_run=a.dry_run, ignore_night=a.ignore_night, to=a.to, reader=sync.ItemReader(), logger=sync.log_decision)
    if a.cmd == "precheck":
        return precheck()
    if a.cmd == "status":
        return status()
    return reply(a.text, reader=sync.ItemReader(), logger=sync.log_decision)


if __name__ == "__main__":
    raise SystemExit(main())
