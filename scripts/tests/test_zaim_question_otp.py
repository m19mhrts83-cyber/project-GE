"""Zaim の「追加の質問（確認コード）」の自動入力のテスト。

chat.db も Zaim の画面も偽物（コード・送り主は架空）。本物の chat.db・ネット・Zaim には触らない。
画面のテストは Playwright の Chromium がある所（Mac）だけで動き、無ければ飛ばす。
"""
from __future__ import annotations

import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_zaim_question_otp as q  # noqa: E402
from jarvis_login_otp import OtpFetchError  # noqa: E402
from jarvis_zaim_online_accounts import parse_online_accounts_html  # noqa: E402

CFG = yaml.safe_load((REPO / "config" / "zaim_bank_sync_watch.yaml").read_text(encoding="utf-8"))
SENDER, OTHER = "TESTSENDER", "OTHERSENDER"
CODE, CODE2 = "731904", "5082"
APPLE = 978307200
ENV = {"ZAIM_QUESTION_SENDERS_PAYPAY_CARD": SENDER}


def body(code: str, tail: str | None = None) -> str:
    return (
        f"ヤフー 確認コード:{code}\nこのコードは他の人には絶対に教えないでください。\n"
        f"@login.yahoo.co.jp #{tail or code}"
    )


def attributed(text: str) -> bytes:
    raw = text.encode("utf-8")
    size = bytes([len(raw)]) if len(raw) < 0x80 else b"\x81" + len(raw).to_bytes(2, "little")
    return b"\x04\x0bstreamtyped\x84\x01NSString\x01\x94\x84\x01+" + size + raw + b"\x86\x84"


def make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)")
    con.execute(
        "CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, "
        "handle_id INTEGER, is_from_me INTEGER, date INTEGER)"
    )
    con.executemany("INSERT INTO handle VALUES (?, ?)", [(1, SENDER), (2, OTHER)])
    con.commit()
    con.close()


def add(path: Path, text, at: float, *, sender: str = SENDER, from_me: int = 0) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "INSERT INTO message (text, attributedBody, handle_id, is_from_me, date) VALUES (?, ?, ?, ?, ?)",
        (
            text if isinstance(text, str) else None,
            text if isinstance(text, bytes) else None,
            1 if sender == SENDER else 2,
            from_me,
            int((at - APPLE) * 1_000_000_000),
        ),
    )
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "chat.db"
        make_db(self.db)
        env = mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.dir), **ENV})
        env.start()
        self.addCleanup(env.stop)
        for k in ("JARVIS_ZAIM_QUESTION_DISABLE", "JARVIS_RELOGIN_DISABLE", "DEBUG"):
            os.environ.pop(k, None)
        self.addCleanup(audit.clear_secrets)
        self.rule = q.load_rules(CFG)[0]
        self.t0 = time.time() - 60


class RulesTest(Base):
    def test_only_paypay_card_is_allowed(self) -> None:
        self.assertEqual([r["id"] for r in CFG["question_auto"]], ["paypay_card"])
        self.assertIsNone(q.rule_for([self.rule], {"website": "PayPay銀行"}))
        self.assertIsNone(q.rule_for([self.rule], {"website": "PayPayカード ゴールド"}))
        self.assertIsNotNone(q.rule_for([self.rule], {"website": "PayPayカード"}))

    def test_no_sender_or_disabled_means_off(self) -> None:
        with redirect_stderr(io.StringIO()):
            self.assertEqual(q.load_rules(CFG, {}), [])
        self.assertEqual(q.load_rules(CFG, {**ENV, "JARVIS_ZAIM_QUESTION_DISABLE": "1"}), [])

    def test_sender_value_is_not_in_the_repo_or_repr(self) -> None:
        self.assertNotIn(SENDER, repr(self.rule))
        for raw in CFG["question_auto"]:
            self.assertNotIn("senders", raw)


