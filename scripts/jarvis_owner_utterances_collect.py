#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""松野さんの発言を1日分集める（AI を呼ばない・読むだけ）。日次の判断まとめ（Sonnet 1回）の材料。

集めるもの:
  1. Slack（AIエージェント協働WS）で松野さん（U0C7X79N4P7）が書いた投稿とスレッド返信
     - 読む口: SLACK_BOT_TOKEN（channels:history）。ボットが入っている公開チャンネルだけ
       （config/slack_ai_team_hub.yaml の channels ＋ #news）。読めないチャンネルは unreadable に残す
  2. Orca の各ボットのチャットで松野さんが打った言葉
     - `orca bot chats` は各チャットの最後のやり取りしか出さないため、Claude Code の記録
       （~/.claude/projects/-Users-<me>--orca-bots-*/*.jsonl）から entrypoint=orca の素の発言を読む
     - Slack から回ってきた発言（[Orca: Slack …]）は 1 と重なるので除く。定時実行の指示文・Orca の通知は除く
出力: ~/.local/share/jarvis/owner-utterances/YYYY-MM-DD.json（Mac の中だけ。リポ・Slack には出さない）
  {date, utterances:[{uid, source, where, at, text, link, thread_parent?}], unreadable:[…], counts:{…}}

使い方:
  python3 scripts/jarvis_owner_utterances_collect.py                 # 前日分
  python3 scripts/jarvis_owner_utterances_collect.py --date 2026-12-07
  python3 scripts/jarvis_owner_utterances_collect.py --from 2026-12-01 --to 2026-12-07   # 埋め戻し
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

JST = timezone(timedelta(hours=9))
OWNER_SLACK_ID = "U0C7X79N4P7"
SLACK_HOST = "https://aiwsnetwork.slack.com"
REPO = Path(__file__).resolve().parents[1]
HUB_YAML = REPO / "config/slack_ai_team_hub.yaml"
EXTRA_CHANNELS = {"C0CKGEE604S": "news"}
# 公開チャンネルだが jarvis_ai_team が入っていない／非公開・DM は bot の権限では読めない（2026-12-08 確認）
KNOWN_UNREADABLE = {
    "C0C873FBC04": "#slack-へようこそ（ボット未参加）",
    "C0C84EB77KK": "#all-aiエージェント協働ws（ボット未参加）",
    "C0C7W9AH0JF": "#チャンネル-サンプル（非公開・groups:history なし）",
    "C0CFA77BZD4": "#coaching-weekly（非公開・groups:history なし）",
    "DM": "DM・グループ DM（im:history なし）",
}
THREAD_LOOKBACK_DAYS = 14
OUT_DIR = Path.home() / ".local/share/jarvis/owner-utterances"
CLAUDE_PROJECTS = Path.home() / ".claude/projects"

# Orca のボットのチャットで、松野さんの言葉ではない素の user 行（通知・指示文・ツールの出力）
_NOT_OWNER = re.compile(
    r"^(\[|<|────|Name this chat|This session is being continued|Stop hook feedback|Goal check-in|"
    r"A session-scoped Stop hook|You have \d+ orchestration message|You are working inside Orca|"
    r"Base directory for this skill|Caveat:|\(no content\)|Look around:|Tidy-up:|## First run|"
    r"Idle items|Google setup started|Only \[Orca|They @?mentioned you|If your owner's message|"
    r"They wrote this in a thread|Your name is |# |Added:|Removed:|Changed:|あなたは)"
)
_SKIP_LINE = re.compile(r"^(Only \[Orca|They @?mentioned you|If your owner's message|Idle items)")
_SLACK_HDR = re.compile(r"^\[Orca: Slack · (?P<where>[^·\]]*?) \((?P<kind>[^)]*)\) · from (?P<who>[^\]]*?)\]")


def _skip_bracket(t: str, i: int) -> int:
    """t[i] == '[' から対応する ']' の次の位置を返す。"""
    depth = 0
    for j in range(i, len(t)):
        if t[j] == "[":
            depth += 1
        elif t[j] == "]":
            depth -= 1
            if depth == 0:
                return j + 1
    return len(t)


def _skip_markers(t: str, i: int) -> tuple[int, str | None]:
    """i 以降が改行と <<< で始まれば >>> の後ろまで進め、中身を返す。"""
    m = re.match(r"\s*\n<<<\n", t[i:])
    if not m:
        return i, None
    a = i + m.end()
    b = t.find("\n>>>", a)
    if b < 0:
        return len(t), t[a:]
    return b + 4, t[a:b]


def split_orca_message(text: str) -> dict[str, Any]:
    """Orca が足す前置き（[Orca: …]・<<< >>>・案内の1行）を外す。
    戻り値: {"typed": 松野さんが Orca で打った言葉 or None, "slack": [{"where","kind","text"}…]（Slack から回った本人の言葉）}
    """
    t = text.replace("\r\n", "\n")
    i, n = 0, len(t)
    slack: list[dict] = []
    pending_hdr: dict | None = None
    while i < n:
        while i < n and t[i] in " \n\t":
            i += 1
        if i >= n:
            break
        rest = t[i:]
        if rest.startswith("[Orca") or rest.startswith("[Your "):
            j = _skip_bracket(t, i)
            hdr = t[i:j]
            hm = _SLACK_HDR.match(hdr)
            if hm:
                pending_hdr = {"where": hm.group("where").strip(), "kind": hm.group("kind"),
                               "who": hm.group("who"), "bot_written": "written for them by" in hdr}
            j2, inner = _skip_markers(t, j)
            if inner is not None and hdr.startswith("[Orca: their message]") and pending_hdr:
                if "(your owner)" in pending_hdr["who"] and not pending_hdr["bot_written"] and inner.strip():
                    slack.append({"where": pending_hdr["where"], "kind": pending_hdr["kind"], "text": inner.strip()})
                pending_hdr = None
            i = j2
            continue
        if rest.startswith("<<<"):
            b = t.find("\n>>>", i)
            i = n if b < 0 else b + 4
            continue
        if _SKIP_LINE.match(rest):
            nl = t.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        break
    typed = t[i:].strip()
    # 末尾の Orca の注記（[Orca: your final message … ]）を外す
    typed = re.sub(r"(\n\s*\[Orca:[^\n]*\]\s*)+$", "", typed).strip()
    if not typed or _NOT_OWNER.match(typed):
        typed = None
    return {"typed": typed, "slack": slack}


def day_range_ts(d: date) -> tuple[float, float]:
    start = datetime(d.year, d.month, d.day, tzinfo=JST)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def uid_of(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


# 1. Slack -------------------------------------------------------------------------

def hub_channels(path: Path = HUB_YAML) -> dict[str, str]:
    """config/slack_ai_team_hub.yaml の channels（id と名前）。yaml ライブラリに頼らず読む。"""
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ""
    key = None
    cid = None
    for line in text.splitlines():
        m = re.match(r"^  (\w+):\s*$", line)
        if m:
            key, cid = m.group(1), None
            continue
        m = re.match(r"^\s+id:\s*(C[A-Z0-9]+)", line)
        if m and key:
            cid = m.group(1)
            out[cid] = key
            continue
        m = re.match(r"^\s+slack_name:\s*(\S+)", line)
        if m and cid:
            out[cid] = m.group(1)
    out.update(EXTRA_CHANNELS)
    return out


def slack_api_factory(token: str) -> Callable[..., dict]:
    def api(method: str, **params: Any) -> dict:
        url = f"https://slack.com/api/{method}?{urllib.parse.urlencode(params)}"
        for attempt in range(4):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as exc:  # 429 は待って取り直す
                if exc.code == 429 and attempt < 3:
                    time.sleep(int(exc.headers.get("Retry-After") or 3))
                    continue
                return {"ok": False, "error": f"http_{exc.code}"}
        return {"ok": False, "error": "retry"}
    return api


def permalink(channel: str, ts: str, thread_ts: str | None = None) -> str:
    link = f"{SLACK_HOST}/archives/{channel}/p{ts.replace('.', '')}"
    if thread_ts and thread_ts != ts:
        link += f"?thread_ts={thread_ts}&cid={channel}"
    return link


def _paged(api: Callable[..., dict], method: str, **params: Any) -> tuple[list[dict], str | None]:
    out: list[dict] = []
    cursor = None
    while True:
        p = dict(params, limit=200)
        if cursor:
            p["cursor"] = cursor
        d = api(method, **p)
        if not d.get("ok"):
            return out, str(d.get("error") or "error")
        out.extend(d.get("messages") or [])
        cursor = ((d.get("response_metadata") or {}).get("next_cursor") or "").strip()
        if not cursor:
            return out, None


def slack_owner_messages(api: Callable[..., dict], channels: dict[str, str], start: float, end: float
                         ) -> tuple[list[dict], list[str]]:
    """期間 [start, end) の松野さんの投稿・スレッド返信。スレッドは親が14日以内のものを読む。"""
    found: list[dict] = []
    unreadable: list[str] = []
    for cid, name in channels.items():
        top, err = _paged(api, "conversations.history", channel=cid,
                          oldest=f"{start - THREAD_LOOKBACK_DAYS * 86400:.6f}", latest=f"{end:.6f}", inclusive="true")
        if err:
            unreadable.append(f"#{name}（{cid}）: {err}")
            continue
        for m in top:
            ts = float(m.get("ts") or 0)
            if start <= ts < end and is_owner_typed(m):
                found.append(_slack_row(cid, name, m, None))
            latest = float(m.get("latest_reply") or 0)
            if m.get("reply_count") and latest >= start:
                replies, rerr = _paged(api, "conversations.replies", channel=cid, ts=m["ts"],
                                       oldest=f"{start:.6f}", latest=f"{end:.6f}", inclusive="true")
                if rerr:
                    unreadable.append(f"#{name} スレッド {m['ts']}: {rerr}")
                    continue
                for r in replies:
                    rts = float(r.get("ts") or 0)
                    if r.get("ts") == m.get("ts") or not (start <= rts < end):
                        continue
                    if is_owner_typed(r):
                        found.append(_slack_row(cid, name, r, m))
    found.sort(key=lambda x: x["at"])
    return found, unreadable


def is_owner_typed(m: dict) -> bool:
    """松野さんが Slack で自分で打った物だけ。松野さんの名義でアプリが出した投稿（app_id・bot_id 付き。
    「…を使用して送信されました」の定型報告など）は本人の言葉ではないので除く。"""
    return (m.get("user") == OWNER_SLACK_ID and not m.get("app_id") and not m.get("bot_id")
            and m.get("subtype") in (None, "thread_broadcast") and bool((m.get("text") or "").strip()))


def _slack_row(cid: str, name: str, m: dict, parent: dict | None) -> dict:
    ts = m["ts"]
    row = {
        "uid": uid_of("slack", cid, ts),
        "source": "slack",
        "where": f"#{name}",
        "channel": cid,
        "ts": ts,
        "at": datetime.fromtimestamp(float(ts), JST).isoformat(),
        "text": m.get("text") or "",
        "link": permalink(cid, ts, parent["ts"] if parent else None),
    }
    if parent:
        row["thread_parent"] = (parent.get("text") or "")[:600]
        row["thread_parent_user"] = parent.get("user") or parent.get("username") or parent.get("bot_id")
    return row


# 2. Orca のボットのチャット -----------------------------------------------------------

def _user_text(o: dict) -> str | None:
    if o.get("type") != "user":
        return None
    c = (o.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
        return "\n".join(parts) if parts else None
    return None


def bot_dirs(root: Path = CLAUDE_PROJECTS) -> list[Path]:
    return sorted(p for p in root.glob("*--orca-bots-*") if p.is_dir())


def bot_names() -> dict[str, str]:
    """~/.orca/bots/<dir>/bot.json の name（例 001 → ★000特命_シャア大佐）。読めなければ dir のまま。"""
    out: dict[str, str] = {}
    for f in glob.glob(str(Path.home() / ".orca/bots/*/bot.json")):
        try:
            out[Path(f).parent.name] = json.loads(Path(f).read_text(encoding="utf-8")).get("name") or ""
        except (OSError, ValueError):
            continue
    return out


