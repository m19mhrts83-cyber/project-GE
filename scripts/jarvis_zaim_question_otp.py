#!/usr/bin/env python3
"""Zaim の「追加の質問（確認コード）」に、Mac の iMessage に届いたコードを 1 回だけ入れる部品。

呼び出し元は jarvis_zaim_bank_sync_manual.py（--manual-only / --question-only）だけ。単体では動かさない。

守ること
--------
- 使う口座は config/zaim_bank_sync_watch.yaml の question_auto（許可リスト）にある物だけ。
  銀行の IB・送金の画面、618 の取得器では使わない。
- chat.db は読み取り専用（mode=ro）。SQL の段階で「更新を押した後〜window_sec 秒」「受信だけ」
  「許可した送り主だけ」に絞る（ほかの会話は読まない）。本文の型にも全文一致した一番新しい 1 通だけを使う。
- 小窓の見出し＝口座のサービス名、質問文、入力欄（answer[answer]）が 1 つ、送信ボタンが 1 つ、を
  すべて満たした時だけ入れる。パスワード欄が見えていたら（ログイン情報の小窓）何もしない。
- コード・本文・送り主は、戻り値・ログ・例外・監査のどれにも出さない。返すのは決まった短い語だけ。
  Playwright の例外文には入力値が載ることがあるので、例外は中で受けて文を捨てる。
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import jarvis_login_otp as login_otp
import jarvis_relogin_audit as audit
import jarvis_relogin_ledger as ledger
from jarvis_relogin_gate import fill_form

JST = ZoneInfo("Asia/Tokyo")
DISABLE_ENV = "JARVIS_ZAIM_QUESTION_DISABLE"
QUESTION_NOTICE = "追加の入力が必要"  # 質問が出ている時の行の注意文
EXPIRED_NOTICE = "追加の質問の入力有効期限が切れ"  # 前の質問の期限切れ。更新を押し直してよい
QUESTION_MENU = "追加の質問を入力する"
ANSWER_INPUT = 'input[name="answer[answer]"][type="text"]'
SECOND_QUESTION_SEC = 45  # 送信後、これを過ぎても質問が出ていれば人へ（2 回目は送らない）


class OneTimeCode:
    """コードの入れ物。文字列にしても中身は出ない。"""

    __slots__ = ("_v",)

    def __init__(self, value: str) -> None:
        self._v = value

    def reveal(self) -> str:
        return self._v

    def __repr__(self) -> str:
        return "<code>"

    __str__ = __repr__


@dataclass(frozen=True)
class Rule:
    site: str
    website: str
    senders: tuple[str, ...]
    question_text: str
    body_re: re.Pattern[str]
    window_sec: int = 300
    code_wait_sec: int = 90
    skip_recent_hours: float = 6

    def __repr__(self) -> str:  # 送り主を出さない
        return f"Rule({self.site})"


def load_rules(cfg: dict[str, Any], environ: dict[str, str] | None = None) -> list[Rule]:
    """許可リスト → 使える規則。送り主が未設定・型が壊れている口座は入れない（今までどおり人へ）。"""
    env = os.environ if environ is None else environ
    if (env.get(DISABLE_ENV) or "").strip() == "1":
        return []
    out: list[Rule] = []
    for raw in cfg.get("question_auto") or []:
        site = str(raw.get("id") or "").strip()
        website = str(raw.get("website") or "").strip()
        question = str(raw.get("question_text") or "").strip()
        senders = tuple(
            s.strip() for s in (env.get(str(raw.get("sender_env") or "")) or "").split("|") if s.strip()
        )
        try:
            body_re = re.compile(str(raw.get("body_pattern") or ""))
        except re.error:
            body_re = re.compile("")
        if not (site and website and question and senders and "code" in body_re.groupindex):
            print(f"# question_auto {site or '?'}: 設定が足りないので使わない", file=sys.stderr)
            continue
        out.append(
            Rule(
                site=site,
                website=website,
                senders=senders,
                question_text=question,
                body_re=body_re,
                window_sec=int(raw.get("window_sec") or 300),
                code_wait_sec=int(raw.get("code_wait_sec") or 90),
                skip_recent_hours=float(raw.get("skip_recent_hours") or 6),
            )
        )
    return out


def rule_for(rules: list[Rule], row: dict[str, Any]) -> Rule | None:
    site_name = str(row.get("website") or "").strip()
    return next((r for r in rules if r.website == site_name), None)


# ---------------------------------------------------------------- 押してよいか


def _parse_at(raw: Any) -> datetime | None:
    try:
        return datetime.strptime(str(raw), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None


def ledger_gate(rule: Rule, *, now: datetime | None = None) -> str:
    """1 日 1 回・夜間・停止中。押してよければ空文字。"""
    dec = ledger.check(rule.site, now=now, daily_limit=1)
    return "" if dec.ok else dec.reason


def plan(
    rule: Rule,
    rows: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    ignore_recent: bool = False,
    db: Path | None = None,
) -> tuple[str, str]:
    """(press / skip / human, 理由)。rows は規則に合う画面の行（1 行のはず）。"""
    now = now or datetime.now(JST)
    if len(rows) != 1:
        return "human", "row_not_single"
    row = rows[0]
    if row.get("processing"):
        return "skip", "in_progress"
    last = _parse_at(row.get("last_updated"))
    if last and not ignore_recent:
        if last.astimezone(JST).date() == now.astimezone(JST).date():
            return "skip", "recently_updated"
        if now - last < timedelta(hours=rule.skip_recent_hours):
            return "skip", "recently_updated"
    why = ledger_gate(rule, now=now)
    if why:
        return ("human" if why == "ledger_unreadable" else "skip"), why
    notice = str(row.get("notice") or "")
    if QUESTION_NOTICE in notice:
        # 人が答えている途中かもしれない。押し直さない
        return "human", "question_open"
    if notice and EXPIRED_NOTICE not in notice:
        return "human", "notice"
    ok, why = login_otp.check_messages_access(db)
    if not ok:  # コードを読めないのに SMS を発火させない
        return "human", why
    return "press", ""


# ---------------------------------------------------------------- コードを読む


def _apple_ns(epoch: float) -> int:
    return int((float(epoch) - login_otp._APPLE_EPOCH) * 1_000_000_000)


def read_code(rule: Rule, *, since_epoch: float, db: Path | None = None) -> OneTimeCode | None:
    """条件に合う一番新しい 1 通のコード。無ければ None。読めない時は OtpFetchError（値は含まない）。"""
    path = db or login_otp.MESSAGES_DB
    failed = False
    rows: list[Any] = []
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" * len(rule.senders))
            rows = con.execute(
                f"""
                SELECT m.text, m.attributedBody
                FROM message m JOIN handle h ON m.handle_id = h.ROWID
                WHERE m.is_from_me = 0 AND m.date > ? AND m.date <= ? AND h.id IN ({marks})
                ORDER BY m.date DESC, m.ROWID DESC LIMIT 20
                """,
                (_apple_ns(since_epoch), _apple_ns(since_epoch + rule.window_sec), *rule.senders),
            ).fetchall()
        finally:
            con.close()
    except Exception:
        failed = True
    if failed:
        raise login_otp.OtpFetchError("messages_db_unreadable")
    for text, body in rows:
        m = rule.body_re.fullmatch((text or login_otp._decode_attributed_body(body)).strip())
        if m:
            return OneTimeCode(m.group("code"))
    return None


def wait_code(
    rule: Rule,
    *,
    since_epoch: float,
    timeout_sec: float,
    poll_sec: float = 3.0,
    db: Path | None = None,
    clock=time.time,
    sleep=time.sleep,
) -> OneTimeCode | None:
    """届くまで短い間隔で待つ。上限（timeout_sec と、押してから window_sec）で打ち切って None。"""
    deadline = min(clock() + max(0, timeout_sec), since_epoch + rule.window_sec)
    while True:
        code = read_code(rule, since_epoch=since_epoch, db=db)
        if code is not None or clock() >= deadline:
            return code
        sleep(poll_sec)


# ---------------------------------------------------------------- Zaim の小窓


def _visible(locator) -> list[Any]:
    return [locator.nth(i) for i in range(min(locator.count(), 20)) if locator.nth(i).is_visible()]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def find_question_form(page, rule: Rule) -> tuple[Any, Any, str]:
    """(入力欄, 送信ボタン, 理由)。理由 ok 以外の時は触らない。"""
    if _visible(page.locator('input[type="password"]')):
        return None, None, "login_form"
    inputs = _visible(page.locator(ANSWER_INPUT))
    if len(inputs) != 1:
        return None, None, "no_question_form"
    modal = inputs[0].locator("xpath=ancestor::*[.//h2][1]")
    if modal.count() != 1:
        return None, None, "no_question_form"
    heads = modal.locator("h2")
    if heads.count() != 1 or heads.first.inner_text().strip() != rule.website:
        return None, None, "account_mismatch"
    if _squash(rule.question_text) not in _squash(modal.inner_text()):
        return None, None, "other_question"
    if len(_visible(modal.locator("input, textarea, select"))) != 1:
        return None, None, "other_question"
    buttons = _visible(modal.get_by_role("button", name="送信", exact=True))
    if len(buttons) != 1:
        return None, None, "no_submit"
    return inputs[0], buttons[0], "ok"


def open_question(page, rule: Rule) -> bool:
    """口座の行の「連携設定」→「追加の質問を入力する」だけを押す（解除・リセットは押さない）。"""
    name = page.locator(
        '[class*="websiteName"]', has_text=re.compile(rf"^\s*{re.escape(rule.website)}\s*$")
    )
    if name.count() != 1:
        return False
    pulldown = name.locator('xpath=following::a[contains(@class,"PulldownMenu")][1]')
    if pulldown.count() != 1:
        return False
    name.scroll_into_view_if_needed()
    pulldown.click()
    page.wait_for_timeout(600)
    items = _visible(page.get_by_text(QUESTION_MENU, exact=True))
    if len(items) != 1:
        return False
    items[0].click()
    page.wait_for_timeout(1000)
    return True


def _pw_debug_on() -> bool:
    # DEBUG=pw:* だと Playwright が入力値を stderr に書く
    return "pw" in (os.environ.get("DEBUG") or "")


def _answer(page, rule: Rule, *, since_epoch: float, budget_sec: float, db: Path | None) -> tuple[str, bool]:
    """(結果, コードが見つかったか)。sent 以外は送っていない（send_unknown だけは不明）。"""
    if _pw_debug_on():
        return "debug_logging", False
    if not open_question(page, rule):
        return "no_question_menu", False
    _inp, _btn, why = find_question_form(page, rule)
    if why != "ok":
        return why, False
    code = wait_code(
        rule, since_epoch=since_epoch, timeout_sec=min(rule.code_wait_sec, budget_sec), db=db
    )
    if code is None:
        return "no_code", False
    audit.register_secret(code.reveal())
    # 待っている間に小窓が変わっていないか、入れる直前にもう一度確かめる
    inp, btn, why = find_question_form(page, rule)
    if why != "ok":
        return why, True
    return ("sent" if fill_form(inp, btn, code.reveal(), page) else "send_unknown"), True


def answer_question(
    page,
    rule: Rule,
    *,
    since_epoch: float,
    budget_sec: float,
    run_id: str = "",
    db: Path | None = None,
) -> str:
    """質問に 1 回だけ答える。例外は外へ出さず、決まった短い語だけを返す。同じ回で 2 度呼ばないこと。"""
    found = False
    try:
        result, found = _answer(page, rule, since_epoch=since_epoch, budget_sec=budget_sec, db=db)
    except login_otp.OtpFetchError:
        result = "messages_db_unreadable"
    except Exception as e:
        result = f"error_{type(e).__name__}"
    if result != "sent":
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    audit.record(
        "zaim_question", run_id=run_id, site=rule.site, actor="program",
        result="ok" if result == "sent" else "stopped", reason=result,
        otp_obtained=found, otp_channel="sms_messages",
        launchd=login_otp.launched_by_launchd(),
    )
    return result


# ---------------------------------------------------------------- 押した後の行の読み方


def row_state(
    row: dict[str, Any] | None,
    *,
    started_at: str,
    old_notice: str | None,
    sent_ago: float | None,
    pressed_ago: float,
) -> str:
    """updated / question / needs_human / pending。押す前から残っている注意文に惑わされない。"""
    if not row:
        return "pending"
    if str(row.get("last_updated") or "") >= started_at:
        return "updated"
    notice = str(row.get("notice") or "")
    if not notice:
        return "pending"
    if QUESTION_NOTICE in notice:
        if sent_ago is None:
            return "question"
        return "needs_human" if sent_ago > SECOND_QUESTION_SEC else "pending"
    if notice == (old_notice or "") and (row.get("processing") or pressed_ago < 60):
        return "pending"
    return "needs_human"
