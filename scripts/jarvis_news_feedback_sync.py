#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""#news の番頭さんニュースへの松野さんの 👍/👎 を記録し、興味の要約を作る。AI は呼ばない。

2026-12-02〜 の形: 親の投稿＝要約（1項目1行）、スレッドの返信＝項目ごとの詳細。
👍/👎 はスレッドの各返信に付く。meta 行は無いので、親の ts＋返信の ts＋見出しで項目を決める。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_news_feedback_sync.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_news_feedback_sync.py --apply
  # Slack を読めない時の確認用（Slack API と同じ形の JSON）:
  ~/selenium_env/venv/bin/python scripts/jarvis_news_feedback_sync.py --apply --from-json x.json

流れ:
  1. #news（C0CKGEE604S）の直近 --days 日の番頭さんの親投稿とスレッド返信を読む（読むだけ・投稿しない）
  2. 項目を news_posts へ upsert（slack_channel, slack_ts で一意）
  3. 松野さん（U0C7X79N4P7）の 👍/👎 とスレのコメントだけを news_interest_events へ（actor_role=owner）
  4. 直近 --window 日の要約を news_interest_summaries へ追記＋ .jarvis_state/news_interest_summary.md

要: SLACK_BOT_TOKEN（#news に招待済み・channels:history）/ JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY
停止: JARVIS_NEWS_DIGEST_DISABLE=1 または .jarvis_state/news_digest.json の disabled
正本: docs/AIエージェントチーム/57_ニュース配信_Webhook評価_20261108.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

JST = timezone(timedelta(hours=9))
NEWS_CHANNEL_ID = "C0CKGEE604S"
OWNER_USER_ID = "U0C7X79N4P7"
BANTO_USER_ID = "U0CM0MLFBGT"
BANTO_BOT_ID = "B0CM4VBGZV4"
REPO = Path(__file__).resolve().parents[1]
SUMMARY_LOCAL = REPO / ".jarvis_state" / "news_interest_summary.md"

PLUS = {"+1", "thumbsup"}
MINUS = {"-1", "thumbsdown"}

# 親の見出し → feed_id（news_feeds の4本＋分からない物）
FEED_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("defense_mgr", ("防衛宇宙・製造管理職", "ニュース④", "【ニュース④】")),
    ("space_defense_daily", ("宇宙・防衛・AIデイリー", "ニュース③", "【ニュース③】")),
    ("ai_weekly", ("AI源流", "ウィークリー")),
    ("cursor_friday", ("Cursor Automation", "Friday Cursor")),
]
FEED_UNKNOWN = "news_misc"

# 話題の辞書（AI を使わない・見出しと本文の先頭に含まれる語で付ける）
TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("防衛予算", ("防衛費", "防衛予算", "防衛関連", "GDP比", "兆円", "財源")),
    ("装備輸出・移転", ("輸出", "装備移転", "移転三原則")),
    ("ロケット・打上げ", ("ロケット", "打ち上げ", "打上げ", "イプシロン", "H3", "快舟", "力箭", "ファルコン", "Falcon")),
    ("衛星・宇宙インフラ", ("衛星", "軌道上", "宇宙ステーション", "天宮", "Kyber", "スターリンク", "Starlink")),
    ("宇宙安全保障", ("宇宙兵器", "宇宙コマンド", "宇宙軍", "衛星攻撃", "宇宙作戦", "SSA")),
    ("ミサイル・迎撃", ("ミサイル", "滑空弾", "誘導弾", "迎撃", "スタンド・オフ")),
    ("ドローン・無人機", ("ドローン", "無人機", "無人システム", "無人部門", "UAS")),
    ("AI・計算基盤", ("AI", "NVIDIA", "GPU", "データセンター", "Anthropic", "OpenAI", "Claude", "生成AI")),
    ("量子・暗号", ("量子", "暗号")),
    ("サイバー", ("サイバー",)),
    ("研究開発・大学", ("大学", "研究基盤", "研究開発", "防衛研究")),
    ("国内政策・3文書", ("3文書", "安保3文書", "与党", "首相", "国会", "防衛相", "防衛省")),
    ("産業・サプライチェーン", ("三菱重工", "IHI", "川崎重工", "受注", "量産", "サプライ", "防衛産業")),
    ("中国", ("中国",)),
    ("米国", ("米国", "米軍", "国防総省", "ペンタゴン", "トランプ", "ヘグセス", "SpaceX")),
    ("中東・イスラエル", ("イスラエル", "イラン", "エルビット")),
    ("欧州・NATO", ("NATO", "GCAP", "ドイツ", "イタリア", "英国", "欧州")),
    ("JAXA・日本の宇宙", ("JAXA", "宇宙基本計画", "宇宙庁", "内之浦", "種子島")),
]

