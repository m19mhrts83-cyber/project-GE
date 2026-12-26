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
Slack・メールへは何も送らない（公開チャンネルを読むだけ）。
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
HUB_YAML = Path(__file__).resolve().parents[1] / "config" / "slack_ai_team_hub.yaml"
TABLE = "kpi_weekly_counts"
TOPIC = "question"
LOOKBACK_DAYS = 35  # 重複を見つけるためにさかのぼる日数（外の経路）
INBOX_LIMIT = 50_000
HUB = "hub"
SIGNAL_CHANNELS = {"hub": "#ai-hub", "consult": "#consult", "report": "#report", "ops": "#ops", "deal": "#deal"}  # 🔁 を拾う所（ID は config/slack_ai_team_hub.yaml）
BUSY = ("hub", "consult", "report")  # 毎日動く場所。0件なら読めなかったとみなす
SIGNAL = "repeat"  # 🔁
# 松野さんの短い返事のうち、重複を示す言い回し（一覧と限界は docs 81_）。空白を詰めて見る
SAID_MAX = 80
_DID = r"(?:答え|回答し|返事し|返信し|返し|言い|言っ|伝え|話し)(?:まし)?(?:た|て(?:い)?(?:る|ます))"
SAID_RE = re.compile("|".join((
    rf"(?:前に|前にも|前も|以前|以前も|もう|既に|すでに|さっき|さっきも|先ほど|先ほども){_DID}",
    r"(?:前にも|前も|以前も|さっきも|先ほども)(?:聞|きい|見|来)",
    r"(?:前に|以前|さっき|先ほど)(?:聞い|きい|聞か)(?:た|れ)",
    r"(?:ここ|そこ|こっち|別の(?:所|ところ|場所))で(?:も)?見(?:た|まし)",
    r"(?:また|何度も|何回も|2回|二回|2度|二度)(?:も)?同じ",
    r"同じ(?:質問|確認|内容|こと|メッセージ|もの)(?:を|が|も)?(?:また|何度|何回|2回|二回|2度|二度|繰り返|くり返|来て|きて)",
    r"(?:何度|何回|2回|二回|2度|二度)も?(?:聞|きか|来て|きて|送られ|届)",
    r"(?:重複|ダブ[っり]|かぶ[っり])(?!.{0,4}(?:防|避|しない|ない|なし|無|排除|チェック|確認して|を見|の仕組))",
)))
BY_AI_RE = re.compile(r"使用して送信されました|^[【\[]|より[)）】]")  # 松野さんの名前で AI が書いた投稿
HUB_ROOT_DAYS = 14  # 週より前に立ったスレッドへの返信を拾うためにさかのぼる日数
SWAP = timedelta(minutes=10)  # needs-you の札を、答えの前にこの間に差し替えた物は、届いたのは1回
PERIODIC = (("今日", 1), ("今週", 6), ("今月", 27))  # 定例の質問: この日数が空いていれば、同じ文でも別の質問
ASK_ID_RE = re.compile(r"質問ID\s*[=:]?\s*(\d{1,9})")

