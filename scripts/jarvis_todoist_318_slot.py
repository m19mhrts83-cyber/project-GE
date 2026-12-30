#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 Todoist消化係 — 「同時3件」の枠の判定と、枠の外の知らせ（設定は config/todoist_318_slot.yaml の1か所）.

2026-12-29 アイテム759。寿限無がラベルを付けた未完了タスクだけを 318 と 313 週の整理が扱う。
- 判定は in_slot() の1つ。呼ぶ側で条件を書き足さない
- 枠の外の物は判断履歴を消さない（枠に入ったら続きから扱う）。本人が答えた問いの取り込みは枠に関係なく動く
- 枠の外の締切・繰り返しは触らずに知らせるだけ（318 は控えを置き、jarvis_todoist_318_watch_send.py send が送る）
- 根拠による完了は、閉じずに「【完了確認待ち】」のコメントを書く（auto_close: false）
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "todoist_318_slot.yaml"
NOTICE_NAME = "slot_notice.json"  # .jarvis_state/todoist_318/ の下（題を含むので非公開）
NOTICE_SENT_NAME = "slot_notice_sent.json"  # 同（task_id と日付だけ）
DONE_WAIT_MARK = "【完了確認待ち】"
# 署名（【318】など）の直後に印がある物だけ。署名が無いと 317 が本人のコメントとして扱う
_DONE_WAIT_RE = re.compile(r"^\s*【[^】\n]{1,30}】\s*" + re.escape(DONE_WAIT_MARK))


class SlotConfigError(ValueError):
    pass


def load_slot(path: Path | None = None) -> dict[str, Any]:
    path = path or CONFIG_PATH
    try:
        import yaml  # type: ignore  # noqa: PLC0415

        d = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise SlotConfigError(f"枠の設定（{path.name}）が読めない（{type(e).__name__}）") from e
    n = d.get("notice") if isinstance(d, dict) else None
    if not isinstance(n, dict):
        raise SlotConfigError("枠の設定の形が想定外")
    if not isinstance(d.get("enabled"), bool) or not isinstance(d.get("auto_close"), bool) or not isinstance(n.get("enabled"), bool):
        raise SlotConfigError("enabled・auto_close は true か false")
    cfg = {
        "enabled": d["enabled"],
        "slot_label": str(d.get("slot_label") or "").strip(),
        "retreat_label": str(d.get("retreat_label") or "").strip(),
        "auto_close": d["auto_close"],
        "notice": {"enabled": n["enabled"], "to": str(n.get("to") or "").strip(), "mention": str(n.get("mention") or "").strip()},
    }
    if not cfg["slot_label"] or cfg["slot_label"] == cfg["retreat_label"]:
        raise SlotConfigError("slot_label は空にしない・retreat_label と同じにしない")
    for k in ("deadline_within_days", "recurring_within_days", "recurring_repeat_days"):
        v = n.get(k)
        if type(v) is not int or v < 0:
            raise SlotConfigError(f"notice.{k} は0以上の整数")
        cfg["notice"][k] = v
    if n["enabled"] and not cfg["notice"]["to"].startswith("slack:"):
        raise SlotConfigError("notice.to は slack: で始まる ref")
    cfg["ask_once"] = _ask_once(d.get("ask_once"))
    return cfg


def _ask_once(a: Any) -> dict[str, Any]:
    """聞く前の確認（scripts/jarvis_todoist_318_ask_once.py）の設定。無い所は既定（7日・台帳は引かない）。"""
    a = {} if a is None else a
    led = a.get("ledger", {}) if isinstance(a, dict) else None
    if not isinstance(led, dict):
        raise SlotConfigError("ask_once の形が想定外")
    days = a.get("question_plan_days", 7)
    if type(days) is not int or days < 1:
        raise SlotConfigError("ask_once.question_plan_days は1以上の整数")
    enabled, live = led.get("enabled", False), led.get("live", False)
    if not isinstance(enabled, bool) or not isinstance(live, bool):
        raise SlotConfigError("ask_once.ledger の enabled・live は true か false")
    agent = str(led.get("agent") or "").strip()
    if enabled and not agent:
        raise SlotConfigError("ask_once.ledger.agent が無い")
    return {"question_plan_days": days, "ledger": {"enabled": enabled, "live": live, "agent": agent}}