_NUM_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"
_ITEM_HEAD_RE = re.compile(
    r"^\s*(?:[>＞]\s*)?(?:"
    r"【\s*(?P<a>\d{1,2})\s*】"
    r"|(?P<b>\d{1,2})\s*[\.．、)）]"
    r"|(?P<c>[" + _NUM_CIRCLED + r"])"
    r"|##\s*(?P<d>\d{1,2})\s*[\.．、]"
    r")\s*(?P<rest>.*)$"
)


# ---------- 純粋関数（テスト対象・ネットワーク無し） ----------

def is_banto(msg: dict[str, Any]) -> bool:
    return (msg.get("user") == BANTO_USER_ID) or (msg.get("bot_id") == BANTO_BOT_ID)


def detect_feed(text: str) -> str:
    head = "\n".join((text or "").splitlines()[:3])
    for feed_id, keys in FEED_RULES:
        if any(k in head for k in keys):
            return feed_id
    return FEED_UNKNOWN


def clean_line(line: str) -> str:
    s = (line or "").strip()
    s = re.sub(r"^[>＞]\s*", "", s)
    s = re.sub(r"[*_`]+", "", s)
    return s.strip()


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        s = clean_line(line)
        if s:
            return s[:200]
    return "(無題)"


def parse_item_head(line: str) -> tuple[int, str] | None:
    """'1. 見出し' '【1】見出し' '① 見出し' '## 1. 見出し' → (番号, 見出し)。"""
    m = _ITEM_HEAD_RE.match(clean_line(line))
    if not m:
        return None
    raw = m.group("a") or m.group("b") or m.group("d")
    if raw:
        no = int(raw)
    else:
        no = _NUM_CIRCLED.index(m.group("c")) + 1
    rest = (m.group("rest") or "").strip()
    if not rest or no <= 0:
        return None
    return no, rest[:200]


def parse_parent_items(text: str) -> dict[int, str]:
    """親の要約の 1項目1行 → {番号: 見出し}。"""
    out: dict[int, str] = {}
    for line in (text or "").splitlines()[1:]:
        hit = parse_item_head(line)
        if hit and hit[0] not in out:
            out[hit[0]] = hit[1]
    return out


def topics_of(text: str) -> list[str]:
    t = text or ""
    return [name for name, keys in TOPIC_RULES if any(k in t for k in keys)]


def ts_date(ts: str) -> str:
    try:
        return datetime.fromtimestamp(float(ts), tz=JST).strftime("%Y%m%d")
    except (TypeError, ValueError):
        return "00000000"


def ts_iso(ts: str) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), tz=JST).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def reaction_kind(name: str) -> str | None:
    base = (name or "").split("::", 1)[0]
    if base in PLUS:
        return "plus1"
    if base in MINUS:
        return "minus1"
    return None


def owner_reactions(msg: dict[str, Any], owner: str = OWNER_USER_ID) -> list[tuple[str, str]]:
    """メッセージに付いた 松野さんの 👍/👎 → [(kind, 絵文字名)]。ボット・他の人の分は数えない。"""
    out: list[tuple[str, str]] = []
    for r in msg.get("reactions") or []:
        kind = reaction_kind(str(r.get("name") or ""))
        if kind and owner in (r.get("users") or []):
            out.append((kind, str(r.get("name"))))
    return out


