#!/usr/bin/env python3
"""質問の KPI（アイテム650）: 重複質問・フォロー放置・AI 間の連絡数を週ごとに数える。AI は呼ばない。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_question_weekly.py                  # 済んだ直近の週を数えて表示だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_question_weekly.py --push --if-due  # まだ数えていない週だけ書く（朝の Mac 更新から）
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_question_weekly.py --report         # 前週比と歯止め（土曜の見直しが読む）
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_question_weekly.py --missed 0       # 見直しで数えた「聞くべきだったのに聞かなかった」件数

定義の正本: docs/AIエージェントチーム/81_質問KPI_20261226.md
週＝土 0:00〜金 24:00（日本時間）。土曜 11:00 の見直しが、前日までの7日を読める。
未計測は「未計測」と書き、0 にしない。質問や連絡の文は手元で突き合わせるだけで、表・画面・ログには数だけ出す。
Slack・メールへは何も送らない（#ai-hub は読むだけ）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_kpi_decision_volume as dv  # noqa: E402
import watch_ask_lib as wl  # noqa: E402

JST = timezone(timedelta(hours=9))
TABLE = "kpi_weekly_counts"
TOPIC = "question"
LOOKBACK_DAYS = 35  # 重複を見つけるためにさかのぼる日数（外の経路）
INBOX_LIMIT = 50_000
HUB_CHANNEL_ENV = "SLACK_CHANNEL_AI_HUB"
HUB_ROOT_DAYS = 14  # 週より前に立ったスレッドへの返信を拾うためにさかのぼる日数
SWAP = timedelta(minutes=10)  # needs-you の札を、答えの前にこの間に差し替えた物は、届いたのは1回
PERIODIC = (("今日", 1), ("今週", 6), ("今月", 27))  # 定例の質問: この日数が空いていれば、同じ文でも別の質問
ASK_ID_RE = re.compile(r"質問ID\s*[=:]?\s*(\d{1,9})")

# 断り書き（reason → 画面に出す文）。ここに無い文は表に書かない
NOTES = {
    "ledger_not_live": "台帳に本番の質問がまだ無い",
    "ledger_unreadable": "台帳を読めなかった",
    "send_unknown": "届いたか不明の送信が残る",
    "lookups_not_logged": "照会の回数は台帳に残らない",
    "orca_unreadable": "Orca を読めなかった",
    "slack_unreadable": "#ai-hub を読めなかった",
    "watch_unreadable": "判断DMの記録を読めなかった",
    "history_short": "記録が週の頭まで残っていない",
    "same_text_only": "同じアイテムの同じ文だけ。言い換えは入らず、聞き返しの後の出し直しは入る",
    "no_followup_rule": "フォローの決まりが無い経路。台帳と同じ物差しの参考値",
    "id_only": "質問IDが書かれた連絡だけ",
    "old_threads_missed": "2週より前に立ったスレッドの返信は入らない",
    "route_missing": "読めない経路があるので合計を出さない",
    "not_a_question_mark": "松野さん宛ての投稿が質問かどうかを見分けられない",
    "no_record": "直接の会話は記録を読む口が無い",
    "needs_person": "人が見直しで数えて入れる",
}
RETRY = {"ledger_unreadable", "orca_unreadable", "slack_unreadable", "watch_unreadable", "route_missing"}
ROUTE_LABEL = {
    "ledger": "台帳", "watch_dm": "判断を聞くDM", "orca_item": "Orca の needs-you", "slack_mention": "Slack の松野さん宛て",
    "direct_chat": "各AIとの直接の会話", "orca_mail": "Orca の連絡", "ai_hub": "#ai-hub", "all": "合計", "review": "土曜の見直し",
}
METRIC_LABEL = {
    "dup_delivered": "① 本人に届いた重複質問", "followup_overdue": "② フォロー期限を過ぎた未回答",
    "ai_msgs_per_question": "③ 質問1件あたりの AI 間連絡", "ai_msgs_total": "③ 参考: AI 間連絡の全体",
    "guard_missed_check": "歯止め: 聞くべきだったのに聞かなかった", "guard_expired_unasked": "歯止め: 担当を取ったまま聞かずに期限切れ",
    "guard_answer_overdue": "歯止め: 回答期限を過ぎた未回答", "guard_answer_hours": "歯止め: 答えが出るまでの時間（中央値）",
}
MAIN = ("dup_delivered", "followup_overdue", "ai_msgs_per_question")


# ---------------------------------------------------------------- 時刻と週

def parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(v).replace("Z", "+00:00")))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def from_ms(v: Any) -> datetime | None:
    return datetime.fromtimestamp(v / 1000, JST) if isinstance(v, (int, float)) and v > 0 else None


def week_of(d: date) -> date:
    return d - timedelta(days=(d.weekday() - 5) % 7)


def last_closed_week(now: datetime) -> date:
    return week_of(now.astimezone(JST).date()) - timedelta(days=7)


def bounds(ws: date) -> tuple[datetime, datetime]:
    s = datetime(ws.year, ws.month, ws.day, tzinfo=JST)
    return s, s + timedelta(days=7)


def followup_due(t: datetime) -> datetime:
    """台帳と同じ決まり: 聞いた翌日（日本時間）の朝8時。"""
    d = t.astimezone(JST).date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, 8, tzinfo=JST)


def hours(td: timedelta) -> float:
    return round(td.total_seconds() / 3600, 1)


# ---------------------------------------------------------------- 1行

def row(metric: str, route: str, is_test: bool, num: int | None = None, den: int | None = None, value: float | None = None,
        partial: str | None = None, unmeasured: str | None = None) -> dict[str, Any]:
    reason = unmeasured or partial
    if unmeasured:
        num = den = value = None
    elif num is None:
        raise ValueError("数が無い行は unmeasured にする")
    return {"topic": TOPIC, "metric": metric, "route": route, "is_test": is_test,
            "state": "unmeasured" if unmeasured else "partial" if partial else "measured",
            "numerator": num, "denominator": den, "value": value, "reason": reason, "note": NOTES[reason] if reason else None}


def ratio(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


# ---------------------------------------------------------------- 台帳

def _delivered(send: dict[str, Any]) -> bool:
    return send["kind"] == "first" and send["status"] == "sent"


def ledger_dup(ask: dict[str, Any], t: datetime, prior: dict[str, Any] | None) -> bool:
    """t に届いた質問 ask が、同じ鍵で前に届いた prior の重複か。大佐が別の質問と決めた物・期限の過ぎた答え・保留明けは重複でない。"""
    if prior is None or ask.get("cleared_by"):
        return False
    at = parse_ts(prior.get("answered_at"))
    if at is None or at > t:
        return True  # 前の質問の答えを待っている間に、また届いた
    until = parse_ts(prior.get("hold_until") if prior["status"] in ("on_hold", "hold_over") else prior.get("valid_until"))
    if until is None:
        return prior["status"] in ("answered", "not_needed")  # 無期限の答え
    return until > t


def ledger_rows(asks: list[dict[str, Any]], sends: list[dict[str, Any]], start: datetime, end: datetime, is_test: bool) -> list[dict[str, Any]]:
    mine = {int(a["id"]): a for a in asks if bool(a["is_test"]) == is_test and (parse_ts(a["created_at"]) or end) < end}
    names = ("dup_delivered", "followup_overdue", "guard_expired_unasked", "guard_answer_overdue", "guard_answer_hours")
    if not mine:  # 本番の行が無い＝未計測。試しの行が無い時は、行そのものを作らない
        return [] if is_test else [row(m, "ledger", is_test, unmeasured="ledger_not_live") for m in names]
    ss = [s for s in sends if int(s["ask_id"]) in mine and (parse_ts(s["started_at"]) or end) < end]
    first = {int(s["ask_id"]): parse_ts(s["started_at"]) for s in ss if _delivered(s)}
    follow = {int(s["ask_id"]) for s in ss if s["kind"] == "followup" and s["status"] == "sent"}
    unknown = [s for s in ss if s["status"] in ("sending", "unknown")]

    by_key: dict[tuple[str, str, str], list[int]] = {}
    for i in sorted(first, key=lambda k: (first[k], k)):
        by_key.setdefault(tuple(mine[i][k] for k in ("theme", "target", "qtype")), []).append(i)
    asked = [i for i, t in first.items() if start <= t < end]
    dup = 0
    for ids in by_key.values():
        for p, i in zip([None, *ids], ids):
            if start <= first[i] < end and ledger_dup(mine[i], first[i], mine[p] if p else None):
                dup += 1
    unk_week = any(start <= parse_ts(s["started_at"]) for s in unknown)

    def closed(i: int) -> datetime | None:
        return parse_ts(mine[i].get("answered_at"))

    waiting = [i for i in first if closed(i) is None or closed(i) >= end]
    late = [end - followup_due(first[i]) for i in waiting if i not in follow and followup_due(first[i]) < end]
    due = [end - d for i in waiting if (d := parse_ts(mine[i].get("answer_due_at"))) and d < end]
    unasked = [i for i, a in mine.items() if i not in first and a["status"] in ("claimed", "expired")
               and not any(int(s["ask_id"]) == i and s["status"] != "not_sent" for s in ss)
               and (x := parse_ts(a.get("expires_at"))) and start <= x < end]
    took = [closed(i) - first[i] for i in first if closed(i) and start <= closed(i) < end and closed(i) >= first[i]
            and mine[i]["status"] in ("answered", "not_needed")]
    unk = "send_unknown" if unknown else None
    return [
        row("dup_delivered", "ledger", is_test, dup, len(asked), ratio(dup, len(asked)), partial="send_unknown" if unk_week else None),
        row("followup_overdue", "ledger", is_test, len(late), len(waiting), hours(max(late)) if late else 0, partial=unk),
        row("guard_expired_unasked", "ledger", is_test, len(unasked)),
        row("guard_answer_overdue", "ledger", is_test, len(due), len(waiting), hours(max(due)) if due else 0, partial=unk),
        row("guard_answer_hours", "ledger", is_test, len(took), None, hours(median(took)) if took else None),
    ]


def ledger_ops(asks: Iterable[dict[str, Any]], sends: Iterable[dict[str, Any]], start: datetime, end: datetime) -> dict[int, int]:
    """質問ID → その週に台帳へ書いた回数（担当・送信権・送信結果・回答）。照会は残らない。"""
    out: dict[int, int] = {}
    stamps = [(int(a["id"]), a.get(k)) for a in asks for k in ("created_at", "answered_at")]
    stamps += [(int(s["ask_id"]), s.get(k)) for s in sends for k in ("started_at", "finished_at")]
    for i, v in stamps:
        t = parse_ts(v)
        if t and start <= t < end:
            out[i] = out.get(i, 0) + 1
    return out


# ---------------------------------------------------------------- 台帳の外（判断DM・needs-you）

def norm(s: Any) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def ask_ids(text: Any) -> set[int]:
    return {int(x) for x in ASK_ID_RE.findall(unicodedata.normalize("NFKC", str(text or "")))}


def text_key(item: str, text: str, options: Iterable[Any]) -> str:
    """質問IDが書いてあればそれ、無ければ同じアイテムの同じ文。文は手元の突き合わせだけに使い、外へ出さない。"""
    ids = ask_ids(text)
    if len(ids) == 1:
        return f"ask:{ids.pop()}"
    raw = "\x1f".join([str(item), norm(text), *(norm(o) for o in options)])
    return "text:" + hashlib.sha256(raw.encode()).hexdigest()


class Asked:
    """同じ鍵の質問1つ。届いた時刻と、終わった時刻（答え・取り下げ・アイテムが閉じた）。"""

    def __init__(self, text: str = "") -> None:
        self.every = next((timedelta(days=d) for w, d in PERIODIC if w in text), None)
        self.at: list[datetime] = []
        self.answered: list[datetime] = []
        self.closed: list[datetime] = []


def outside_counts(groups: dict[str, Asked], start: datetime, end: datetime) -> dict[str, Any]:
    delivered = dup = open_n = 0
    late: list[timedelta] = []
    took: list[timedelta] = []
    for g in groups.values():
        at = sorted(t for t in g.at if t < end)
        if not at:
            continue
        followed = False
        for n, t in enumerate(at):
            answered = any(at[0] <= a <= t for a in g.answered)
            # 正規のフォロー: 答えが無いまま翌朝8時を過ぎてからの、もう1回だけ
            is_follow = n > 0 and not answered and not followed and t >= followup_due(at[0])
            followed = followed or is_follow
            if start <= t < end and not is_follow:
                delivered += 1
                periodic = n > 0 and g.every is not None and t - at[n - 1] >= g.every
                dup += int(n > 0 and not periodic)
        if not any(at[-1] <= c < end for c in g.answered + g.closed):
            open_n += 1
            # 答えた後に聞き直した物は、聞き直した時から数える
            again = max((c for c in g.answered + g.closed if c < end), default=None)
            since = min(t for t in at if again is None or t > again)
            if not followed and followup_due(since) < end:
                late.append(end - followup_due(since))
        done = min((a for a in g.answered if a >= at[0]), default=None)
        if done and start <= done < end:
            took.append(done - at[0])
    return {"delivered": delivered, "dup": dup, "open": open_n, "late": late, "took": took}


def outside_rows(route: str, groups: dict[str, Asked], start: datetime, end: datetime, is_test: bool) -> list[dict[str, Any]]:
    c = outside_counts(groups, start, end)
    return [
        row("dup_delivered", route, is_test, c["dup"], c["delivered"], ratio(c["dup"], c["delivered"]), partial="same_text_only"),
        row("followup_overdue", route, is_test, len(c["late"]), c["open"], hours(max(c["late"])) if c["late"] else 0, partial="no_followup_rule"),
        row("guard_answer_hours", route, is_test, len(c["took"]), None, hours(median(c["took"])) if c["took"] else None),
    ]


def orca_shown(end: datetime, run: dv.Runner = dv.orca_json, workers: int = 6) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    since = int((end - timedelta(days=7 + LOOKBACK_DAYS)).timestamp() * 1000)
    items = dv.list_items(run, since)
    with ThreadPoolExecutor(max(1, workers)) as ex:
        got = list(ex.map(lambda n: dv.item_events(run, n), sorted(items)))
    return [(it or items[n], ev) for (it, ev), n in zip(got, sorted(items))]


def orca_groups(shown: list[tuple[dict[str, Any], list[dict[str, Any]]]], now_ms: int, test_ids: set[int]) -> dict[bool, dict[str, Asked]]:
    out: dict[bool, dict[str, Asked]] = {False: {}, True: {}}
    for item, events in shown:
        events = sorted(events, key=lambda e: int(e.get("at") or 0))
        raws = [e for e in events if dv._is_ask(e)]
        states = dv.item_asks(item, events, now_ms)
        closed_item = from_ms(item.get("closedAt")) if item.get("status") in dv.CLOSED else None
        per_ask = []
        for e, st in zip(raws, states):
            keys = {}
            for q in ((e.get("data") or {}).get("ask") or {}).get("questions") or []:
                if isinstance(q, dict):
                    text = str(q.get("prompt") or "")
                    keys[text_key(str(item.get("number")), text, [(o or {}).get("label") for o in q.get("options") or []])] = text
            per_ask.append((from_ms(e.get("at")), st, keys))
        for n, (at, st, keys) in enumerate(per_ask):
            if at is None:
                continue
            for k, text in keys.items():
                test = k.startswith("ask:") and int(k[4:]) in test_ids
                g = out[test].setdefault(k, Asked(text))
                swapped = n > 0 and k in per_ask[n - 1][2] and per_ask[n - 1][1]["state"] == "superseded" and at - per_ask[n - 1][0] < SWAP
                if not (swapped and g.at):
                    g.at.append(at)
                if st["answered_at"]:
                    g.answered.append(from_ms(st["answered_at"]))
                elif st["state"] == "superseded" and k not in per_ask[n + 1][2]:
                    g.closed.append(per_ask[n + 1][0])
                if closed_item:
                    g.closed.append(closed_item)
    return out


def read_watch(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or wl.ledger_path()
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def watch_groups(recs: list[dict[str, Any]], shown: list[tuple[dict[str, Any], list[dict[str, Any]]]], test_ids: set[int]) -> dict[bool, dict[str, Asked]]:
    """まとめ待ちのまま取り下げた物は届いていないので数えない。アイテム側で答えた・閉じた物は、DM も終わったとみなす。"""
    sent: dict[str, dict[str, Any]] = {r["ask_id"]: r for r in recs if r.get("event") == "sent"}
    at: dict[str, list[datetime]] = {}
    answered: dict[str, list[datetime]] = {}
    closed: dict[str, list[datetime]] = {}
    for r in recs:
        aid, ev = r.get("ask_id"), r.get("event")
        if ev == "sent" and not r.get("queued"):
            at.setdefault(aid, []).append(parse_ts(r.get("posted_at")))
        elif ev == "digested":
            at.setdefault(aid, []).append(parse_ts(r.get("at")))
        elif ev == "answered":
            answered.setdefault(aid, []).append(parse_ts(r.get("at")))
        elif ev == "withdrawn":
            closed.setdefault(aid, []).append(parse_ts(r.get("at")))
    by_item = {str(it.get("number")): (it, ev) for it, ev in shown}
    out: dict[bool, dict[str, Asked]] = {False: {}, True: {}}
    for aid, r in sent.items():
        times = [t for t in at.get(aid, []) if t]
        if not times:
            continue
        item = str(r.get("item") or "")
        k = text_key(item, wl.ask_question(r), r.get("options") or [])
        test = item == "test" or (k.startswith("ask:") and int(k[4:]) in test_ids)
        g = out[test].setdefault(k, Asked(wl.ask_question(r)))
        g.at += times
        g.answered += [t for t in answered.get(aid, []) if t]
        g.closed += [t for t in closed.get(aid, []) if t]
        if test:
            continue
        if item in by_item:
            it, events = by_item[item]
            own = [from_ms(e.get("at")) for e in events if dv._is_owner_comment(e)]
            g.answered += [t for t in own if t and t >= min(times)][:1]
            if it.get("status") in dv.CLOSED and (c := from_ms(it.get("closedAt"))):
                g.closed.append(c)
        elif item.isdigit():
            g.closed.append(max(times))  # 読んだ範囲に無い＝その前に閉じて動いていないアイテム
    return out


# ---------------------------------------------------------------- AI 間の連絡

def inbox_messages(run: dv.Runner = dv.orca_json) -> list[dict[str, Any]]:
    ms = run(["orchestration", "inbox", "--full", "--limit", str(INBOX_LIMIT)]).get("messages")
    if not isinstance(ms, list) or not ms or len(ms) >= INBOX_LIMIT:
        raise RuntimeError("連絡の一覧が空か、上限まで来て途中で切れている")
    return ms


def link(texts: Iterable[str], known: set[int]) -> dict[int, int]:
    out: dict[int, int] = {}
    for t in texts:
        for i in ask_ids(t) & known:
            out[i] = out.get(i, 0) + 1
    return out


def mail_week(ms: list[dict[str, Any]], start: datetime, end: datetime) -> list[str] | None:
    """その週の AI 同士の連絡（Orca が自動で出す知らせは除く）。記録が週の頭まで無ければ None。"""
    at = [(parse_ts(m.get("created_at")), m) for m in ms]
    if min((t for t, _ in at if t), default=end) > start:
        return None
    return [f"{m.get('subject') or ''}\n{m.get('body') or ''}" for t, m in at
            if t and start <= t < end and not str(m.get("from_handle") or "").startswith("orca:")]


def slack_get(method: str, params: dict[str, Any], token: str) -> dict[str, Any]:
    req = urllib.request.Request(f"https://slack.com/api/{method}?{urllib.parse.urlencode(params)}", headers={"Authorization": f"Bearer {token}"})
    for n in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or n == 3:
                raise
            time.sleep(min(60, int(e.headers.get("Retry-After") or 30)))
    if not d.get("ok"):
        raise RuntimeError(f"slack {method}: {d.get('error')}")
    return d


def slack_pages(get: Callable[[str, dict[str, Any]], dict[str, Any]], method: str, params: dict[str, Any], max_pages: int = 30) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur = None
    for _ in range(max_pages):
        d = get(method, {**params, "limit": 100, **({"cursor": cur} if cur else {})})
        out += d.get("messages") or []
        cur = (d.get("response_metadata") or {}).get("next_cursor")
        if not cur:
            if d.get("has_more"):
                raise RuntimeError("続きがあるのに読めない")
            return out
    raise RuntimeError("ページが多すぎて途中で切れた")


def hub_threads(get: Callable[[str, dict[str, Any]], dict[str, Any]], channel: str, start: datetime, end: datetime, pause: float = 0.6) -> list[list[tuple[datetime, str]]]:
    """#ai-hub のスレッドごとの（時刻・文）。文は質問IDを拾うためだけに手元で使う。"""
    oldest = start - timedelta(days=HUB_ROOT_DAYS)
    roots = slack_pages(get, "conversations.history", {"channel": channel, "oldest": f"{oldest.timestamp():.6f}", "latest": f"{end.timestamp():.6f}"})
    if not roots:
        # 2026-12-26 に「ok・0件」が一度返った（すぐ後は161件）。毎日動く場所なので、0件は読めなかったとみなす
        raise RuntimeError("#ai-hub が0件（読めていない疑い）")
    out = []
    for m in roots:
        if m.get("reply_count") and float(m.get("latest_reply") or end.timestamp()) >= start.timestamp():
            time.sleep(pause)
            posts = slack_pages(get, "conversations.replies", {"channel": channel, "ts": m["ts"]})
        else:
            posts = [m]
        out.append([(datetime.fromtimestamp(float(p["ts"]), JST), json.dumps([p.get("text"), p.get("blocks"), p.get("attachments")], ensure_ascii=False)) for p in posts])
    return out