# 断り書き（reason → 画面に出す文）。ここに無い文は表に書かない
NOTES = {
    "ledger_not_live": "台帳に本番の質問がまだ無い",
    "ledger_unreadable": "台帳を読めなかった",
    "send_unknown": "届いたか不明の送信が残る",
    "lookups_not_logged": "照会の回数は入れない",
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
    "signal_only": "松野さんの合図が付いた分だけ。0件でも、重複が無かったとは言えない",
    "signal_routes_missing": "読めた経路の合図だけ。未計測の経路は入らない",
    "signal_unreadable": "Slack のどこかのチャンネルを読めなかった",
    "marks_unreadable": "重複の印を読めなかった",
    "dm_not_readable": "判断DMの 🔁 を読む権限が無く、印もまだ無い",
    "no_mark_yet": "AI が書いた印がまだ無い",
    "lookups_unreadable": "照会の記録を読めなかった",
    "no_lookup_yet": "照会の記録がまだ無い",
    "no_candidate_list": "候補の一覧を、送る側と別に残す仕組みがまだ無い",
    "no_denominator": "候補数が未計測なので、割合は出さない",
    "listed_runs_only": "候補の一覧を残した回だけ",
    "dm_and_item_only": "判断DMと needs-you で届いた質問だけ。直接の会話は入らない",
}
RETRY = {"lookups_unreadable", "signal_unreadable", "marks_unreadable", "ledger_unreadable", "orca_unreadable", "slack_unreadable", "watch_unreadable", "route_missing"}
ROUTE_LABEL = {
    "ledger": "台帳", "watch_dm": "判断を聞くDM", "orca_item": "Orca の needs-you", "slack_mention": "Slack の松野さん宛て",
    "direct_chat": "各AIとの直接の会話", "orca_mail": "Orca の連絡", "ai_hub": "#ai-hub", "slack_channel": "Slack の公開チャンネル", "all": "合計", "review": "土曜の見直し",
}
METRIC_LABEL = {
    "dup_delivered": "① 本人に届いた重複質問", "dup_signal": "合図で見つかった重複", "dup_signal_unlogged": "合図で見つかった重複のうち、台帳に記録なし（決まりの漏れ）",
    "followup_overdue": "② フォロー期限を過ぎた未回答",
    "ai_msgs_per_question": "③ 質問1件あたりの AI 間連絡", "ai_msgs_total": "③ 参考: AI 間連絡の全体",
    "guard_missed_check": "歯止め: 聞くべきだったのに聞かなかった", "guard_expired_unasked": "歯止め: 担当を取ったまま聞かずに期限切れ",
    "guard_answer_overdue": "歯止め: 回答期限を過ぎた未回答", "guard_answer_hours": "歯止め: 答えが出るまでの時間（中央値）",
}
# 聞く前の照会の照合（実行の種類ごと）。route に実行の種類を入れる
RUN_LABEL = {"morning_brief": "朝のまとめ", "patrol": "見回り", "scheduled": "ほかの定時", "adhoc": "その都度", "unknown": "種類が不明"}
RUN_METRIC = {"run_candidates": "候補", "run_looked": "送信前の照会", "run_sent": "実際の送信", "run_matched": "台帳の送信記録と一致", "run_late": "急ぎの事後登録"}
CANDIDATES = Path(__file__).resolve().parents[1] / ".jarvis_state" / "ask_candidates.jsonl"
MAIN = ("dup_delivered", "followup_overdue", "ai_msgs_per_question")


# ---------------------------------------------------------------- 時刻と週

def parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(v).replace("Z", "+00:00"))
        d = datetime.fromisoformat(re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), s))  # DB の小数は桁が半端（Python 3.9 は 3・6桁だけ）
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


def slack_threads(get: Callable[[str, dict[str, Any]], dict[str, Any]], channel: str, start: datetime, end: datetime, busy: bool = True, pause: float = 0.6) -> list[list[dict[str, Any]]]:
    """1つのチャンネルのスレッドごとの投稿（そのまま）。start より後に返信のあるスレッドだけ、返信まで読む。"""
    oldest = start - timedelta(days=HUB_ROOT_DAYS)
    roots = slack_pages(get, "conversations.history", {"channel": channel, "oldest": f"{oldest.timestamp():.6f}", "latest": f"{end.timestamp():.6f}"})
    if not roots and busy:
        # 2026-12-26 に「ok・0件」が一度返った（すぐ後は161件）。毎日動く場所なので、0件は読めなかったとみなす
        raise RuntimeError("0件（読めていない疑い）")
    out = []
    for m in roots:
        if m.get("reply_count") and float(m.get("latest_reply") or end.timestamp()) >= start.timestamp():
            time.sleep(pause)
            out.append(slack_pages(get, "conversations.replies", {"channel": channel, "ts": m["ts"]}))
        else:
            out.append([m])
    return out


def post_at(p: dict[str, Any]) -> datetime:
    return datetime.fromtimestamp(float(p["ts"]), JST)