def build_items(parent: dict[str, Any], replies: list[dict[str, Any]],
                channel: str = NEWS_CHANNEL_ID) -> list[dict[str, Any]]:
    """親1件＋スレ返信 → news_posts の行の元（親＝00、番頭さんの返信＝項目）。"""
    ptext = parent.get("text") or ""
    pts = str(parent.get("ts") or "")
    feed = detect_feed(ptext)
    day = ts_date(pts)
    heads = parse_parent_items(ptext)
    items: list[dict[str, Any]] = [{
        "feed_id": feed,
        "item_key": f"{day}-00",
        "slack_channel": channel,
        "slack_ts": pts,
        "posted_at": ts_iso(pts),
        "title": first_line(ptext),
        "topics": [],
        "payload": {"role": "parent", "parent_ts": pts, "item_count": len(heads)},
        "_msg": parent,
    }]
    used: set[int] = set()
    seq = 0
    for rep in replies:
        if not is_banto(rep):
            continue
        rtext = rep.get("text") or ""
        rts = str(rep.get("ts") or "")
        seq += 1
        hit = parse_item_head(first_line(rtext))
        no = hit[0] if hit else seq
        if no in used:
            no = 100 + seq
        used.add(no)
        title = hit[1] if hit else first_line(rtext)
        summary_head = heads.get(no)
        items.append({
            "feed_id": feed,
            "item_key": f"{day}-{no:02d}",
            "slack_channel": channel,
            "slack_ts": rts,
            "posted_at": ts_iso(rts),
            "title": title,
            "topics": topics_of(f"{title}\n{summary_head or ''}\n{rtext[:600]}"),
            "payload": {
                "role": "item",
                "parent_ts": pts,
                "reply_ts": rts,
                "item_no": no,
                "summary_head": summary_head,
            },
            "_msg": rep,
        })
    return items


def build_single(msg: dict[str, Any], channel: str = NEWS_CHANNEL_ID) -> dict[str, Any]:
    """スレッドの無い番頭さんの投稿（12/1 以前の形）。松野さんの反応がある時だけ使う。"""
    text = msg.get("text") or ""
    ts = str(msg.get("ts") or "")
    title = first_line(text)
    return {
        "feed_id": detect_feed(text),
        "item_key": f"{ts_date(ts)}-t{ts}",
        "slack_channel": channel,
        "slack_ts": ts,
        "posted_at": ts_iso(ts),
        "title": title,
        "topics": topics_of(f"{title}\n{text[:600]}"),
        "payload": {"role": "single", "parent_ts": ts},
        "_msg": msg,
    }


def owner_comments(parent: dict[str, Any], replies: list[dict[str, Any]],
                   owner: str = OWNER_USER_ID) -> list[dict[str, Any]]:
    """スレッドの松野さんの書き込み（言葉そのまま）。"""
    return [r for r in replies if r.get("user") == owner and (r.get("text") or "").strip()]