def _key60(t: str) -> str:
    return re.sub(r"\s+", "", t)[:60]


def automation_prompts(names: dict[str, str], run: Callable[[list[str]], Any] | None = None) -> set[str]:
    """Orca の定時実行のチャット（題名が「… run N」）で最後に渡された指示文の頭60字。
    `orca bot chats` の lastAsked は指示文そのもの（松野さんの言葉ではない）。読めなければ空。"""
    if run is None:
        import subprocess

        def run(args: list[str]) -> Any:
            out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=60)
            return json.loads(out.stdout or "{}").get("result") or {}
    keys: set[str] = set()
    for name in sorted(set(names.values())):
        try:
            chats = (run(["bot", "chats", "--bot", name, "--all"]) or {}).get("chats") or []
        except Exception:  # noqa: BLE001
            continue
        for c in chats:
            if re.search(r" run \d+$", str(c.get("title") or "")) and c.get("lastAsked"):
                keys.add(_key60(str(c["lastAsked"])))
    return keys


def orca_chat_owner_messages(dirs: Iterable[Path], start: float, end: float,
                             names: dict[str, str] | None = None,
                             auto_keys: set[str] | None = None) -> tuple[list[dict], int]:
    """期間内に松野さんが Orca のボットのチャットで打った言葉。同じ文が2つ以上のチャットに出たら
    定時実行の指示文とみなして除く（松野さんの言葉は1回だけ打たれる）。定時実行のチャットの指示文（auto_keys）を
    含む会話も除く。戻り値 (rows, 除いた数)。"""
    names = names or {}
    raw: list[dict] = []
    seen: set[tuple] = set()
    text_sessions: dict[str, set[str]] = {}
    for d in dirs:
        bot_dir = d.name.split("--orca-bots-")[-1].split(".")[0]
        for f in d.glob("*.jsonl"):
            session = f.stem
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                if '"type":"user"' not in line and '"type": "user"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if o.get("entrypoint") not in (None, "orca") or o.get("isSidechain") or o.get("isMeta"):
                    continue
                text = _user_text(o)
                if not text or not text.strip():
                    continue
                try:
                    at = datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00"))
                except ValueError:
                    continue
                parts = split_orca_message(text)
                pieces: list[tuple[str, str, str]] = []
                if parts["typed"]:
                    pieces.append(("orca_chat", parts["typed"], ""))
                for sl in parts["slack"]:
                    pieces.append(("slack_via_orca", sl["text"], f"{sl['where']}（{sl['kind']}）"))
                for kind, s, where_extra in pieces:
                    if kind == "orca_chat":
                        text_sessions.setdefault(s, set()).add(f"{bot_dir}:{session}")
                    if not (start <= at.timestamp() < end):
                        continue
                    key = (bot_dir, kind, s, at.isoformat()[:16])
                    if key in seen:  # 同じ会話を引き継いだ記録の重なり
                        continue
                    seen.add(key)
                    raw.append({
                        "uid": uid_of(kind, bot_dir, o.get("uuid") or at.isoformat(), s[:200]),
                        "source": kind,
                        "where": names.get(bot_dir) or bot_dir,
                        "slack_where": where_extra or None,
                        "bot_dir": bot_dir,
                        "session": session,
                        "at": at.astimezone(JST).isoformat(),
                        "text": s,
                        "link": f"orca-chat:{bot_dir}/{session}#{o.get('uuid') or ''}",
                    })
    auto_keys = auto_keys or set()
    auto_sessions = {r["session"] for r in raw if r["source"] == "orca_chat" and _key60(r["text"]) in auto_keys}
    rows = [r for r in raw if r["source"] != "orca_chat"
            or (len(text_sessions.get(r["text"], ())) < 2 and r["session"] not in auto_sessions)]
    rows.sort(key=lambda x: x["at"])
    return rows, len(raw) - len(rows)


