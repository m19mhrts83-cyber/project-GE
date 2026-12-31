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
- 許可リストの口座は 1 口座ずつ処理する（呼び出し側）。同じ通知（chat.db の行番号。値ではないのでメモリにだけ持つ）は、
  同じ実行の中で二度使わない。
- mode: observe の口座は、質問が出た時に小窓の形と通知の型を確かめるだけで、何も入れずに閉じる。残すのは真偽だけ
  （監査の zaim_question_observe）。active に替えるのは別の PR。
- learn_sender: true の observe の口座で、送り主がまだ置かれていない時だけ、観察の回で送り主を1度だけ覚える。
  小窓の形が全部合い、決めた時間内に届いた確認コードSMS（他の許可口座の送り主は除く）がちょうど1通の時に限り、
  その送り主を .env.jarvis_private の sender_env の1行にだけ追記する（置く前にバックアップ。すでに値があれば触らない）。
  0通・2通以上なら置かない。残すのは通数と「置いた/置かない」の語だけ（本文・コード・送り主は残さない）。
"""
from __future__ import annotations

import os
import re
import shutil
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

    __slots__ = ("_v", "source_id")

    def __init__(self, value: str, source_id: int | None = None) -> None:
        self._v = value
        self.source_id = source_id  # 使った通知の行番号（値ではない）。同じ実行で二度使わないために持つ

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
    mode: str = "active"  # active＝入れる／observe＝見るだけ（何も入れずに閉じる）
    press_weekdays: tuple[int, ...] = ()  # 空＝毎日。月=0…日=6（見るだけの口座を火・金だけ押す時に使う）
    learn_env: str = ""  # 送り主を覚える先の変数名（送り主が未設定の observe の口座だけ。空＝覚えない）
    exclude_senders: tuple[str, ...] = ()  # 覚える時に数えない送り主（ほかの許可口座の送り主）

    def __repr__(self) -> str:  # 送り主を出さない
        return f"Rule({self.site})"


def load_rules(cfg: dict[str, Any], environ: dict[str, str] | None = None) -> list[Rule]:
    """許可リスト → 使える規則。送り主が未設定・型が壊れている口座は入れない（今までどおり人へ）。"""
    env = os.environ if environ is None else environ
    if (env.get(DISABLE_ENV) or "").strip() == "1":
        return []
    out: list[Rule] = []
    entries = list(cfg.get("question_auto") or [])

    def senders_of(raw: dict[str, Any]) -> tuple[str, ...]:
        return tuple(s.strip() for s in (env.get(str(raw.get("sender_env") or "")) or "").split("|") if s.strip())

    all_senders = tuple(dict.fromkeys(x for raw in entries for x in senders_of(raw)))
    for raw in entries:
        site = str(raw.get("id") or "").strip()
        website = str(raw.get("website") or "").strip()
        question = str(raw.get("question_text") or "").strip()
        senders = senders_of(raw)
        try:
            body_re = re.compile(str(raw.get("body_pattern") or ""))
        except re.error:
            body_re = re.compile("")
        mode = str(raw.get("mode") or "active").strip()
        days = tuple(int(d) for d in (raw.get("press_weekdays") or []) if isinstance(d, int) and 0 <= d <= 6)
        sender_env = str(raw.get("sender_env") or "").strip()
        # 送り主を覚えるのは、見るだけの口座で、送り主がまだ無く、YAML が learn_sender: true と言っている時だけ
        learn = bool(raw.get("learn_sender")) and mode == "observe" and not senders and bool(sender_env)
        # 送り主・型がそろっていなければ、入れる口座も見るだけの口座も使わない（今までどおり人へ回る）。覚える口座だけは送り主なしで働く
        if mode not in ("active", "observe") or not (
            site and website and question and (senders or learn) and "code" in body_re.groupindex
        ):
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
                mode=mode,
                press_weekdays=days,
                learn_env=sender_env if learn else "",
                exclude_senders=all_senders if learn else (),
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
    if rule.press_weekdays and now.astimezone(JST).weekday() not in rule.press_weekdays:
        return "skip", "not_press_day"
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


def _fetch_rows(rule: Rule, since_epoch: float, db: Path | None) -> list[Any]:
    """SQL の段階で絞った候補（押した後〜window_sec・受信だけ・許可した送り主だけ）。読めない時は OtpFetchError。"""
    path = db or login_otp.MESSAGES_DB
    failed = False
    rows: list[Any] = []
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" * len(rule.senders))
            rows = con.execute(
                f"""
                SELECT m.text, m.attributedBody, m.ROWID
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
    return rows