def summarize(posts: list[dict[str, Any]], events: list[dict[str, Any]], *,
              now: datetime, window_days: int = 30, run_id: str = "") -> tuple[str, dict[str, Any]]:
    """直近 window_days の 👍/👎 → 番頭さん向けの短い要約（md）と数字（stats）。"""
    by_id = {int(p["id"]): p for p in posts if p.get("id") is not None}
    item_posts = [p for p in posts if (p.get("payload") or {}).get("role") != "parent"]
    votes: dict[int, set[str]] = defaultdict(set)
    comments: list[tuple[dict[str, Any], str]] = []
    for e in events:
        pid = int(e.get("post_id") or 0)
        if pid not in by_id:
            continue
        kind = e.get("kind")
        if kind in ("plus1", "minus1"):
            votes[pid].add(kind)
        elif kind == "comment" and e.get("text"):
            comments.append((by_id[pid], str(e["text"])))

    topic_score: dict[str, Counter] = defaultdict(Counter)
    feed_score: dict[str, Counter] = defaultdict(Counter)
    liked: list[dict[str, Any]] = []
    disliked: list[dict[str, Any]] = []
    for pid, kinds in votes.items():
        p = by_id[pid]
        # 同じ項目に両方付いていたら打ち消しとして数えない
        if kinds == {"plus1"}:
            k = "plus1"
            liked.append(p)
        elif kinds == {"minus1"}:
            k = "minus1"
            disliked.append(p)
        else:
            continue
        feed_score[p.get("feed_id") or "?"][k] += 1
        for t in p.get("topics") or []:
            topic_score[t][k] += 1

    def _sorted_posts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(rows, key=lambda r: str(r.get("posted_at") or ""), reverse=True)

    like_topics = sorted(
        (t for t, c in topic_score.items() if c["plus1"] > c["minus1"]),
        key=lambda t: (-(topic_score[t]["plus1"] - topic_score[t]["minus1"]), t),
    )
    dislike_topics = sorted(
        (t for t, c in topic_score.items() if c["minus1"] > c["plus1"]),
        key=lambda t: (-(topic_score[t]["minus1"] - topic_score[t]["plus1"]), t),
    )
    rated = len(liked) + len(disliked)
    stats = {
        "run_id": run_id,
        "generated_at": now.isoformat(timespec="seconds"),
        "window_days": window_days,
        "items": len(item_posts),
        "rated": rated,
        "plus1": len(liked),
        "minus1": len(disliked),
        "like_topics": like_topics,
        "dislike_topics": dislike_topics,
        "topic_score": {t: dict(c) for t, c in sorted(topic_score.items())},
        "feed_score": {f: dict(c) for f, c in sorted(feed_score.items())},
        "liked_titles": [p.get("title") for p in _sorted_posts(liked)[:10]],
        "disliked_titles": [p.get("title") for p in _sorted_posts(disliked)[:10]],
        "comments": [c for _, c in comments[:5]],
    }

    lines = [
        f"# ニュース興味要約（松野さん・直近{window_days}日）",
        f"作成 {now.strftime('%Y-%m-%d %H:%M')} JST｜項目{len(item_posts)}・評価{rated}（👍{len(liked)} 👎{len(disliked)}）",
        "",
    ]
    if rated == 0:
        lines.append("まだ評価なし。選び方は今まで通り。")
    else:
        lines.append("好き寄りの話題: " + ("、".join(
            f"{t}(👍{topic_score[t]['plus1']})" for t in like_topics[:6]) or "—"))
        lines.append("いまいち寄りの話題: " + ("、".join(
            f"{t}(👎{topic_score[t]['minus1']})" for t in dislike_topics[:6]) or "—"))
        if liked:
            lines += ["", "👍 の見出し（新しい順）:"]
            lines += [f"- {p.get('title')}" for p in _sorted_posts(liked)[:5]]
        if disliked:
            lines += ["", "👎 の見出し（新しい順）:"]
            lines += [f"- {p.get('title')}" for p in _sorted_posts(disliked)[:5]]
    if comments:
        lines += ["", "スレッドでの言葉（そのまま）:"]
        lines += [f"- {c[:120]}" for _, c in comments[:3]]
    lines += ["", "使い方: 好き寄りを1件以上入れ、いまいち寄りは減らす。評価が少ないうちは決めつけない。"]
    return "\n".join(lines).rstrip() + "\n", stats


# ---------- Slack（読むだけ） ----------

def slack_oldest(now_epoch: float, days: int) -> str:
    """conversations.history の oldest。小数が7桁以上だと Slack は0件を返すので6桁に揃える。"""
    return f"{now_epoch - days * 86400:.6f}"


def _slack_api(method: str, token: str, params: dict[str, str]) -> dict[str, Any]:
    url = f"https://slack.com/api/{method}?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(data.get("error") or f"{method}_failed")
    return data


