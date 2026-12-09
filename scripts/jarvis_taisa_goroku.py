#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大佐語録を集める（AI を呼ばない・読むだけ）。週1（土曜の朝）に launchd から。

大佐（Orca ボット「★000特命_シャア大佐」・ホーム ~/.orca/bots/001）が返事に添える
  ① シャアやガンダムの名台詞のもじり（mojiri）
  ② 最後の1行の格言（kakugen）例: > 「簡潔は知恵の魂」（シェイクスピア『ハムレット』）
を抜き出し、jarvis-dashboard の Supabase 表 taisa_quotes に足す。画面は /taisa-goroku。

集める元:
  Claude Code の記録 ~/.claude/projects/-Users-<me>--orca-bots-001{,.*}/*.jsonl の assistant の文字
  （`orca bot chats` は各チャットの最後のやり取りしか出さないため。Slack への大佐の投稿も
  同じ会話の返事から出ているので、ここで拾える）。001dx など別ボットのフォルダは読まない。
  サブエージェント（isSidechain）の文字は大佐の返事ではないので除く。

各行に付けるもの: 日付（JST）・種類・出典（もじりは元の台詞）・場面の一言（20字以内）。
場面は決まった言葉の表（SCENES）から選ぶだけにして、取引先名・物件名・金額・人名が入らないようにする。
同じ言葉は重ねない（記号・絵文字・空白を除いた本文で同じなら1つ。最初に言った日を残す）。

公開リポなので、本文はリポに置かない。リポにあるのはこの抜き出し方と表の定義だけ。

使い方:
  python3 scripts/jarvis_taisa_goroku.py                       # 直近14日を表示だけ
  python3 scripts/jarvis_taisa_goroku.py --push                # 直近14日を Supabase へ（重複は足さない）
  python3 scripts/jarvis_taisa_goroku.py --from 2026-12-01 --to 2026-12-09 --push   # さかのぼり
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

JST = timezone(timedelta(hours=9))
CLAUDE_PROJECTS = Path.home() / ".claude/projects"
BOT_DIR = "001"
TABLE = "taisa_quotes"
DEFAULT_DAYS = 14

# もじりの型 → 元の台詞（出典として出す）。上から順に当てる
MOJIRI: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"見せてもら(おう|った).*とやら"), "シャア「見せてもらおうか、連邦軍のモビルスーツの性能とやらを」"),
    (re.compile(r"認めたくない(もの|の)"), "シャア「認めたくないものだな、自分自身の若さゆえの過ちというものを」"),
    (re.compile(r"若さゆえ"), "シャア「認めたくないものだな、自分自身の若さゆえの過ちというものを」"),
    (re.compile(r"坊やだから"), "シャア「坊やだからさ」"),
    (re.compile(r"当たらなければ"), "シャア「当たらなければどうということはない」"),
    (re.compile(r"ザクとは違う"), "ランバ・ラル「ザクとは違うのだよ、ザクとは」"),
    (re.compile(r"戦いは数"), "ドズル「戦いは数だよ、兄貴」"),
    (re.compile(r"まだだ、?まだ終わらん"), "クワトロ「まだだ、まだ終わらんよ」"),
    (re.compile(r"見える(ぞ|…)"), "シャア「見える…私にも敵が見える」"),
    (re.compile(r"二手三手先"), "シャア「戦いとは、常に二手三手先を読んで行うものだ」"),
    (re.compile(r"圧倒的じゃないか"), "ギレン「圧倒的じゃないか、我が軍は」"),
    (re.compile(r"親父にも"), "アムロ「親父にもぶたれたことないのに」"),
    (re.compile(r"勝利の栄光を"), "『機動戦士ガンダム』「勝利の栄光を君に」"),
    (re.compile(r"(通常の)?[3３三]倍"), "赤い彗星「通常の3倍のスピード」"),
    (re.compile(r"赤い彗星"), "シャアの異名「赤い彗星」"),
    (re.compile(r"ニュータイプ|モビルスーツ"), "『機動戦士ガンダム』の世界"),
]

# 場面の一言（20字以内・固有名詞を入れない）。返事と直前の問いに出る言葉の当たり数で選ぶ
SCENES: list[tuple[str, tuple[str, ...]]] = [
    ("通知・スマホの設定", ("Watch", "iPhone", "通知", "スマホ")),
    ("PR とマージ", ("PR", "マージ", "チェック", "レビュー")),
    ("定時の仕組み", ("定時", "毎朝", "毎晩", "launchd", "precheck", "自動実行", "見張り", "cron")),
    ("ダッシュボードの画面", ("ダッシュボード", "画面", "カード", "一覧", "グラフ")),
    ("記録・判断ログ", ("記録", "判断ログ", "日記", "ログ", "欠け")),
    ("ボット同士の連携", ("番頭", "ホーク", "ジュゲム", "協議", "仲間", "4者", "四人", "編隊")),
    ("Slack のやり取り", ("Slack", "スレッド", "DM", "#ai-hub")),
    ("権限・鍵の設定", ("鍵", "トークン", "権限", "許可", "Secret")),
    ("ニュースの好み", ("ニュース",)),
    ("メール・受信箱", ("メール", "受信箱", "Gmail")),
    ("台帳の整理", ("台帳",)),
    ("AI の使用量", ("使用量", "利用枠", "枠切れ")),
    ("不動産の検討", ("物件", "融資", "購入", "空室", "修繕")),
    ("講座・見本づくり", ("講座", "見本", "デモ", "型")),
    ("タスクの消化", ("Todoist", "タスク", "アイテム")),
]
DEFAULT_SCENE = "日々の報告"

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍⃣]+"
)
_LEAD = re.compile(r"^(?:>\s*|[-*・]\s+|\d+\.\s+|\*\*)+")
_OPEN = "「『"
_CLOSE = {"「": "」", "『": "』"}
_MENTION = re.compile(r"<[@#!][^>]*>")
_SRC_DASH = re.compile(r"^\s*(?:—+|―+|－+|-{1,2}|ー{2,})\s*")
# もじりとして拾わない行（決まりの写し・表・見出し・大佐を三人称で書いた手順）
_SKIP_LINE = re.compile(r"^\s*(\||#|```)|（松野さん）|松野さん:|シャア大佐|NO_REPLY|END REPLACED")


def bot_dirs(root: Path = CLAUDE_PROJECTS, bot: str = BOT_DIR) -> list[Path]:
    """大佐のフォルダだけ（-…--orca-bots-001 と -…--orca-bots-001.<hash>）。001dx は別ボット。"""
    out = []
    for p in root.glob(f"*--orca-bots-{bot}*"):
        tail = p.name.split("--orca-bots-")[-1]
        if p.is_dir() and (tail == bot or tail.startswith(bot + ".")):
            out.append(p)
    return sorted(out)


def clean(s: str) -> str:
    s = _EMOJI.sub("", s)
    s = s.replace("**", "").strip()
    return re.sub(r"\s+", " ", s).strip()


def quote_key(body: str) -> str:
    t = unicodedata.normalize("NFKC", body)
    t = _EMOJI.sub("", t)
    t = re.sub(r"[\s、。，．,.・…!！?？「」『』\"'“”‘’（）()〜~—―ー\-]", "", t)
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]


def _split_quoted(line: str) -> tuple[str, str] | None:
    """「…」の後に出典が付いた行 → (本文, 後ろ)。出典らしさが無ければ None。"""
    if not line or line[0] not in _OPEN:
        return None
    close = _CLOSE[line[0]]
    j = line.find(close, 1)
    if j <= 1:
        return None
    return line[1:j].strip(), line[j + 1:].strip()


def parse_source(rest: str) -> str | None:
    """「…」の後ろ → 出典。— 出典 ／（出典）の形だけ認める。"""
    if not rest:
        return None
    m = _SRC_DASH.match(rest)
    if m:
        src = rest[m.end():]
        src = re.split(r"[。]", src)[0]
    elif rest[0] in "（(":
        depth, end = 0, len(rest)
        for i, ch in enumerate(rest):
            if ch in "（(":
                depth += 1
            elif ch in "）)":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        src = rest[1:end]
    else:
        return None
    src = clean(src)
    return src[:80] or None


def mojiri_origin(text: str) -> str | None:
    for pat, origin in MOJIRI:
        if pat.search(text):
            return origin
    return None


def _mojiri_piece(line: str) -> str:
    """型を含む最初の文から後ろだけにする（前置きの報告文を落とす）。長すぎればその1文だけ。
    文の切れ目は 。！ と絵文字（絵文字は文の区切りに使われることが多い）。"""
    segs = [x.strip() for x in re.split(r"(?<=[。！!])|" + _EMOJI.pattern, line) if x and x.strip()]
    for i, seg in enumerate(segs):
        if mojiri_origin(seg):
            rest = re.sub(r"([。！!]) ", r"\1", " ".join(segs[i:]))
            return rest if len(clean(rest)) <= 70 else seg
    return line


def extract(text: str) -> list[dict[str, str]]:
    """1つの返事の文字 → [{kind, body, source}]。"""
    lines = [l for l in text.splitlines() if l.strip()]
    out: list[dict[str, str]] = []
    tail_from = max(0, len(lines) - 2)
    for i, raw in enumerate(lines):
        if _SKIP_LINE.search(raw):
            continue
        raw = _MENTION.sub("", raw).strip()
        line = clean(_LEAD.sub("", raw))
        if not line:
            continue
        q = _split_quoted(line)
        if q:
            body, rest = q
            origin = mojiri_origin(body)
            src = parse_source(rest)
            if origin:
                out.append({"kind": "mojiri", "body": body, "source": origin})
                continue
            if src and i >= tail_from and 2 <= len(body) <= 120:
                out.append({"kind": "kakugen", "body": body, "source": src})
                continue
        origin = mojiri_origin(line)
        if origin and len(line) <= 160:
            piece = clean(_mojiri_piece(_LEAD.sub("", raw)))
            # 括弧の補足（もじり：… 等）は落とす
            piece = re.sub(r"[（(]もじり[^）)]*[）)]\s*$", "", piece).strip()
            if 4 <= len(piece) <= 120:
                out.append({"kind": "mojiri", "body": piece, "source": origin})
    return out


def scene_of(*texts: str) -> str:
    joined = "\n".join(t for t in texts if t)
    best, best_n = DEFAULT_SCENE, 0
    for label, words in SCENES:
        n = sum(joined.count(w) for w in words)
        if n > best_n:
            best, best_n = label, n
    return best


def _text_blocks(o: dict) -> list[str]:
    c = (o.get("message") or {}).get("content")
    if isinstance(c, str):
        return [c]
    if isinstance(c, list):
        return [b.get("text") or "" for b in c if isinstance(b, dict) and b.get("type") == "text"]
    return []


def _jst(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(JST)
    except (ValueError, AttributeError):
        return None


def iter_replies(dirs: Iterable[Path], d0: date, d1: date):
    """(時刻, 返事の文字, 直前の問い, ref) を返す。"""
    for d in dirs:
        for f in sorted(d.glob("*.jsonl")):
            last_user = ""
            try:
                fh = f.open(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            with fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if o.get("isSidechain"):
                        continue
                    if o.get("type") == "user":
                        t = "\n".join(_text_blocks(o)).strip()
                        if t:
                            last_user = t[:2000]
                        continue
                    if o.get("type") != "assistant":
                        continue
                    at = _jst(o.get("timestamp") or "")
                    if not at or not (d0 <= at.date() <= d1):
                        continue
                    for t in _text_blocks(o):
                        if t.strip():
                            yield at, t, last_user, f"{f.stem}#{o.get('uuid') or ''}"


def collect(d0: date, d1: date, dirs: list[Path] | None = None) -> list[dict[str, Any]]:
    dirs = bot_dirs() if dirs is None else dirs
    seen: dict[str, dict[str, Any]] = {}
    for at, text, asked, ref in iter_replies(dirs, d0, d1):
        for q in extract(text):
            k = quote_key(q["body"])
            if k in seen and seen[k]["said_at"] <= at.isoformat():
                continue
            seen[k] = {
                "quote_key": k,
                "kind": q["kind"],
                "body": q["body"],
                "source_label": q["source"],
                "scene": scene_of(text, asked)[:20],
                "said_on": at.date().isoformat(),
                "said_at": at.isoformat(),
                "ref": ref[:120],
            }
    return sorted(seen.values(), key=lambda r: r["said_at"])


def _load_env() -> None:
    if os.environ.get("JARVIS_SUPABASE_URL"):
        return
    for p in (Path(__file__).resolve().parents[1] / ".env.jarvis_private",
              Path.home() / "git-repos/.env.jarvis_private"):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^\s*(?:export\s+)?(JARVIS_SUPABASE_[A-Z_]+)\s*=\s*(.*)$", line)
            if m and not os.environ.get(m.group(1)):
                os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")
        return


def push(rows: list[dict[str, Any]]) -> int | None:
    """新しい言葉だけ足す（同じ quote_key は前の行を残す）。足した数。失敗は None。"""
    _load_env()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return None
    try:
        from supabase import create_client

        sb = create_client(url, key)
        have: set[str] = set()
        keys = [r["quote_key"] for r in rows]
        for i in range(0, len(keys), 200):
            got = sb.table(TABLE).select("quote_key").in_("quote_key", keys[i:i + 200]).execute().data or []
            have |= {g["quote_key"] for g in got}
        new = [r for r in rows if r["quote_key"] not in have]
        for i in range(0, len(new), 200):
            sb.table(TABLE).upsert(new[i:i + 200], on_conflict="quote_key", ignore_duplicates=True).execute()
        return len(new)
    except Exception as e:  # noqa: BLE001
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="d0", type=date.fromisoformat)
    ap.add_argument("--to", dest="d1", type=date.fromisoformat)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true", help="抜き出した行を JSON で出す（本文を含む。Mac の画面だけで見る）")
    args = ap.parse_args(argv)
    today = datetime.now(JST).date()
    d1 = args.d1 or today
    d0 = args.d0 or (d1 - timedelta(days=DEFAULT_DAYS - 1))
    dirs = bot_dirs()
    if not dirs:
        print("# 大佐の記録フォルダが見つかりません（~/.claude/projects/*--orca-bots-001）", file=sys.stderr)
        return 1
    rows = collect(d0, d1, dirs)
    n_m = sum(r["kind"] == "mojiri" for r in rows)
    print(f"{d0}〜{d1}: もじり {n_m}・格言 {len(rows) - n_m}（重ねずに {len(rows)}）")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    if args.push:
        n = push(rows)
        print(f"push: {'失敗' if n is None else f'新しく {n} 件'}")
        return 0 if n is not None else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