class ReadCodeTest(Base):
    def read(self):
        code = q.read_code(self.rule, since_epoch=self.t0, db=self.db)
        return code.reveal() if code else None

    def test_reads_text_and_attributed_body(self) -> None:
        add(self.db, body(CODE), self.t0 + 5)
        self.assertEqual(self.read(), CODE)
        add(self.db, attributed(body(CODE2)), self.t0 + 9)
        self.assertEqual(self.read(), CODE2)

    def test_newest_of_two(self) -> None:
        add(self.db, body(CODE2), self.t0 + 9)
        add(self.db, body(CODE), self.t0 + 5)
        self.assertEqual(self.read(), CODE2)

    def test_ignores_what_must_not_be_used(self) -> None:
        add(self.db, body(CODE), self.t0 - 1)  # 押す前の古いコード
        add(self.db, body(CODE), self.t0 + self.rule.window_sec + 1)  # 遅すぎる
        add(self.db, body(CODE), self.t0 + 5, sender=OTHER)  # 別の送り主
        add(self.db, body(CODE), self.t0 + 5, from_me=1)  # 自分が送った物
        add(self.db, body(CODE, tail=CODE2), self.t0 + 5)  # 末尾のコードが違う
        add(self.db, f"認証コード {CODE}", self.t0 + 5)  # 型が違う
        add(self.db, body(CODE).replace("yahoo.co.jp", "yahoo.example"), self.t0 + 5)  # 別のドメイン
        self.assertIsNone(self.read())

    def test_waits_for_a_late_message(self) -> None:
        now = [self.t0 + 1]

        def sleep(sec: float) -> None:
            now[0] += sec
            if now[0] >= self.t0 + 20 and not self.read():
                add(self.db, body(CODE), self.t0 + 19)

        code = q.wait_code(
            self.rule, since_epoch=self.t0, timeout_sec=90, db=self.db, clock=lambda: now[0], sleep=sleep
        )
        self.assertEqual(code.reveal(), CODE)

    def test_gives_up_at_the_limit(self) -> None:
        now = [self.t0 + 1]

        def wait(timeout: float):
            return q.wait_code(
                self.rule, since_epoch=self.t0, timeout_sec=timeout, db=self.db,
                clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
            )

        self.assertIsNone(wait(90))
        self.assertLess(now[0], self.t0 + 100)
        self.assertIsNone(wait(9999))  # 押してからの時間の上限でも止まる
        self.assertLess(now[0], self.t0 + self.rule.window_sec + 10)

    def test_unreadable_db_has_no_detail(self) -> None:
        with self.assertRaises(OtpFetchError) as cm:
            q.read_code(self.rule, since_epoch=self.t0, db=self.dir / "none.db")
        text = "".join(traceback.format_exception(type(cm.exception), cm.exception, cm.exception.__traceback__))
        self.assertIn("messages_db_unreadable", text)
        self.assertNotIn(SENDER, text)
        self.assertNotIn("sqlite3", text)

    def test_db_is_not_written(self) -> None:
        add(self.db, body(CODE), self.t0 + 5)
        before = self.db.read_bytes()
        self.read()
        self.assertEqual(self.db.read_bytes(), before)

    def test_code_object_never_prints(self) -> None:
        c = q.OneTimeCode(CODE)
        self.assertNotIn(CODE, f"{c} {c!r} {[c]}")