def post_text(p: dict[str, Any]) -> str:
    return json.dumps([p.get("text"), p.get("blocks"), p.get("attachments")], ensure_ascii=False)


def hub_threads(threads: list[list[dict[str, Any]]]) -> list[list[tuple[datetime, str]]]:
    """スレッドごとの（時刻・文）。文は質問IDを拾うためだけに手元で使う。"""
    return [[(post_at(p), post_text(p)) for p in th] for th in threads]


def hub_week(threads: list[list[tuple[datetime, str]]], known: set[int], start: datetime, end: datetime) -> tuple[int, dict[int, int]]:
    """（その週の投稿の数, 質問ID → 投稿の数）。スレッドのどこかに質問IDがあれば、そのスレッドの投稿は全部その質問の連絡。"""
    total, linked = 0, {}
    for th in threads:
        n = sum(1 for t, _ in th if start <= t < end)
        total += n
        for i in set().union(*(ask_ids(x) for _, x in th)) & known if n else ():
            linked[i] = linked.get(i, 0) + n
    return total, linked


# ---------------------------------------------------------------- 松野さんの合図（🔁・「重複」の一言）

def says_dup(text: str) -> bool:
    """松野さんの短い返事が「重複」を示すか。引用・宛先・URL は外して見る。長い文は、話題が混じるので見ない。"""
    raw = re.sub(r"(?m)^\s*(?:>|&gt;).*$", "", text or "")
    raw = unicodedata.normalize("NFKC", re.sub(r"<[^>]*>", "", raw)).strip()
    if BY_AI_RE.search(raw):
        return False
    s = re.sub(r"\s+", "", raw)
    return 0 < len(s) <= SAID_MAX and SAID_RE.search(s) is not None


def signals(channel: str, threads: list[list[dict[str, Any]]], owner: str) -> list[dict[str, Any]]:
    """松野さんが 🔁 を付けたか、短い返事で重複と言った、ボットの投稿。残すのはチャンネル・時刻・ボット名・質問ID だけ（文は残さない）。

    返事の相手は、同じスレッドでその直前にあるボットの投稿。同じ投稿に両方あっても、何度言っても1件。
    """
    out: dict[str, dict[str, Any]] = {}
    for p in (p for th in threads for p in th):
        if p.get("bot_id") and any(x.get("name") == SIGNAL and owner in (x.get("users") or []) for x in p.get("reactions") or []):
            bot = p.get("username") or (p.get("bot_profile") or {}).get("name") or "名前なし"
            out[p["ts"]] = {"channel": channel, "at": post_at(p), "bot": str(bot), "ids": ask_ids(post_text(p)), "how": "🔁"}
    for th in threads:
        last, ids = None, set()
        for p in sorted(th, key=lambda x: float(x["ts"])):
            if p.get("bot_id"):
                last, ids = p, ids | ask_ids(post_text(p))
            elif last and p.get("user") == owner and last["ts"] not in out and says_dup(p.get("text") or ""):
                bot = last.get("username") or (last.get("bot_profile") or {}).get("name") or "名前なし"
                out[last["ts"]] = {"channel": channel, "at": post_at(last), "bot": str(bot), "ids": set(ids), "how": "返事"}
    return [out[k] for k in sorted(out)]


