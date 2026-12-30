#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 Todoist消化係 — 同じことを松野さんに重ねて聞かないための、聞く前の確認と記録の形.

2026-12-30（大佐の決定）。DM で聞く前（候補を選ぶ時と、watch_send.py send が送る直前）に同じ確認を通す。
  1. そのタスクのコメントを読む。ほかの担当の【質問予定】が生きていれば聞かない。読めなければ聞かない
  2. タスクに質問台帳の鍵が書いてあれば台帳を引き、聞いてよい／待つ／前の答えを使う に従う（docs …/80_）
     台帳は試しの段階なので、引けない時（鍵が無い・読めない）は 1 だけで進み、引けなかったことを返す
生きている【質問予定】＝その後に本人の答え（【完了】本人回答・【本人回答】・【318】本人の答え）が無く、付いてから N 日以内。
N と台帳の引き方は config/todoist_318_slot.yaml の ask_once（差し替え）。
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
API_BASE = "https://api.todoist.com/api/v1"
OWN_PREFIX = "【318】"
ANSWER_PREFIX = "【本人回答】"  # 317 と 318 の変化の判定が人のコメントに数えない語（両方の定数に入れてある）

# 行の先頭の【】の並びのどれかに「質問予定」がある（【質問予定】・【2026/12/30 質問予定】・【318】【質問予定】）
_PLAN_RE = re.compile(r"^[ \t\u3000]*(?:【[^】\n]*】[ \t\u3000]*)*?【[^】\n]*質問予定[^】\n]*】", re.M)
# 答えの印は決まった形だけ（「本人回答待ち」のような文を答えに数えない）
_ANSWER_RE = re.compile(r"^[ \t\u3000]*(?:【[^】\n]*】[ \t\u3000]*)*?(?:【本人回答】|【完了】[ \t\u3000]*本人回答|【318】[ \t\u3000]*本人の答え)", re.M)
# タスクのコメントに「質問台帳の鍵: テーマ/対象/型」（「質問台帳 … 鍵=…」の形も）
_KEY_RE = re.compile(r"(?:質問台帳の鍵\s*[:：=]|質問台帳[^\n]{0,20}鍵\s*=)\s*"
                     r"([a-z0-9][a-z0-9_-]{0,59})/([a-z0-9][a-z0-9_-]{0,59})/([a-z0-9][a-z0-9_-]{0,59})")

# 聞かなかった理由（報告に出す語）
WHY = {
    "plan": "ほかの担当の質問予定",
    "unreadable": "コメントが読めない",
    "plan_write": "質問予定を書けない",
    "ledger_wait": "台帳が待つ",
    "ledger_previous": "台帳に前の答え",
}


def _at(value: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=JST)


def _live(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in comments if not c.get("is_deleted")]


def is_plan(body: Any) -> bool:
    return bool(_PLAN_RE.search(str(body or "")))


def is_answer(body: Any) -> bool:
    return bool(_ANSWER_RE.search(str(body or "")))


def live_plans(comments: list[dict[str, Any]], now: datetime, days: int) -> tuple[bool, bool]:
    """(ほかの担当の生きた質問予定があるか, 318 自身の生きた質問予定があるか)。

    時刻が読めない質問予定は生きていると見る（聞かない側）。時刻が読めない答えは答えに数えない。
    """
    comments = _live(comments)
    answers = [a for a in (_at(c.get("posted_at")) for c in comments if is_answer(c.get("content"))) if a]
    others = own = False
    for c in comments:
        body = str(c.get("content") or "").lstrip()
        if is_answer(body) or not is_plan(body):
            continue
        at = _at(c.get("posted_at"))
        if at is not None and (now - at > timedelta(days=days) or any(a >= at for a in answers)):
            continue
        if body.startswith(OWN_PREFIX):
            own = True
        else:
            others = True
    return others, own


def plan_comment(ask_id: str, now: datetime) -> str:
    # 「済み」「完了」など、313 の済みの判定に当たる語は入れない
    ref = f"・問いID {ask_id}" if ask_id else ""
    return (f"{OWN_PREFIX}【質問予定】{now.astimezone(JST):%Y-%m-%d %H:%M} JST に 318 が Slack DM で本人に聞きます{ref}\n"
            "ほかの担当は同じことを重ねて聞かないでください")


def answer_line(kind: str, at: Any, ref: str, words: str = "") -> str:
    """本人の答えの1行。同じ答えからはいつも同じ文になる（やり直しで重ねないため）。"""
    d = _at(at)
    when = f"{d.astimezone(JST):%Y-%m-%d %H:%M} JST" if d else "日時不明"
    what = f"（{kind}: {' '.join(words.split())}）" if words else f"（{kind}）"
    return f"{ANSWER_PREFIX}{what}・{when}・参照 {ref}"