def read_code(
    rule: Rule, *, since_epoch: float, db: Path | None = None, exclude: Any = ()
) -> OneTimeCode | None:
    """条件に合う一番新しい 1 通のコード。無ければ None。読めない時は OtpFetchError（値は含まない）。

    exclude … すでに使った通知の行番号。同じ実行の中で同じ通知を二度使わない。返したコードの source_id が使った行番号。
    """
    if not rule.senders:
        return None
    for text, body, rowid in _fetch_rows(rule, since_epoch, db):
        if rowid in exclude:
            continue
        m = rule.body_re.fullmatch((text or login_otp._decode_attributed_body(body)).strip())
        if m:
            return OneTimeCode(m.group("code"), rowid)
    return None


def observe_notification(
    rule: Rule, *, since_epoch: float, db: Path | None = None, exclude: Any = ()
) -> tuple[bool, bool]:
    """見るだけの口座用: (許可した送り主から時間内に届いたか, 本文が型に全文一致したか)。値は返さない。"""
    if not rule.senders:
        return False, False
    rows = [r for r in _fetch_rows(rule, since_epoch, db) if r[2] not in exclude]
    matched = any(rule.body_re.fullmatch((t or login_otp._decode_attributed_body(b)).strip()) for t, b, _ in rows)
    return bool(rows), matched


# ---------------------------------------------------------------- 送り主を覚える（観察の回だけ）

# 確認コードの SMS らしい本文（言葉＋4〜8桁の数字）。本文は数えるためだけに読み、どこにも残さない
_CODE_SMS_WORDS = re.compile(r"(確認|認証|ワンタイム|セキュリティ)(コード|番号|パスワード)|パスコード")
_CODE_SMS_DIGITS = re.compile(r"(?<!\d)\d{4,8}(?!\d)")
_HANDLE_OK = re.compile(r"[A-Za-z0-9+._@\-]{3,64}")


def looks_like_code_sms(text: str) -> bool:
    return bool(_CODE_SMS_WORDS.search(text or "") and _CODE_SMS_DIGITS.search(text or ""))


def scan_code_sms(
    rule: Rule, *, since_epoch: float, until_epoch: float, db: Path | None = None, exclude: Any = ()
) -> tuple[int, str | None, bool]:
    """(窓の中に届いた確認コードSMSの通数, ちょうど1通の時だけその送り主, その1通の本文が型に全文一致したか)。

    ほかの許可口座の送り主（rule.exclude_senders）と、この実行で使った通知（exclude）は数えない。
    chat.db は読み取り専用。時間の窓の中の受信だけを見て、本文は数えるためだけに読む。
    """
    path = db or login_otp.MESSAGES_DB
    rows: list[Any] = []
    failed = False
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            rows = con.execute(
                """
                SELECT m.text, m.attributedBody, m.ROWID, h.id
                FROM message m JOIN handle h ON m.handle_id = h.ROWID
                WHERE m.is_from_me = 0 AND m.date > ? AND m.date <= ?
                ORDER BY m.date ASC, m.ROWID ASC LIMIT 200
                """,
                (_apple_ns(since_epoch), _apple_ns(until_epoch)),
            ).fetchall()
        finally:
            con.close()
    except Exception:
        failed = True
    if failed:
        raise login_otp.OtpFetchError("messages_db_unreadable")
    hits: list[tuple[str, bool]] = []
    for text, body, rowid, handle in rows:
        if rowid in exclude or str(handle or "") in rule.exclude_senders:
            continue
        t = (text or login_otp._decode_attributed_body(body)).strip()
        if looks_like_code_sms(t):
            hits.append((str(handle or ""), bool(rule.body_re.fullmatch(t))))
    if len(hits) == 1:
        return 1, hits[0][0], hits[0][1]
    return len(hits), None, False


def _env_file_path() -> Path:
    raw = (os.environ.get("JARVIS_ENV_FILE") or "").strip()
    return Path(raw).expanduser() if raw else Path.home() / "git-repos" / ".env.jarvis_private"