def hub_week(threads: list[list[tuple[datetime, str]]], known: set[int], start: datetime, end: datetime) -> tuple[int, dict[int, int]]:
    """（その週の投稿の数, 質問ID → 投稿の数）。スレッドのどこかに質問IDがあれば、そのスレッドの投稿は全部その質問の連絡。"""
    total, linked = 0, {}
    for th in threads:
        n = sum(1 for t, _ in th if start <= t < end)
        total += n
        for i in set().union(*(ask_ids(x) for _, x in th)) & known if n else ():
            linked[i] = linked.get(i, 0) + n
    return total, linked


def contact_rows(is_test: bool, ids: set[int], ops: dict[int, int], mail: dict[int, int] | str, hub: dict[int, int] | str) -> list[dict[str, Any]]:
    """③。mail・hub が文字列の時は、読めなかった理由。"""
    m = "ai_msgs_per_question"
    if not ids:
        return [] if is_test else [row(m, r, is_test, unmeasured="ledger_not_live") for r in ("ledger", "orca_mail", "ai_hub", "all")]
    got = {"ledger": ops, "orca_mail": mail, "ai_hub": hub}
    active = {i for v in got.values() if isinstance(v, dict) for i in v if i in ids}
    why = {"ledger": "lookups_not_logged", "orca_mail": "id_only", "ai_hub": "id_only"}
    out, total = [], 0
    for r, v in got.items():
        if isinstance(v, str):
            out.append(row(m, r, is_test, unmeasured=v))
            continue
        n = sum(c for i, c in v.items() if i in ids)
        total += n
        out.append(row(m, r, is_test, n, len(active), round(n / len(active), 2) if active else None, partial=why[r]))
    missing = any(isinstance(v, str) for v in got.values())
    out.append(row(m, "all", is_test, unmeasured="route_missing") if missing
               else row(m, "all", is_test, total, len(active), round(total / len(active), 2) if active else None, partial="id_only"))
    return out