class PlanTest(Base):
    NOW = datetime(2027, 1, 1, 9, 0, tzinfo=q.JST)

    def plan(self, now=None, rows=None, **row):
        base = {"website": "PayPayカード", "last_updated": "2026-12-30T11:37:17+0900", "notice": None}
        kw = {"ignore_recent": row.pop("ignore_recent", False)}
        return q.plan(self.rule, rows if rows is not None else [{**base, **row}], now=now or self.NOW, db=self.db, **kw)

    def test_press_when_quiet_or_expired(self) -> None:
        self.assertEqual(self.plan(), ("press", ""))
        self.assertEqual(
            self.plan(notice="追加の質問の入力有効期限が切れました。再度更新をお試しください。"), ("press", "")
        )

    def test_skip_right_after_an_update(self) -> None:
        self.assertEqual(self.plan(last_updated="2027-01-01T07:00:00+0900"), ("skip", "recently_updated"))
        night = datetime(2027, 1, 1, 5, 0, tzinfo=q.JST)  # 日付は変わったが 5.5 時間後
        self.assertEqual(self.plan(night, last_updated="2026-12-31T23:30:00+0900"), ("skip", "recently_updated"))
        self.assertEqual(self.plan(last_updated="2027-01-01T07:00:00+0900", ignore_recent=True), ("press", ""))
        self.assertEqual(self.plan(processing=True), ("skip", "in_progress"))

    def test_open_question_and_login_error_go_to_a_person(self) -> None:
        self.assertEqual(self.plan(notice="追加の入力が必要です。「連携設定」より"), ("human", "question_open"))
        self.assertEqual(self.plan(notice="ログインの有効期限が切れました。"), ("human", "notice"))
        self.assertEqual(self.plan(rows=[]), ("human", "row_not_single"))

    def test_once_a_day(self) -> None:
        ledger.record_attempt("paypay_card", "pressed", now=self.NOW)
        noon = self.NOW + timedelta(hours=3)
        self.assertEqual(self.plan(noon), ("skip", "daily_limit"))
        self.assertEqual(self.plan(noon, ignore_recent=True), ("skip", "daily_limit"))
        self.assertEqual(self.plan(noon + timedelta(days=1)), ("press", ""))

    def test_does_not_press_when_messages_cannot_be_read(self) -> None:
        self.db.unlink()
        self.assertEqual(self.plan(), ("human", "messages_db_missing"))


class RowStateTest(unittest.TestCase):
    OLD = "追加の質問の入力有効期限が切れました。再度更新をお試しください。"

    def state(self, row, sent=None, pressed=10.0):
        return q.row_state(row, started_at="2026-12-31T11:30:11+0900", old_notice=self.OLD, sent_ago=sent, pressed_ago=pressed)

    def test_states(self) -> None:
        old = "2026-12-19T12:57:11+0900"
        ask = "追加の入力が必要です。「連携設定」より、追加の質問をご入力ください。"
        self.assertEqual(self.state(None), "pending")
        self.assertEqual(self.state({"last_updated": "2026-12-31T11:34:40+0900"}), "updated")
        self.assertEqual(self.state({"last_updated": old, "notice": self.OLD}), "pending")
        self.assertEqual(self.state({"last_updated": old, "notice": self.OLD, "processing": True}, pressed=90), "pending")
        self.assertEqual(self.state({"last_updated": old, "notice": self.OLD}, pressed=90), "needs_human")
        self.assertEqual(self.state({"last_updated": old, "notice": ask, "processing": True}), "question")
        self.assertEqual(self.state({"last_updated": old, "notice": ask}, sent=5), "pending")
        self.assertEqual(self.state({"last_updated": old, "notice": ask}, sent=60), "needs_human")
        self.assertEqual(self.state({"last_updated": old, "notice": "ログインの有効期限が切れました。"}), "needs_human")

    def test_parser_reads_processing(self) -> None:
        got = parse_online_accounts_html(FakeZaim(None).html("running"))
        self.assertTrue(got[0]["processing"])
        self.assertFalse(parse_online_accounts_html(FakeZaim(None).html("idle"))[0]["processing"])


# ---------------------------------------------------------------- 偽の Zaim（画面）


def _browser_ok() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            return Path(pw.chromium.executable_path).exists()
    except Exception:
        return False


HAS_BROWSER = _browser_ok()