def save_sender(env_name: str, handle: str, *, path: Path | None = None, now: datetime | None = None) -> str:
    """送り主を env ファイルの 1 行だけに置く。返すのは短い語だけ（saved / already_set / bad_handle / write_failed）。

    すでに値がある時は触らない。置く前にバックアップ（同じ場所の .bak-日付-sender）。ほかの行は 1 文字も変えない。
    """
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,60}", env_name or "") or not _HANDLE_OK.fullmatch(handle or ""):
        return "bad_handle"
    p = path or _env_file_path()
    try:
        raw = p.read_text(encoding="utf-8")
        lines = raw.splitlines(keepends=True)
        idx = None
        for i, line in enumerate(lines):
            name, sep, val = line.strip().removeprefix("export ").partition("=")
            if sep and name.strip() == env_name:
                if val.strip().strip("'\"").strip():
                    return "already_set"
                idx = i
        stamp = (now or datetime.now(JST)).strftime("%Y%m%d")
        bak = p.with_name(f"{p.name}.bak-{stamp}-sender")
        n = 2
        while bak.exists():
            bak = p.with_name(f"{p.name}.bak-{stamp}-sender{n}")
            n += 1
        shutil.copy2(p, bak)
        os.chmod(bak, 0o600)
        entry = f"{env_name}={handle}\n"
        if idx is not None:
            lines[idx] = entry
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(entry)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text("".join(lines), encoding="utf-8")
        os.chmod(tmp, os.stat(p).st_mode & 0o777)
        os.replace(tmp, p)
        # 読み戻し: 置いた行が読めて、ほかの行が変わっていないこと
        after = p.read_text(encoding="utf-8").splitlines(keepends=True)
        before_rest = [l for i, l in enumerate(lines) if i != (idx if idx is not None else len(lines) - 1)]
        after_rest = [l for l in after if l != entry]
        if entry not in after or [l for l in before_rest if l != entry] != after_rest:
            shutil.copy2(bak, p)
            return "write_failed"
        return "saved"
    except OSError:
        return "write_failed"


def wait_code(
    rule: Rule,
    *,
    since_epoch: float,
    timeout_sec: float,
    poll_sec: float = 3.0,
    db: Path | None = None,
    clock=time.time,
    sleep=time.sleep,
    exclude: Any = (),
) -> OneTimeCode | None:
    """届くまで短い間隔で待つ。上限（timeout_sec と、押してから window_sec）で打ち切って None。"""
    deadline = min(clock() + max(0, timeout_sec), since_epoch + rule.window_sec)
    while True:
        code = read_code(rule, since_epoch=since_epoch, db=db, exclude=exclude)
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


OBSERVE_KEYS = ("heading_match", "question_match", "one_field", "one_submit", "code_arrived", "body_match")


def inspect_form(page, rule: Rule) -> tuple[dict[str, bool], str]:
    """見るだけの口座用: 小窓の形の真偽 4 つ（見出し・質問文・欄が 1 つ・送信が 1 つ）。何も入れない。値は読まない。"""
    t = {"heading_match": False, "question_match": False, "one_field": False, "one_submit": False}
    if _visible(page.locator('input[type="password"]')):
        return t, "login_form"
    inputs = _visible(page.locator(ANSWER_INPUT))
    if len(inputs) != 1:
        return t, "no_question_form"
    modal = inputs[0].locator("xpath=ancestor::*[.//h2][1]")
    if modal.count() != 1:
        return t, "no_question_form"
    heads = modal.locator("h2")
    t["heading_match"] = heads.count() == 1 and heads.first.inner_text().strip() == rule.website
    t["question_match"] = _squash(rule.question_text) in _squash(modal.inner_text())
    t["one_field"] = len(_visible(modal.locator("input, textarea, select"))) == 1
    t["one_submit"] = len(_visible(modal.get_by_role("button", name="送信", exact=True))) == 1
    return t, "ok"