# ---------------------------------------------------------------- 集める

def _try(name: str, errors: dict[str, str], f: Callable[[], Any]) -> Any:
    try:
        return f()
    except Exception as e:  # 読めない経路だけを未計測にする
        errors[name] = f"{type(e).__name__}: {e}"[:160]
        return None


def build(ws: date, *, ledger: tuple[list, list] | None, shown: list | None, watch: list | None,
          mail: list | None, hub: list | None, now_ms: int) -> list[dict[str, Any]]:
    """読めた物（None＝読めなかった）から、その週の全部の行を作る。"""
    start, end = bounds(ws)
    rows: list[dict[str, Any]] = []
    asks, sends = ledger or ([], [])
    test_ids = {int(a["id"]) for a in asks if a["is_test"]}
    og = orca_groups(shown, now_ms, test_ids) if shown is not None else None
    wg = watch_groups(watch, shown, test_ids) if watch is not None and shown is not None else None
    texts = mail_week(mail, start, end) if mail is not None else None
    for t in (False, True):
        if ledger is None:
            rows += [row(m, "ledger", t, unmeasured="ledger_unreadable")
                     for m in ("dup_delivered", "followup_overdue", "guard_expired_unasked", "guard_answer_overdue", "guard_answer_hours")]
            rows += [row("ai_msgs_per_question", r, t, unmeasured="ledger_unreadable") for r in ("ledger", "orca_mail", "ai_hub", "all")]
        else:
            rows += ledger_rows(asks, sends, start, end, t)
            ids = {int(a["id"]) for a in asks if bool(a["is_test"]) == t and (parse_ts(a["created_at"]) or end) < end}
            ops = {i: n for i, n in ledger_ops(asks, sends, start, end).items() if i in ids}
            m_in = "orca_unreadable" if mail is None else "history_short" if texts is None else link(texts, ids)
            h_in = "slack_unreadable" if hub is None else hub_week(hub, ids, start, end)[1]
            rows += contact_rows(t, ids, ops, m_in, h_in)
        for route, g, why in (("watch_dm", wg, "watch_unreadable" if watch is None else "orca_unreadable"), ("orca_item", og, "orca_unreadable")):
            if g is None:
                rows += [row(m, route, t, unmeasured=why) for m in ("dup_delivered", "followup_overdue", "guard_answer_hours")]
            elif not t or g[t]:
                rows += outside_rows(route, g[t], start, end, t)
    rows.append(row("dup_delivered", "slack_mention", False, unmeasured="not_a_question_mark"))
    rows.append(row("dup_delivered", "direct_chat", False, unmeasured="no_record"))
    rows.append(row("ai_msgs_total", "orca_mail", False, unmeasured="orca_unreadable" if mail is None else "history_short") if texts is None
                else row("ai_msgs_total", "orca_mail", False, len(texts)))
    rows.append(row("ai_msgs_total", "ai_hub", False, unmeasured="slack_unreadable") if hub is None
                else row("ai_msgs_total", "ai_hub", False, hub_week(hub, set(), start, end)[0], partial="old_threads_missed"))
    rows.append(row("guard_missed_check", "review", False, unmeasured="needs_person"))
    return [{**r, "week_start": ws.isoformat()} for r in rows]