def signal_rows(found: list[dict[str, Any]] | None, marks: list[dict[str, Any]] | None, live: set[int] | None,
                start: datetime, end: datetime, old: dict[tuple, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """合図で見つかった重複と、そのうち台帳に記録の無い物。live は台帳の本番の質問ID（None＝台帳を読めない）。

    読めない経路・まだ印の無い経路は 0 にせず未計測。old はもう書いてある同じ週の行（数え直しで減らさない）。
    """
    got: dict[str, tuple[int, int] | str] = {}
    if found is None:
        got["slack_channel"] = "signal_unreadable"
    else:
        mine = [f for f in found if start <= f["at"] < end]
        got["slack_channel"] = (len(mine), sum(1 for f in mine if not f["ids"] & (live or set())))
    for route, place, why in (("watch_dm", "slack_dm", "dm_not_readable"), ("direct_chat", "direct_chat", "no_mark_yet")):
        # 印が1つも無い間は「合図が無かった」のか「AI が書いていない」のか分からない
        at_place = [m for m in marks or [] if m["place"] == place and not m["is_test"] and (parse_ts(m["said_at"]) or end) < end]
        mine = [m for m in at_place if parse_ts(m["said_at"]) >= start]
        got[route] = "marks_unreadable" if marks is None else (len(mine), sum(1 for m in mine if m["ask_id"] is None)) if at_place else why
    for route in got if old else ():
        was = [old.get((m, route, False)) for m in ("dup_signal", "dup_signal_unlogged")]
        if was[0] and was[0]["state"] != "unmeasured":
            kept = (was[0]["numerator"], (was[1] or {}).get("numerator") or 0)
            got[route] = kept if isinstance(got[route], str) or kept[0] > got[route][0] else got[route]
    # 台帳に本番の質問がまだ無い間は、「記録なし」を決まりの漏れと数えない
    no_ledger = "ledger_unreadable" if live is None else None if live else "ledger_not_live"
    out = []
    for route, v in got.items():
        if isinstance(v, str):
            out += [row(m, route, False, unmeasured=v) for m in ("dup_signal", "dup_signal_unlogged")]
            continue
        out.append(row("dup_signal", route, False, v[0], partial="signal_only"))
        out.append(row("dup_signal_unlogged", route, False, unmeasured=no_ledger) if no_ledger else row("dup_signal_unlogged", route, False, v[1], v[0], partial="signal_only"))
    read = [v for v in got.values() if not isinstance(v, str)]
    if not read:
        return out + [row(m, "all", False, unmeasured="route_missing") for m in ("dup_signal", "dup_signal_unlogged")]
    why = "signal_only" if len(read) == len(got) else "signal_routes_missing"
    n, un = sum(v[0] for v in read), sum(v[1] for v in read)
    return out + [row("dup_signal", "all", False, n, partial=why),
                  row("dup_signal_unlogged", "all", False, unmeasured=no_ledger) if no_ledger else row("dup_signal_unlogged", "all", False, un, n, partial=why)]


# ---------------------------------------------------------------- 聞く前の照会の照合（実行の種類ごと）

def read_candidates(path: Path | None = None) -> list[dict[str, Any]]:
    """候補の一覧。1回の実行=1行 {"at","run_kind","candidates":[ID…],"is_test"}。候補が無かった回は空の一覧。ファイルが無ければ [] （＝どの種類も未計測）。

    書くのは候補を作るプログラムだけ。聞く AI が自分で書いた数は、送る側から独立していないので使わない。
    """
    p = path or CANDIDATES
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()] if p.exists() else []


def sent_questions(groups: Iterable[dict[str, Asked]], start: datetime, end: datetime) -> tuple[set[int], int]:
    """（質問ID つきで届いた質問, 質問ID なしで届いた質問の数）。質問ID が同じなら、DM と needs-you の両方に出ても1件。"""
    keys = [k for g in groups for k, a in g.items() if any(start <= t < end for t in a.at)]
    return {int(k[4:]) for k in keys if k.startswith("ask:")}, sum(1 for k in keys if not k.startswith("ask:"))


def run_rows(lookups: list[dict[str, Any]] | None, listed: list[dict[str, Any]] | None, ledger: tuple[list, list] | None,
             groups: list[dict[str, Asked]] | None, start: datetime, end: datetime, is_test: bool) -> list[dict[str, Any]]:
    """groups は判断DM と needs-you の届いた記録（None＝読めない経路がある）。"""
    asks, sends = ledger or ([], [])
    mine = {int(a["id"]): a for a in asks if bool(a["is_test"]) == is_test}
    ever = [x for x in lookups or [] if bool(x["is_test"]) == is_test and (parse_ts(x["at"]) or end) < end]
    week = [x for x in ever if parse_ts(x["at"]) >= start]
    runs = [x for x in listed or [] if bool(x.get("is_test")) == is_test and (t := parse_ts(x.get("at"))) and start <= t < end]
    if is_test and not (week or runs):
        return []
    ok = [x for x in week if x["action"] in ("ask_ok", "wait", "use_previous")]
    # 候補の ID は、担当を取る時の request_id と同じ値にする決まり。これで質問ID → 実行の種類 が分かる
    kind_of = {(x["agent"], x["candidate_id"]): x["run_kind"] for x in ever if x["candidate_id"]}
    first: dict[int, datetime] = {}
    recorded = set()
    for s in sends:
        if s["status"] == "sent" and int(s["ask_id"]) in mine:
            recorded.add(int(s["ask_id"]))
            if s["kind"] == "first":
                first[int(s["ask_id"])] = parse_ts(s["started_at"])
    sent_at = {(a.get("holder"), a["request_id"]): first[i] for i, a in mine.items() if a.get("request_id") and i in first}

    def before(x: dict[str, Any]) -> bool:
        t = sent_at.get((x["agent"], x["candidate_id"])) if x["candidate_id"] else None
        return not x["after_send"] and (t is None or parse_ts(x["at"]) <= t)

    with_id, no_id = sent_questions(groups or [], start, end)
    kind_sent = {i: kind_of.get((mine[i].get("holder"), mine[i].get("request_id")), "unknown") if i in mine else "unknown" for i in with_id}
    out, total = [], {m: 0 for m in RUN_METRIC}
    listed_all = True
    for k in RUN_LABEL:
        mine_runs = [r for r in runs if r.get("run_kind") == k]
        cand = {str(c) for r in mine_runs for c in r.get("candidates") or []}
        looked_ids = {x["candidate_id"] for x in ok if x["run_kind"] == k and x["candidate_id"] and before(x)}
        loose = sum(1 for x in ok if x["run_kind"] == k and not x["candidate_id"] and before(x))
        late = [x for x in week if x["run_kind"] == k and x["after_send"]]
        n_late = len({x["candidate_id"] for x in late if x["candidate_id"]}) + sum(1 for x in late if not x["candidate_id"])
        if mine_runs:
            out.append(row("run_candidates", k, is_test, len(cand), partial="listed_runs_only"))
            total["run_candidates"] += len(cand)
        else:
            listed_all = False
            out.append(row("run_candidates", k, is_test, unmeasured="no_candidate_list"))
        why = "lookups_unreadable" if lookups is None else "no_lookup_yet" if not ever else None
        if why:
            out += [row(m, k, is_test, unmeasured=why) for m in ("run_looked", "run_late")]
        else:
            n = len(looked_ids & cand) if mine_runs else len(looked_ids) + loose
            out.append(row("run_looked", k, is_test, n, len(cand), ratio(n, len(cand)), partial="listed_runs_only") if mine_runs
                       else row("run_looked", k, is_test, n, partial="no_denominator"))
            out.append(row("run_late", k, is_test, n_late))
            total["run_looked"] += n
            total["run_late"] += n_late
        # 届いた質問の種類は、質問ID → 台帳 → 照会の記録 とたどって決める。たどれない物は「種類が不明」
        why = "route_missing" if groups is None else "ledger_unreadable" if ledger is None else None
        why = why or (None if k == "unknown" else "ledger_not_live" if not mine else "no_lookup_yet" if not ever else None)
        ids = {i for i, v in kind_sent.items() if v == k}
        n = len(ids) + (no_id if k == "unknown" else 0)
        if why:
            out += [row(m, k, is_test, unmeasured=why) for m in ("run_sent", "run_matched")]
            continue
        out.append(row("run_sent", k, is_test, n, partial="dm_and_item_only"))
        out.append(row("run_matched", k, is_test, len(ids & recorded), n, ratio(len(ids & recorded), n), partial="dm_and_item_only") if mine
                   else row("run_matched", k, is_test, unmeasured="ledger_not_live"))
        total["run_sent"] += n
        total["run_matched"] += len(ids & recorded)
    # 合計。候補は、全部の種類で一覧がそろった時だけ
    by = {(r["metric"], r["route"]): r for r in out}
    for m in RUN_METRIC:
        base = by[(m, "unknown")]
        if m == "run_candidates" and not listed_all:
            out.append(row(m, "all", is_test, unmeasured="no_candidate_list"))
        elif base["state"] == "unmeasured":
            out.append(row(m, "all", is_test, unmeasured=base["reason"]))
        elif m == "run_looked":
            d = total["run_candidates"] if listed_all else None
            out.append(row(m, "all", is_test, total[m], d, ratio(total[m], d) if d else None, partial="listed_runs_only" if listed_all else "no_denominator"))
        elif m == "run_matched":
            out.append(row(m, "all", is_test, total[m], total["run_sent"], ratio(total[m], total["run_sent"]), partial="dm_and_item_only"))
        else:
            out.append(row(m, "all", is_test, total[m], partial=base["reason"]))
    return out


def run_lines(part: dict[tuple, dict[str, Any]], test: bool) -> list[str]:
    """実行の種類ごとに1行。候補0は「対象なし」、取れない物は「未計測」。急ぎの事後登録は最後に分けて書く。"""
    out = []
    for k, label in {**RUN_LABEL, "all": "合計"}.items():
        r = {m: part.get((m, k, test)) for m in RUN_METRIC}
        if not any(r.values()):
            continue

        def cell(m: str) -> str:
            x = r[m]
            return "未計測" if x is None or x["state"] == "unmeasured" else "対象なし" if m == "run_candidates" and x["numerator"] == 0 else f"{x['numerator']}件"
        notes = list(dict.fromkeys(x["note"] for x in r.values() if x and x.get("note")))
        rate = r["run_looked"]["value"] if r["run_looked"] else None
        out.append(f"- {label}: " + "・".join(f"{RUN_METRIC[m]} {cell(m)}" for m in ("run_candidates", "run_looked", "run_sent", "run_matched"))
                   + (f"・照会率{rate * 100:.0f}%" if rate is not None else "") + f"｜急ぎの事後登録 {cell('run_late')}" + (f"［{'／'.join(notes)}］" if notes else ""))
    return out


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


def channel_id(name: str) -> str:
    import yaml  # selenium_env にある

    return str(yaml.safe_load(HUB_YAML.read_text(encoding="utf-8"))["channels"][name]["id"])


def live_ids(ledger: tuple[list, list] | None) -> set[int] | None:
    return None if ledger is None else {int(a["id"]) for a in ledger[0] if not a["is_test"]}


def build(ws: date, *, ledger: tuple[list, list] | None, shown: list | None, watch: list | None,
          mail: list | None, hub: list | None, now_ms: int, found: list | None = None, marks: list | None = None,
          lookups: list | None = None, listed: list | None = None) -> list[dict[str, Any]]:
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
        rows += run_rows(lookups, listed, ledger, None if wg is None or og is None else [wg[t], og[t]], start, end, t)
    rows.append(row("dup_delivered", "slack_mention", False, unmeasured="not_a_question_mark"))
    rows.append(row("dup_delivered", "direct_chat", False, unmeasured="no_record"))
    rows += signal_rows(found, marks, live_ids(ledger), start, end)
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
    return (read_all(sb, "ask_ledger", "id,theme,target,qtype,status,holder,request_id,created_at,expires_at,answer_due_at,answered_at,valid_until,hold_until,cleared_by,is_test"),
            read_all(sb, "ask_ledger_sends", "id,ask_id,kind,status,started_at,finished_at"))


def read_marks(sb: Any) -> list[dict[str, Any]]:
    return read_all(sb, "ask_ledger_dup_marks", "id,ask_id,place,said_at,is_test")


def read_lookups(sb: Any) -> list[dict[str, Any]]:
    return read_all(sb, "ask_ledger_lookups", "id,agent,run_kind,candidate_id,action,after_send,is_test,at")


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
        apart = []  # 未計測の経路は、数の列に混ぜずに後ろへ分ける（台帳・合計・歯止めは主の数なので残す）
        for m, label in METRIC_LABEL.items():
            for k, r in sorted(((k, r) for k, r in part.items() if k[0] == m), key=lambda x: list(ROUTE_LABEL).index(x[0][1])):
                line = f"- {label}／{ROUTE_LABEL[k[1]]}: {show(r)}"
                if r["state"] == "unmeasured" and k[1] not in ("ledger", "all", "review") and not m.startswith("guard_"):
                    if m != "dup_signal_unlogged" or part[("dup_signal", k[1], test)]["state"] != "unmeasured":  # 経路ごと未計測なら1回だけ
                        apart.append(f"{line}［{r['note']}］")
                    continue
                if not test:
                    line += f" ← 前週 {show(prev.get(k))}"
                    if m in MAIN and r["state"] != "unmeasured":
                        line += f" → {verdict(m, k[1], cur, prev)}"
                out.append(line + (f"［{r['note']}］" if r.get("note") else ""))
        runs = run_lines(part, test)
        if runs:
            out += ["■ 聞く前の照会（実行の種類ごと）" + ("・試し" if test else ""), *runs]
        if apart:
            out += ["■ 未計測（経路別。0件ではない）", *apart]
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
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    owner = (os.environ.get("SLACK_OWNER_USER_ID") or os.environ.get("MATSUNO_SLACK_USER_ID") or "").strip()

    def slack(name: str) -> list:
        if not token or not owner:
            raise RuntimeError("Slack の読み取りの設定が無い")
        return slack_threads(lambda m, p: slack_get(m, p, token), channel_id(name), start, end, busy=name in BUSY)

    # 時間のかかる読み取り（Orca のアイテムと Slack）は並べて読む
    reads = {"ledger": lambda: read_ledger(sb), "marks": lambda: read_marks(sb), "lookups": lambda: read_lookups(sb), "listed": read_candidates, "orca": lambda: orca_shown(end), "watch": read_watch, "mail": inbox_messages,
             **{f"slack:{c}": lambda c=c: slack(c) for c in SIGNAL_CHANNELS}}
    if sb is None:
        [reads.pop(k) for k in ("ledger", "marks", "lookups")]
    with ThreadPoolExecutor(len(reads)) as ex:
        got = {k: f.result() for k, f in {k: ex.submit(_try, k, errors, f) for k, f in reads.items()}.items()}
    posts = {c: got[f"slack:{c}"] for c in SIGNAL_CHANNELS}
    found = None if None in posts.values() else [x for c, th in posts.items() for x in signals(c, th, owner)]
    rows = build(ws, ledger=got.get("ledger"), shown=got["orca"], watch=got["watch"], mail=got["mail"], hub=None if posts[HUB] is None else hub_threads(posts[HUB]),
                 now_ms=int(now.timestamp() * 1000), found=found, marks=got.get("marks"), lookups=got.get("lookups"), listed=got["listed"])
    print(report(ws, rows))
    for x in found or []:
        if start <= x["at"] < end:
            print(f"# {x['how']} {SIGNAL_CHANNELS[x['channel']]} {x['at']:%-m/%-d %H:%M} {x['bot']}" + ("" if x["ids"] else "・質問IDなし"))
    for k, v in errors.items():
        print(f"# 読めなかった: {k} {v}", file=sys.stderr)
    if a.push:
        w = to_write(rows, this)
        # 数え終えた前の週にも、後から付いた合図を足す（増えた時だけ。減らさない）
        before = {ident(r): r for r in old if str(r["week_start"]) != ws.isoformat()}
        if before:
            pws = ws - timedelta(days=7)
            late = signal_rows(found, got.get("marks"), live_ids(got.get("ledger")), *bounds(pws), old=before)
            w += [{**r, "week_start": pws.isoformat()} for r in to_write(late, list(before.values())) if show(r) != show(before.get(ident(r)))]
        upsert(sb, w, now)
        print(f"{len(w)}行を書いた")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