def _observe(
    page, rule: Rule, *, since_epoch: float, budget_sec: float, db: Path | None, used: set[int]
) -> tuple[str, dict[str, bool], dict[str, Any]]:
    """小窓を開いて形と通知の型を確かめ、何も入れずに閉じる。(理由の語, 真偽 6 つ, 送り主を覚えた結果)。

    送り主を覚える口座（rule.learn_env）は、窓の間に届いた確認コードSMSの通数を数え、ちょうど1通で小窓の形が全部合った時だけ置く。
    """
    truths = {k: False for k in OBSERVE_KEYS}
    extra: dict[str, Any] = {}
    if _pw_debug_on():
        return "debug_logging", truths, extra
    if not open_question(page, rule):
        return "no_question_menu", truths, extra
    form, why = inspect_form(page, rule)
    truths.update(form)
    deadline = time.time() + max(0.0, min(rule.code_wait_sec, budget_sec))
    deadline = min(deadline, since_epoch + rule.window_sec)
    if rule.learn_env and not rule.senders:
        count, handle, matched = 0, None, False
        while True:
            count, handle, matched = scan_code_sms(
                rule, since_epoch=since_epoch, until_epoch=time.time() + 1, db=db, exclude=used
            )
            if count >= 2 or time.time() >= deadline:
                break
            time.sleep(3.0)
        truths["code_arrived"], truths["body_match"] = count >= 1, count == 1 and matched
        extra["sms_count"] = count
        form_ok = why == "ok" and all(form.values())
        if count != 1:
            extra["sender_learn"] = "count_0" if count == 0 else "count_2plus"
        elif not form_ok:
            extra["sender_learn"] = "form_not_ok"
        else:
            extra["sender_learn"] = save_sender(rule.learn_env, handle or "")
        extra["sender_saved"] = extra["sender_learn"] == "saved"
        return ("observed" if why == "ok" else why), truths, extra
    while True:
        arrived, matched = observe_notification(rule, since_epoch=since_epoch, db=db, exclude=used)
        truths["code_arrived"], truths["body_match"] = arrived, matched
        if (arrived and matched) or time.time() >= deadline:
            break
        time.sleep(3.0)
    return ("observed" if why == "ok" else why), truths, extra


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


def _answer(
    page, rule: Rule, *, since_epoch: float, budget_sec: float, db: Path | None, used: set[int] | None = None
) -> tuple[str, bool]:
    """(結果, コードが見つかったか)。sent 以外は送っていない（send_unknown だけは不明）。"""
    used = used if used is not None else set()
    if _pw_debug_on():
        return "debug_logging", False
    if not open_question(page, rule):
        return "no_question_menu", False
    _inp, _btn, why = find_question_form(page, rule)
    if why != "ok":
        return why, False
    code = wait_code(
        rule, since_epoch=since_epoch, timeout_sec=min(rule.code_wait_sec, budget_sec), db=db, exclude=used
    )
    if code is None:
        return "no_code", False
    if code.source_id is not None:
        used.add(code.source_id)  # 送れても送れなくても、この通知は同じ実行でもう使わない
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
    used: set[int] | None = None,
) -> str:
    """質問に 1 回だけ答える。例外は外へ出さず、決まった短い語だけを返す。同じ回で 2 度呼ばないこと。

    used … 同じ実行で使った通知の行番号の入れ物（呼び出し側が口座をまたいで持つ）。
    mode: observe の口座は何も入れず、結果は observed（または止まった理由の語）。
    """
    if rule.mode == "observe":
        return observe_question(page, rule, since_epoch=since_epoch, budget_sec=budget_sec, run_id=run_id, db=db, used=used)
    found = False
    try:
        result, found = _answer(page, rule, since_epoch=since_epoch, budget_sec=budget_sec, db=db, used=used)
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


def observe_question(
    page,
    rule: Rule,
    *,
    since_epoch: float,
    budget_sec: float,
    run_id: str = "",
    db: Path | None = None,
    used: set[int] | None = None,
) -> str:
    """見るだけ。何も入れずに閉じ、監査に真偽 6 つだけを残す。例外は外へ出さない。"""
    truths = {k: False for k in OBSERVE_KEYS}
    extra: dict[str, Any] = {}
    try:
        result, truths, extra = _observe(
            page, rule, since_epoch=since_epoch, budget_sec=budget_sec, db=db, used=used if used is not None else set()
        )
    except login_otp.OtpFetchError:
        result = "messages_db_unreadable"
    except Exception as e:
        result = f"error_{type(e).__name__}"
    try:
        page.keyboard.press("Escape")  # 入れずに閉じる
    except Exception:
        pass
    audit.record(
        "zaim_question_observe", run_id=run_id, site=rule.site, actor="program",
        result="ok" if all(truths.values()) else "partial", reason=result,
        launchd=login_otp.launched_by_launchd(), **truths, **extra,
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