class FakeZaim:
    """本物の部品（class 名・h2・answer[answer]・再読み込みしないとメニューが変わらない）をまねた画面。"""

    def __init__(self, on_press, *, modal: str = "code", heading: str = "PayPayカード", asks: bool = True):
        self.on_press, self.modal, self.heading, self.asks = on_press, modal, heading, asks
        self.state = "expired"
        self.presses = 0
        self.answers: list[str] = []
        self.forbidden: list[str] = []

    def html(self, state: str) -> str:
        S = "OnlineAccountSummary-module__"
        now = datetime.now(q.JST) + timedelta(seconds=2)
        at = now if state == "done" else datetime(2026, 12, 19, 12, 57, 11)
        notice = {
            "expired": "追加の質問の入力有効期限が切れました。再度更新をお試しください。",
            "running": "追加の質問の入力有効期限が切れました。再度更新をお試しください。",
            "ask": "追加の入力が必要です。「連携設定」より、追加の質問をご入力ください。",
        }.get(state, "")
        proc = f'<div class="{S}textMuted___a">更新中...</div>' if state in ("running", "ask", "sent") else ""
        note = f'<div class="{S}textNotice___a">{notice}</div>' if notice else ""
        items = (
            [("追加の質問を入力する", "ask()"), ("追加の質問をリセット", "go('/bad/reset')")]
            if state == "ask"
            else [("連携データを更新", "go('/press')"), ("ログイン情報を修正", "go('/bad/login')")]
        ) + [("連携を解除", "go('/bad/unlink')")]
        lis = "".join(f'<li><div onclick="{fn}">{label}</div></li>' for label, fn in items)
        fields = {
            "code": '<div><label>送信された確認コードを入力してください（半角数字）</label><input type="text" name="answer[answer]"></div>',
            "login": '<label>Yahoo! JAPAN ID</label><input type="text"><label>パスワード</label><input type="password">',
            "other": '<div><label>秘密の質問の答え（テキスト入力）</label><input type="text" name="answer[answer]"></div>',
        }[self.modal]
        updated = f"最終更新：{at.year}年{at.month:02d}月{at.day:02d}日 {at:%H:%M:%S}（自動取得非対応）"
        return f"""<html><body><input type="text" placeholder="銀行名やカード名で検索する">
<table><tr><td class="{S}name___a"><div>{note}<div class="{S}websiteName___a">PayPayカード</div>
<div class="{S}accountName___a">PayPayカード</div><div class="{S}textMuted___a">{updated}</div>{proc}</div>
<div><a class="PulldownMenu-module__title___a" onclick="document.getElementById('m').style.display='block'"><div> 連携設定</div></a>
<ul id="m" style="display:none">{lis}</ul></div></td></tr></table><div id="top"></div>
<script>
function go(u, b) {{ fetch(u, {{method: 'POST', body: b || ''}}); document.getElementById('m').style.display = 'none'; }}
function ask() {{ document.getElementById('top').innerHTML = `<div class="modal"><div class="modalHeader"><h2>{self.heading}</h2></div>
<div class="modalBody">{fields}<button onclick="send()">送信</button><p>なるべく素早く入力してください。</p></div></div>`; }}
function send() {{ const i = document.querySelector('#top input'); go('/answer', i.value); document.getElementById('top').innerHTML = ''; }}
document.addEventListener('keydown', e => {{ if (e.key === 'Escape') document.getElementById('top').innerHTML = ''; }});
</script></body></html>"""

    def handle(self, route) -> None:
        url, method = route.request.url, route.request.method
        if method == "POST":
            if url.endswith("/press"):
                self.presses += 1
                self.state = "running"
                self.on_press()
            elif url.endswith("/answer"):
                self.answers.append(route.request.post_data or "")
                self.state = "sent"
            else:
                self.forbidden.append(url)
            route.fulfill(status=200, body="ok")
            return
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=self.html(self.state))
        nxt = {"running": "ask" if self.asks else "done", "sent": "done"}
        self.state = nxt.get(self.state, self.state)