def ledger_key(comments: list[dict[str, Any]]) -> tuple[str, str, str] | None:
    """タスクに書かれた鍵だけを使う（318 は鍵を推し量らない。似た鍵の前の答えを別の件に使わないため）。新しい物が勝つ。"""
    for c in sorted(_live(comments), key=lambda c: str(c.get("posted_at") or ""), reverse=True):
        m = _KEY_RE.search(str(c.get("content") or ""))
        if m:
            return m.group(1), m.group(2), m.group(3)
    return None


def ask_ledger_lookup(cfg: dict[str, Any], key: tuple[str, str, str], task_id: str) -> dict[str, Any]:
    """本物の台帳を引く（照会だけ。担当・送信権は取らない）。読めない時は例外。"""
    import ask_ledger  # noqa: PLC0415

    led = ask_ledger.Ledger.from_env(is_test=not cfg["live"])
    return led.lookup(key, cfg["agent"], run_kind="scheduled", candidate=f"318-{task_id}"[:60])


def gate(
    task_id: str, *, read: Callable[[str], list[dict[str, Any]]], now: datetime,
    cfg: dict[str, Any], lookup: Callable[..., dict[str, Any]] | None,
) -> dict[str, Any]:
    """聞いてよいか。{"ask": bool, "why": WHY の鍵か "", "own_plan": bool, "ledger": 引けた／引けなかった, "previous": 返事}

    cfg は枠の設定の ask_once。lookup が None の時（下見）は台帳を引かない。
    """
    out: dict[str, Any] = {"ask": False, "why": "", "own_plan": False, "ledger": "", "previous": None}
    try:
        comments = read(str(task_id))
        others, own = live_plans(comments, now, cfg["question_plan_days"])
    except Exception:  # noqa: BLE001
        out["why"] = "unreadable"
        return out
    out["own_plan"] = own
    if others:
        out["why"] = "plan"
        return out
    led = cfg["ledger"]
    if led["enabled"] and lookup is not None:
        key = ledger_key(comments)
        if key is None:
            out["ledger"] = "no_key"
        else:
            try:
                r = lookup(led, key, str(task_id))
                action = "wait" if r.get("kind") == "unknown_key" else r.get("action")
                if action not in ("ask_ok", "wait", "use_previous"):
                    raise ValueError("台帳の返事の形が違う")
            except Exception:  # noqa: BLE001
                out["ledger"] = "unreadable"
            else:
                out["ledger"] = "read"
                if action == "wait":
                    out["why"] = "ledger_wait"
                    return out
                if action == "use_previous":
                    out.update(why="ledger_previous", previous=r)
                    return out
    out["ask"] = True
    return out


def previous_comment(r: dict[str, Any]) -> str:
    """台帳の前の答えをタスクに残す文（閉じない。動かすのは読んだ人）。"""
    ask_id = r.get("ask_id")
    lines = [f"{OWN_PREFIX}台帳の前の答えを使います（質問ID {ask_id}）。318 は聞かず、閉じません",
             f"答え: {' '.join(str(r.get('answer_summary') or '').split())[:200]}"]
    if r.get("answer_condition"):
        lines.append(f"条件: {' '.join(str(r['answer_condition']).split())[:200]}")
    lines.append(f"参照: {str(r.get('answer_ref') or '')[:200]}")
    return "\n".join(lines)


def has_previous_comment(comments: list[dict[str, Any]], ask_id: Any) -> bool:
    head = f"{OWN_PREFIX}台帳の前の答えを使います（質問ID {ask_id}）"
    return any(str(c.get("content") or "").lstrip().startswith(head) for c in _live(comments))


def read_comments(token: str, task_id: str, timeout: int = 30) -> list[dict[str, Any]]:
    """GET だけ。全ページ読めなければ例外（一部だけで「予定なし」と言わない）。"""
    out: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(20):
        q = {"task_id": str(task_id), "limit": "200"}
        if cursor:
            q["cursor"] = cursor
        req = urllib.request.Request(f"{API_BASE}/comments?{urllib.parse.urlencode(q)}",
                                     headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
            raise ValueError("コメント一覧の形が想定外")
        out += d["results"]
        cursor = str(d.get("next_cursor") or "")
        if not cursor:
            return out
    raise ValueError("コメントが多すぎて読み切れない")


def report_part(counts: dict[str, int], ledger: dict[str, int]) -> str:
    """報告に足す1行（0件なら空）。"""
    lines = []
    if counts:
        lines.append(f"聞かなかった{sum(counts.values())}件（" + "・".join(f"{WHY.get(k, k)}{n}" for k, n in counts.items()) + "）")
    why = {"no_key": "鍵が書かれていない", "unreadable": "読めない"}
    missed = {why[k]: n for k, n in ledger.items() if k in why and n}
    if missed:
        lines.append("台帳を引けず質問予定だけで判断 " + "・".join(f"{k}{n}件" for k, n in missed.items()))
    return "\n".join(lines)