def fetch_threads(channel: str, *, token: str, days: int) -> list[dict[str, Any]]:
    """番頭さんの親投稿（replies 付き）を返す。"""
    oldest = slack_oldest(time.time(), days)
    out: list[dict[str, Any]] = []
    cursor = ""
    while True:
        params = {"channel": channel, "oldest": oldest, "limit": "200"}
        if cursor:
            params["cursor"] = cursor
        data = _slack_api("conversations.history", token, params)
        for m in data.get("messages") or []:
            if not is_banto(m):
                continue
            m = dict(m)
            if m.get("reply_count"):
                rep = _slack_api("conversations.replies", token,
                                 {"channel": channel, "ts": str(m["ts"]), "limit": "200"})
                m["replies"] = list(rep.get("messages") or [])[1:]
            else:
                m["replies"] = []
            out.append(m)
        cursor = ((data.get("response_metadata") or {}).get("next_cursor") or "").strip()
        if not cursor:
            break
    return out


# ---------- Supabase ----------

def supabase_client():
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY 未設定")
    from supabase import create_client

    return create_client(url, key)


def ensure_feeds(sb: Any, feed_ids: Iterable[str]) -> None:
    have = {r["feed_id"] for r in (sb.table("news_feeds").select("feed_id").execute().data or [])}
    for f in sorted(set(feed_ids) - have):
        sb.table("news_feeds").insert({"feed_id": f, "title": f}).execute()


def upsert_items(sb: Any, items: list[dict[str, Any]]) -> dict[str, int]:
    """slack_ts で一意。既にある行は見出し・話題・payload だけ最新に（評価は消さない）。"""
    ids: dict[str, int] = {}
    for it in items:
        row = {k: v for k, v in it.items() if not k.startswith("_")}
        res = (sb.table("news_posts").select("id,feed_id,item_key")
               .eq("slack_channel", row["slack_channel"]).eq("slack_ts", row["slack_ts"]).execute())
        found = res.data or []
        if found:
            pid = int(found[0]["id"])
            sb.table("news_posts").update({
                "title": row["title"], "topics": row["topics"], "payload": row["payload"],
            }).eq("id", pid).execute()
        else:
            clash = (sb.table("news_posts").select("id").eq("feed_id", row["feed_id"])
                     .eq("item_key", row["item_key"]).execute().data or [])
            if clash:
                row["item_key"] = f"{row['item_key']}-t{row['slack_ts']}"
            ins = sb.table("news_posts").insert(row).execute()
            pid = int((ins.data or [{}])[0]["id"])
        ids[row["slack_ts"]] = pid
    return ids


def insert_event(sb: Any, *, post_id: int, kind: str, actor: str, text: str | None,
                 payload: dict[str, Any]) -> bool:
    """(post_id, kind, actor) で一意。既にあれば触らない（書き換えない）。"""
    have = (sb.table("news_interest_events").select("id").eq("post_id", post_id)
            .eq("kind", kind).eq("actor", actor).execute().data or [])
    if have:
        return False
    sb.table("news_interest_events").insert({
        "post_id": post_id, "kind": kind, "actor": actor,
        "text": (text or "")[:2000] or None, "payload": payload,
    }).execute()
    return True