# ---------------------------------------------------------------------------
# 枠の判定
# ---------------------------------------------------------------------------


def _labels(task: dict[str, Any]) -> set[str]:
    return {str(x) for x in (task.get("labels") or [])}


def in_slot(task: dict[str, Any], cfg: dict[str, Any]) -> bool:
    """318 が扱ってよいタスクか。枠のラベルがあれば扱う。無ければ、絞り込みを切っている時の退避以外だけ。"""
    labels = _labels(task)
    if cfg["slot_label"] in labels:
        return True
    if cfg["enabled"]:
        return False
    return not (cfg["retreat_label"] and cfg["retreat_label"] in labels)


def slot_tasks(tasks: list[dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for t in tasks if in_slot(t, cfg)]


def marker_labels(cfg: dict[str, Any]) -> set[str]:
    """枠の出し入れのラベル。付け外しは「内容の変化」に数えない（数えると答え済みの物を聞き直す）。"""
    return {x for x in (cfg["slot_label"], cfg["retreat_label"]) if x}


def count_line(n: int, cfg_enabled: bool) -> str:
    return f"枠{n}件" if cfg_enabled else f"枠の絞り込みなし（対象{n}件）"


# ---------------------------------------------------------------------------
# 完了確認待ちのコメント
# ---------------------------------------------------------------------------


def is_done_wait(body: Any) -> bool:
    return bool(_DONE_WAIT_RE.match(str(body or "")))


def has_done_wait(comments: list[dict[str, Any]], url: str) -> bool:
    """同じ根拠の完了確認待ちをもう書いたか。"""
    return any(is_done_wait(c.get("content")) and f"]({url})" in str(c.get("content")) for c in comments)


def done_wait_comment(author: str, done: dict[str, Any]) -> str:
    return (
        f"【{author}】{DONE_WAIT_MARK}\n"
        f"根拠: {done['line']}\n"
        f"- [根拠]({done['url']})\n"
        "閉じていません。確かめて閉じるのは寿限無です"
    )


# ---------------------------------------------------------------------------
# 単体の読取（送る直前の確認）
# ---------------------------------------------------------------------------


def fetch_task(token: str, task_id: str, timeout: int = 30) -> dict[str, Any] | None:
    """GET だけ。無いタスク（404）は None。ほかの失敗は例外のまま（「無い」と扱わない）。"""
    req = urllib.request.Request(
        f"https://api.todoist.com/api/v1/tasks/{urllib.parse.quote(task_id)}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    if not isinstance(d, dict):
        raise ValueError("タスクの応答の形が想定外")
    return d


def task_eligible(task_id: str) -> bool:
    """送る直前の確認: そのタスクがまだ未完了で枠の中か。読めない時は例外（送らない・失敗終了）。"""
    cfg = load_slot()
    if not cfg["enabled"] and not cfg["retreat_label"]:
        return True
    if not task_id:
        return False
    token = (os.environ.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    if not token:
        raise RuntimeError("TODOIST_API_TOKEN_OWNER が無い")
    t = fetch_task(token, task_id)
    if not t or t.get("checked") or t.get("is_deleted") or t.get("completed_at"):
        return False
    return in_slot(t, cfg)


# ---------------------------------------------------------------------------
# 枠の外の知らせ
# ---------------------------------------------------------------------------


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _left(d: date, today: date) -> str:
    n = (d - today).days
    return f"超過{-n}日" if n < 0 else "今日" if n == 0 else f"あと{n}日"


def notice_rows(
    tasks: list[dict[str, Any]], user_id: str, today: date, cfg: dict[str, Any], sent: dict[str, Any]
) -> list[dict[str, Any]]:
    """枠の外で締切が近い・超過の物と、繰り返しで次の期日が近い物。知らせ済みは除く。

    締切は同じ物・同じ締切につき1回。繰り返しは同じタスクにつき recurring_repeat_days 日に1回。
    """
    n = cfg["notice"]
    if not n["enabled"]:
        return []
    out = []
    for t in tasks:
        if t.get("checked") or t.get("is_deleted") or t.get("completed_at") or in_slot(t, cfg):
            continue
        if t.get("responsible_uid") not in (None, "", user_id):
            continue
        tid = str(t.get("id") or "")
        due = t.get("due") if isinstance(t.get("due"), dict) else {}
        recurring = bool(due.get("is_recurring"))
        du, dl = _day(due.get("date")), _day((t.get("deadline") or {}).get("date"))
        near_dl = dl is not None and dl <= today + timedelta(days=n["deadline_within_days"])
        near_rec = recurring and du is not None and du <= today + timedelta(days=n["recurring_within_days"])
        if not (near_dl or near_rec):
            continue
        if recurring:
            last = _day((sent.get("recurring") or {}).get(tid))
            if last and (today - last).days < n["recurring_repeat_days"]:
                continue
        elif (sent.get("deadline") or {}).get(tid) == dl.isoformat():
            continue
        why = []
        if near_dl:
            why.append(f"締切 {dl.month}/{dl.day}（{_left(dl, today)}）")
        if near_rec:
            why.append(f"繰り返し 次の期日 {du.month}/{du.day}（{_left(du, today)}）")
        out.append({"task_id": tid, "title": str(t.get("content") or ""), "why": "・".join(why), "recurring": recurring,
                    "deadline": dl.isoformat() if dl else "", "sort": str(min(x for x in (dl, du) if x))})
    return sorted(out, key=lambda r: (r["sort"], r["task_id"]))


def notice_text(rows: list[dict[str, Any]], cfg: dict[str, Any]) -> str:
    from jarvis_todoist_318_watch_ask import redact  # noqa: PLC0415

    head = f"{cfg['notice']['mention']} 【318 Todoist消化係：枠の外の締切・繰り返し】{len(rows)}件（318 は触っていません）"
    lines = [head.strip()]
    for r in rows:
        # 題の中の <!here> などで通知が飛ばないようにする
        title = redact(r["title"], 40).replace("<", "‹").replace(">", "›")
        lines.append(f"・{title}｜{r['why']}｜https://app.todoist.com/app/task/{r['task_id']}")
    return "\n".join(lines)


def notice_doc(rows: list[dict[str, Any]], cfg: dict[str, Any], now: datetime, run_id: str) -> dict[str, Any]:
    """送る控え。0件でも書いて、前の回の控えを残さない。"""
    return {
        "v": 1, "run_id": run_id, "date": now.date().isoformat(),
        "to": cfg["notice"]["to"], "text": notice_text(rows, cfg) if rows else "",
        "deadline": {r["task_id"]: r["deadline"] for r in rows if not r["recurring"]},
        "recurring": [r["task_id"] for r in rows if r["recurring"]],
    }


def read_state(path: Path) -> dict[str, Any]:
    """無ければ空。壊れている時は例外（知らせ済みが分からないまま送らない）。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(d, dict):
        raise ValueError(f"{path.name} の形が想定外")
    return d


def write_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def pending_notice(root: Path, today: date) -> dict[str, Any] | None:
    """今日の控えで、今日まだ送っていない物。"""
    doc = read_state(root / NOTICE_NAME)
    if not doc.get("text") or doc.get("date") != today.isoformat():
        return None
    if read_state(root / NOTICE_SENT_NAME).get("sent_on") == today.isoformat():
        return None
    return doc


def mark_notice_sent(root: Path, doc: dict[str, Any], today: date) -> None:
    sent = read_state(root / NOTICE_SENT_NAME)
    sent["sent_on"] = today.isoformat()
    sent.setdefault("deadline", {}).update(doc.get("deadline") or {})
    sent.setdefault("recurring", {}).update({tid: today.isoformat() for tid in doc.get("recurring") or []})
    write_state(root / NOTICE_SENT_NAME, sent)