# ---------------------------------------------------------------- Supabase

def client() -> Any:
    from supabase import create_client

    url, key = (os.environ.get(k, "").strip() for k in ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY"))
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def read_all(sb: Any, table: str, cols: str, size: int = 1000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        d = sb.table(table).select(cols).order("id").range(len(out), len(out) + size - 1).execute().data
        out += d
        if len(d) < size:
            return out


def read_ledger(sb: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """数えるための列だけ（要旨・答え・参照は読まない）。"""
    return (read_all(sb, "ask_ledger", "id,theme,target,qtype,status,created_at,expires_at,answer_due_at,answered_at,valid_until,hold_until,cleared_by,is_test"),
            read_all(sb, "ask_ledger_sends", "id,ask_id,kind,status,started_at,finished_at"))


def saved(sb: Any, weeks: list[date]) -> list[dict[str, Any]]:
    return sb.table(TABLE).select("*").eq("topic", TOPIC).in_("week_start", [w.isoformat() for w in weeks]).execute().data


def is_due(rows: list[dict[str, Any]]) -> bool:
    """まだ数えていない週か、読めなかった経路が残る週。"""
    return not rows or any(r["state"] == "unmeasured" and r.get("reason") in RETRY for r in rows)


def ident(r: dict[str, Any]) -> tuple:
    return (r["metric"], r["route"], bool(r["is_test"]))


def to_write(new: list[dict[str, Any]], old: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """取れていた数を、後から「未計測」で消さない（読めなかった日・人が入れた件数を守る）。"""
    have = {ident(r) for r in old if r["state"] != "unmeasured"}
    return [r for r in new if r["state"] != "unmeasured" or ident(r) not in have]


def upsert(sb: Any, rows: list[dict[str, Any]], now: datetime) -> None:
    sb.table(TABLE).upsert([{**r, "counted_at": now.isoformat()} for r in rows], on_conflict="topic,week_start,metric,route,is_test").execute()


# ---------------------------------------------------------------- 表示と前週比

def num(v: float | None) -> str:
    return "—" if v is None else f"{v:g}"


def show(r: dict[str, Any] | None) -> str:
    if r is None or r["state"] == "unmeasured":
        return "未計測"
    n, d, v, m = r["numerator"], r["denominator"], r["value"], r["metric"]
    if m == "dup_delivered":
        return f"{n}件／届いた{d}件" + (f"（{v * 100:.1f}%）" if v is not None else "")
    if m in ("followup_overdue", "guard_answer_overdue"):
        return f"{n}件／待ち{d}件" + (f"・最長{num(v)}時間" if n else "")
    if m == "ai_msgs_per_question":
        return f"1件あたり{num(v)}・総数{n}（質問{d}件）"
    if m == "guard_answer_hours":
        return f"{num(v)}時間（答え{n}件）"
    return f"{n}件"


def compare(cur: dict[str, Any] | None, prev: dict[str, Any] | None) -> int | None:
    """1＝増えた（悪い）・0＝同じ・-1＝減った・None＝比べられない。率や1件あたりだけでなく、件数も見る。"""
    if not cur or not prev or "unmeasured" in (cur["state"], prev["state"]):
        return None
    if cur["metric"] == "dup_delivered" or cur["metric"] == "ai_msgs_per_question":
        a, b = cur["value"], prev["value"]
    elif cur["metric"] == "guard_answer_hours":
        a, b = cur["value"], prev["value"]
    else:
        a, b = (cur["numerator"], cur["value"] or 0), (prev["numerator"], prev["value"] or 0)
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def verdict(metric: str, route: str, cur: dict[tuple, dict], prev: dict[tuple, dict]) -> str:
    """改善と数えてよいか。歯止めが1つでも増えたら数えない。確認漏れが未記入なら決めない。"""
    c = compare(cur.get((metric, route, False)), prev.get((metric, route, False)))
    if c is None:
        return "比べられない"
    if c >= 0:
        return "増えた" if c else "同じ"
    guards = [k for k in cur if k[0].startswith("guard_") and not k[2]]
    worse = [k for k in guards if compare(cur[k], prev.get(k)) == 1]
    if worse:
        return "減ったが、歯止めが増えたので改善と数えない（" + "・".join(f"{METRIC_LABEL[k[0]][5:]}／{ROUTE_LABEL[k[1]]}" for k in worse) + "）"
    k = ("guard_missed_check", "review", False)
    if compare(cur.get(k), prev.get(k)) is None:
        return "減った（確認漏れの件数が2週そろうまで、改善かは決めない）"
    return "改善"


def report(ws: date, rows: list[dict[str, Any]]) -> str:
    prev_ws = ws - timedelta(days=7)
    by = {w: {ident(r): r for r in rows if str(r["week_start"]) == w.isoformat()} for w in (ws, prev_ws)}
    cur, prev = by[ws], by[prev_ws]
    out = [f"質問の KPI {ws:%-m/%-d}〜{ws + timedelta(days=6):%-m/%-d}（前週 {prev_ws:%-m/%-d}〜{'' if prev else '・記録なし'}）"]
    if not cur:
        return out[0] + "\nこの週はまだ数えていない（0件ではない）"
    for test in (False, True):
        part = {k: r for k, r in cur.items() if k[2] == test}
        if not part:
            continue
        out.append("■ 試しの行（本番の数に入れない）" if test else "■ 本番")
        for m, label in METRIC_LABEL.items():
            for k, r in sorted(((k, r) for k, r in part.items() if k[0] == m), key=lambda x: list(ROUTE_LABEL).index(x[0][1])):
                line = f"- {label}／{ROUTE_LABEL[k[1]]}: {show(r)}"
                if not test:
                    line += f" ← 前週 {show(prev.get(k))}"
                    if m in MAIN and r["state"] != "unmeasured":
                        line += f" → {verdict(m, k[1], cur, prev)}"
                out.append(line + (f"［{r['note']}］" if r.get("note") else ""))
    return "\n".join(out)


# ---------------------------------------------------------------- 入口

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", type=date.fromisoformat, help="週の頭の土曜（既定は済んだ直近の週）")
    ap.add_argument("--push", action="store_true", help="数を表に書く")
    ap.add_argument("--if-due", action="store_true", help="その週をもう数え終えていれば何もしない")
    ap.add_argument("--report", action="store_true", help="表を読んで前週比を出す（数え直さない）")
    ap.add_argument("--missed", type=int, metavar="N", help="聞くべきだったのに聞かなかった件数を書く")
    a = ap.parse_args(argv)
    now = datetime.now(JST)
    ws = a.week or last_closed_week(now)
    if ws != week_of(ws) or ws > last_closed_week(now):
        ap.error("--week は済んだ週の頭の土曜")
    if a.missed is not None and a.missed < 0:
        ap.error("--missed は 0 以上")
    wl.load_private_env()
    errors: dict[str, str] = {}
    sb = _try("supabase", errors, client)
    if a.report or a.missed is not None or a.if_due or a.push:
        if sb is None:
            print(f"表に接続できない（{errors['supabase']}）", file=sys.stderr)
            return 2
        try:
            old = saved(sb, [ws, ws - timedelta(days=7)])
        except Exception as e:
            print(f"表を読めない（{type(e).__name__}: {e}）"[:200], file=sys.stderr)
            return 2
        this = [r for r in old if str(r["week_start"]) == ws.isoformat()]
        if a.missed is not None:
            upsert(sb, [{**row("guard_missed_check", "review", False, a.missed), "week_start": ws.isoformat()}], now)
            print(f"{ws} の確認漏れを {a.missed}件 と書いた")
            return 0
        if a.report:
            print(report(ws, old))
            return 0 if this else 1
        if a.if_due and not is_due(this):
            print(f"{ws} の週は数え終えている")
            return 0
    else:
        this = []

    _, end = bounds(ws)
    start = end - timedelta(days=7)
    token, channel = os.environ.get("SLACK_BOT_TOKEN", "").strip(), os.environ.get(HUB_CHANNEL_ENV, "").strip()

    def hub() -> list:
        if not token or not channel:
            raise RuntimeError("Slack の読み取りの設定が無い")
        return hub_threads(lambda m, p: slack_get(m, p, token), channel, start, end)

    # 時間のかかる読み取り（Orca のアイテムと #ai-hub）は並べて読む
    reads = {"ledger": lambda: read_ledger(sb), "orca": lambda: orca_shown(end), "watch": read_watch, "mail": inbox_messages, "hub": hub}
    if sb is None:
        reads.pop("ledger")
    with ThreadPoolExecutor(len(reads)) as ex:
        got = {k: f.result() for k, f in {k: ex.submit(_try, k, errors, f) for k, f in reads.items()}.items()}
    rows = build(ws, ledger=got.get("ledger"), shown=got["orca"], watch=got["watch"], mail=got["mail"], hub=got["hub"],
                 now_ms=int(now.timestamp() * 1000))
    print(report(ws, rows))
    for k, v in errors.items():
        print(f"# 読めなかった: {k} {v}", file=sys.stderr)
    if a.push:
        w = to_write(rows, this)
        upsert(sb, w, now)
        print(f"{len(w)}行を書いた")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