def load_window(sb: Any, *, channel: str, window_days: int, owner: str,
                now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cutoff = (now - timedelta(days=window_days)).isoformat()
    posts = (sb.table("news_posts").select("id,feed_id,item_key,title,topics,payload,posted_at")
             .eq("slack_channel", channel).gte("posted_at", cutoff)
             .order("posted_at", desc=True).limit(1000).execute().data or [])
    ids = [int(p["id"]) for p in posts]
    events: list[dict[str, Any]] = []
    for i in range(0, len(ids), 200):
        chunk = ids[i:i + 200]
        events += (sb.table("news_interest_events").select("post_id,kind,actor,text")
                   .in_("post_id", chunk).eq("actor", owner).execute().data or [])
    return posts, events


# ---------- main ----------

def disabled() -> bool:
    if (os.environ.get("JARVIS_NEWS_DIGEST_DISABLE") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    p = REPO / ".jarvis_state" / "news_digest.json"
    try:
        return bool(json.loads(p.read_text(encoding="utf-8")).get("disabled"))
    except (OSError, ValueError):
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--days", type=int, default=3, help="Slack を遡る日数（既定3）")
    ap.add_argument("--window", type=int, default=30, help="要約の対象日数（既定30）")
    ap.add_argument("--channel", default=NEWS_CHANNEL_ID)
    ap.add_argument("--owner", default=OWNER_USER_ID)
    ap.add_argument("--from-json", help="Slack を読まずに、親（replies 付き）の配列の JSON を使う")
    args = ap.parse_args()
    dry = args.dry_run or not args.apply
    now = datetime.now(JST)
    run_id = f"news-fb-{now.strftime('%Y%m%dT%H%M%S')}"
    print(f"# run_id={run_id} dry_run={dry}")

    if disabled():
        print("news digest disabled")
        return 0

    if args.from_json:
        raw = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        parents = raw.get("messages") if isinstance(raw, dict) else raw
        source = "json"
    else:
        token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
        if not token:
            print("❌ SLACK_BOT_TOKEN がありません", file=sys.stderr)
            return 2
        try:
            parents = fetch_threads(args.channel, token=token, days=args.days)
        except RuntimeError as e:
            if str(e) == "not_in_channel":
                print("❌ Jarvis ボットが #news に入っていません（/invite @jarvis_ai_team が要る）", file=sys.stderr)
                return 3
            raise
        source = "slack"

    items: list[dict[str, Any]] = []
    votes: list[tuple[dict[str, Any], str, str]] = []  # (item, kind, emoji)
    notes: list[tuple[dict[str, Any], dict[str, Any]]] = []  # (parent item, comment msg)
    for parent in parents or []:
        if not is_banto(parent):
            continue
        replies = list(parent.get("replies") or [])
        if replies:
            its = build_items(parent, replies, channel=args.channel)
        else:
            if not owner_reactions(parent, args.owner):
                continue
            its = [build_single(parent, channel=args.channel)]
        items += its
        for it in its:
            for kind, emoji in owner_reactions(it["_msg"], args.owner):
                votes.append((it, kind, emoji))
        for c in owner_comments(parent, replies, args.owner):
            notes.append((its[0], c))

    print(f"# source={source} threads={len(parents or [])} items={len(items)} "
          f"owner_votes={len(votes)} owner_comments={len(notes)}")
    for it, kind, emoji in votes:
        print(f"- {kind} {it['feed_id']}/{it['item_key']} ts={it['slack_ts']} {it['title'][:50]}")

    if dry:
        return 0

    sb = supabase_client()
    ensure_feeds(sb, {it["feed_id"] for it in items})
    ids = upsert_items(sb, items)
    added = 0
    for it, kind, emoji in votes:
        added += insert_event(sb, post_id=ids[it["slack_ts"]], kind=kind, actor=args.owner, text=None,
                              payload={"actor_role": "owner", "emoji": emoji, "run_id": run_id,
                                       "parent_ts": it["payload"].get("parent_ts"),
                                       "reply_ts": it["slack_ts"], "source": source})
    for it, msg in notes:
        added += insert_event(sb, post_id=ids[it["slack_ts"]], kind="comment", actor=args.owner,
                              text=str(msg.get("text") or ""),
                              payload={"actor_role": "owner", "comment_ts": msg.get("ts"),
                                       "run_id": run_id, "source": source})
    print(f"✅ news_posts {len(ids)} 件 upsert・評価の新規 {added} 件")

    posts, events = load_window(sb, channel=args.channel, window_days=args.window, owner=args.owner, now=now)
    md, stats = summarize(posts, events, now=now, window_days=args.window, run_id=run_id)
    print("--- summary ---")
    print(md)
    SUMMARY_LOCAL.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_LOCAL.write_text(md, encoding="utf-8")
    print(f"✅ local {SUMMARY_LOCAL}")
    try:
        sb.table("news_interest_summaries").insert({
            "run_id": run_id, "window_days": args.window, "owner_user": args.owner,
            "summary_md": md[:8000], "stats": stats,
        }).execute()
    except Exception as e:  # noqa: BLE001
        # 表が未適用（20261202_news_interest_summaries.sql）の時。評価の記録は済んでいるので部分成功。
        print(f"🟡 news_interest_summaries に書けません（未適用？）: {str(e)[:160]}", file=sys.stderr)
        return 4
    print(f"✅ news_interest_summaries run_id={run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