@unittest.skipUnless(HAS_BROWSER, "Playwright の Chromium が無い")
class ScreenFlowTest(Base):
    """--question-only を、偽の Zaim と偽の chat.db で最初から最後まで通す。"""

    def run_flow(self, fake: FakeZaim, *, args=None, wait_sec: int = 20) -> tuple[int, str]:
        from playwright.sync_api import sync_playwright

        import jarvis_zaim_bank_sync_manual as m

        storage = self.dir / "storage.json"
        storage.write_text("{}", encoding="utf-8")

        def open_session(pw, *, headless):
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/*", fake.handle)
            real = page.wait_for_timeout
            page.wait_for_timeout = lambda ms: real(ms / 20)
            m.open_online(page)
            return browser, types.SimpleNamespace(), page

        out = io.StringIO()
        with sync_playwright():  # 起動できることだけ先に確かめる
            pass
        with mock.patch.multiple(
            m,
            open_session=open_session,
            save_snapshot=lambda snap: None,
            LOG_DIR=self.dir / "logs",
            PLAYWRIGHT_LOCK=self.dir / "logs" / "zaim_playwright.lock",
        ), mock.patch.object(m.zaim, "STORAGE_STATE", storage), mock.patch.object(
            m.zaim, "save_storage_state", lambda ctx: None
        ), mock.patch.object(q.login_otp, "MESSAGES_DB", self.db), mock.patch.object(
            ledger, "is_night", lambda now: False
        ), redirect_stdout(out), redirect_stderr(out):
            rc = m.main((args or ["--question-only"]) + ["--headless", "--wait-sec", str(wait_sec)])
        text = out.getvalue()
        # どの道筋でも、コードと送り主は出力にも残るファイルにも出ない
        files = "".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in self.dir.rglob("*")
            if p.is_file() and p.name != "chat.db"
        )
        for secret in (CODE, CODE2, SENDER, "他の人には"):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, files)
        self.assertEqual(fake.forbidden, [])
        self.assertFalse((self.dir / "logs" / "zaim_playwright.lock").exists())
        return rc, text

    def short_wait(self) -> None:
        orig = q.load_rules

        def quick(cfg, environ=None):
            return [q.Rule(**{**r.__dict__, "code_wait_sec": 1}) for r in orig(cfg, environ)]

        p = mock.patch.object(q, "load_rules", quick)
        p.start()
        self.addCleanup(p.stop)

    def test_question_is_answered_once(self) -> None:
        add(self.db, body(CODE2), time.time() - 5)  # 押す前の古いコード
        fake = FakeZaim(lambda: add(self.db, attributed(body(CODE)), time.time() + 0.1))
        rc, text = self.run_flow(fake)
        self.assertEqual((rc, fake.presses, fake.answers), (0, 1, [CODE]), text)
        self.assertIn('"question": "sent"', text)
        # 同じ日の 2 回目は画面も開かない
        rc, text = self.run_flow(fake)
        self.assertEqual((rc, fake.presses), (0, 1))
        self.assertIn("daily_limit", text)

    def test_manual_only_handles_the_account_too(self) -> None:
        fake = FakeZaim(lambda: add(self.db, body(CODE), time.time() + 0.1))
        rc, text = self.run_flow(fake, args=["--manual-only"])
        self.assertEqual((rc, fake.presses, fake.answers), (0, 1, [CODE]), text)

    def test_no_question_needs_no_code(self) -> None:
        fake = FakeZaim(lambda: None, asks=False)
        rc, text = self.run_flow(fake)
        self.assertEqual((rc, fake.presses, fake.answers), (0, 1, []), text)
        self.assertNotIn('"question"', text)

    def assert_left_to_a_person(self, fake: FakeZaim, reason: str) -> None:
        rc, text = self.run_flow(fake)
        self.assertEqual((rc, fake.presses, fake.answers), (3, 1, []), text)
        self.assertIn(f'"question": "{reason}"', text)

    def test_no_message(self) -> None:
        self.short_wait()
        self.assert_left_to_a_person(FakeZaim(lambda: None), "no_code")

    def test_login_form_is_left_alone(self) -> None:
        fake = FakeZaim(lambda: add(self.db, body(CODE), time.time() + 0.1), modal="login")
        self.assert_left_to_a_person(fake, "login_form")

    def test_other_question_and_other_account(self) -> None:
        def arrive() -> None:
            add(self.db, body(CODE), time.time() + 0.1)

        self.assert_left_to_a_person(FakeZaim(arrive, modal="other"), "other_question")
        ledger.ledger_path().unlink()
        self.assert_left_to_a_person(FakeZaim(arrive, heading="PayPay銀行"), "account_mismatch")

    def test_list_does_not_press(self) -> None:
        fake = FakeZaim(lambda: None)
        rc, text = self.run_flow(fake, args=["--question-only", "--list"])
        self.assertEqual((rc, fake.presses), (0, 0), text)
        self.assertIn("PayPayカード", text)

    def test_fill_error_does_not_leak(self) -> None:
        def boom(inp, btn, code, page):
            raise RuntimeError(f'Call log: fill("{code}")')

        fake = FakeZaim(lambda: add(self.db, body(CODE), time.time() + 0.1))
        with mock.patch.object(q, "fill_form", boom):
            self.assert_left_to_a_person(fake, "error_RuntimeError")


class WiringTest(unittest.TestCase):
    def test_daily_runner_updates_before_csv_and_never_stops_it(self) -> None:
        src = (REPO / "launchd" / "zaim_csv_weekly_runner.sh").read_text(encoding="utf-8")
        i = src.index("--question-only")
        self.assertLess(i, src.index('while ! mkdir "$PW_LOCK"'))
        self.assertLess(i, src.index("zaim_csv_export.py\" \\"))
        self.assertIn("|| true", src[i : i + 200])

    @unittest.skipUnless(shutil.which("zsh"), "zsh がない")
    def test_csv_still_runs_when_the_question_step_fails(self) -> None:
        """runner を偽の HOME・偽の Python で動かす。質問の段が失敗しても CSV の取込みに進み、ロックは残らない。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            zaim = repo / "215_kamiooya/C1_cursor/finance/zaim_budget_sync"
            zaim.mkdir(parents=True)
            (zaim / ".zaim_storage_state.json").write_text("{}")
            (repo / "launchd").mkdir()
            runner = repo / "launchd" / "zaim_csv_weekly_runner.sh"
            shutil.copy(REPO / "launchd" / runner.name, runner)
            (repo / ".env.jarvis_private").write_text(f"ZAIM_QUESTION_SENDERS_PAYPAY_CARD='{SENDER}'\n")
            logs = root / "home/Library/Logs/jarvis_zaim"
            py = root / "home/selenium_env/venv/bin/python"
            py.parent.mkdir(parents=True)
            calls = root / "calls.txt"
            py.write_text(
                "#!/bin/sh\n"
                '[ "$1" = "-" ] && exit 0\n'  # 状態の書き込みは成功させる
                f'echo "$1 $2 sender=${{#ZAIM_QUESTION_SENDERS_PAYPAY_CARD}} csvlock=$(ls -d "{logs}"/zaim_csv_weekly.lock | wc -l | tr -d " ")" >>"{calls}"\n'
                "exit 1\n"
            )
            py.chmod(0o755)
            env = {"HOME": str(root / "home"), "PATH": "/usr/bin:/bin"}
            subprocess.run(["zsh", str(runner)], env=env, timeout=60, check=False, capture_output=True)
            got = calls.read_text().splitlines()
            self.assertEqual(
                got[0],
                f"scripts/jarvis_zaim_bank_sync_manual.py --question-only sender={len(SENDER)} csvlock=1",
            )
            # 質問の段の次は、連携設定ページの写しの確認（アイテム825・読むだけ）。それが失敗しても CSV の取込みに進む
            self.assertIn("jarvis_zaim_link_kpi.py --snapshot-today", got[1])
            self.assertIn("jarvis_zaim_online_accounts.py --fetch", got[2])
            csv = next(i for i, line in enumerate(got) if "zaim_csv_export.py" in line)
            self.assertGreater(csv, 2)
            self.assertIn("rc=1", (logs / "question_update.log").read_text())
            self.assertIn("snapshot_daily rc=1", (logs / "snapshot_daily.log").read_text())
            self.assertEqual(list(logs.glob("*.lock")), [])

    def test_no_other_fetcher_uses_it(self) -> None:
        users = [
            p.name
            for p in (REPO / "scripts").glob("*.py")
            if "jarvis_zaim_question_otp" in p.read_text(encoding="utf-8", errors="ignore")
            and p.name != "jarvis_zaim_question_otp.py"
        ]
        self.assertEqual(users, ["jarvis_zaim_bank_sync_manual.py"])


if __name__ == "__main__":
    unittest.main()