def _norm(t: str) -> str:
    t = re.sub(r"<@[A-Z0-9]+(\|[^>]*)?>", "", t)
    return re.sub(r"\s+", "", t)


def merge_slack_via_orca(slack_rows: list[dict], via: list[dict]) -> list[dict]:
    """ボットに回ってきた Slack の本人発言のうち、Slack から直接読めなかった物（DM・未参加のチャンネル）だけ残す。
    同じ発言が複数のボットに回るので、本文と分で1つにまとめる。"""
    have = [(_norm(r["text"]), datetime.fromisoformat(r["at"]).timestamp()) for r in slack_rows]
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for r in sorted(via, key=lambda x: x["at"]):
        n = _norm(r["text"])
        ts = datetime.fromisoformat(r["at"]).timestamp()
        if not n or any(n == h and abs(ts - hts) < 1800 for h, hts in have):
            continue
        k = (n, int(ts // 600))
        if k in seen:
            continue
        seen.add(k)
        row = dict(r, source="slack", where=f"Slack（{r.get('slack_where') or '?'}・{r['where']} 経由）")
        out.append(row)
    return out


# 本体 ------------------------------------------------------------------------------

def collect_day(d: date, *, slack_api: Callable[..., dict] | None, dirs: list[Path],
                names: dict[str, str], auto_keys: set[str] | None = None,
                chat_cache: tuple[list[dict], int] | None = None) -> dict[str, Any]:
    start, end = day_range_ts(d)
    unreadable: list[str] = [f"{v}" for k, v in KNOWN_UNREADABLE.items()]
    slack_rows: list[dict] = []
    if slack_api is None:
        unreadable.insert(0, "Slack 全体（SLACK_BOT_TOKEN が無い）")
    else:
        slack_rows, errs = slack_owner_messages(slack_api, hub_channels(), start, end)
        unreadable = errs + unreadable
    if chat_cache is None:
        chat_all, dropped = orca_chat_owner_messages(dirs, start, end, names, auto_keys)
    else:  # 期間まとめて読んだ分から、この日だけ
        chat_all = [r for r in chat_cache[0] if start <= datetime.fromisoformat(r["at"]).timestamp() < end]
        dropped = chat_cache[1]
    if not dirs:
        unreadable.append("Orca のボットのチャット（Claude Code の記録が見つからない）")
    chat_rows = [r for r in chat_all if r["source"] == "orca_chat"]
    extra_slack = merge_slack_via_orca(slack_rows, [r for r in chat_all if r["source"] == "slack_via_orca"])
    utt = sorted(slack_rows + extra_slack + chat_rows, key=lambda x: x["at"])
    return {
        "date": d.isoformat(),
        "collected_at": datetime.now(JST).isoformat(),
        "utterances": utt,
        "unreadable": unreadable,
        "counts": {"slack": len(slack_rows), "slack_via_orca": len(extra_slack), "orca_chat": len(chat_rows), "orca_chat_dropped_repeated": dropped,
                   "by_where": dict(Counter(u["where"] for u in utt))},
    }


def _load_env() -> None:
    f = Path.home() / "git-repos/.env.jarvis_private"
    if not f.is_file():
        f = REPO / ".env.jarvis_private"
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if "=" not in line or line.startswith("#"):
            continue
        k, v = line.split("=", 1)
        k = k.replace("export ", "").strip()
        if k == "SLACK_BOT_TOKEN" and k not in os.environ:
            os.environ[k] = v.strip().strip('"').strip("'")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", default=None)
    ap.add_argument("--from", dest="date_from", default=None)
    ap.add_argument("--to", dest="date_to", default=None)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--print", action="store_true", help="ファイルに書かず標準出力へ")
    args = ap.parse_args(argv)
    _load_env()
    today = datetime.now(JST).date()
    if args.date_from:
        d0 = date.fromisoformat(args.date_from)
        d1 = date.fromisoformat(args.date_to) if args.date_to else today - timedelta(days=1)
    else:
        d0 = d1 = date.fromisoformat(args.date) if args.date else today - timedelta(days=1)
    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    api = slack_api_factory(token) if token else None
    dirs, names = bot_dirs(), bot_names()
    auto_keys = automation_prompts(names)
    out = Path(args.out_dir).expanduser()
    # ボットのチャットの記録は大きいので、期間まとめて1回だけ読む
    cache = orca_chat_owner_messages(dirs, day_range_ts(d0)[0], day_range_ts(d1)[1], names, auto_keys)
    d = d0
    while d <= d1:
        res = collect_day(d, slack_api=api, dirs=dirs, names=names, auto_keys=auto_keys, chat_cache=cache)
        if args.print:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            out.mkdir(parents=True, exist_ok=True)
            path = out / f"{d.isoformat()}.json"
            path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            c = res["counts"]
            print(f"{d.isoformat()}: Slack {c['slack']}・Orca チャット {c['orca_chat']}"
                  f"（指示文として除いた {c['orca_chat_dropped_repeated']}）→ {path}")
        d += timedelta(days=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
