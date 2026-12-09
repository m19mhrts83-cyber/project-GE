#!/usr/bin/env python3
"""財務連携の再ログイン P0（アイテム321）のテスト。架空の値・架空の chat.db だけを使う。

- 押す前の古いコードを拾わない／差出人不一致・汎用ヒントだけでは拾わない／振込・送金の語は拾わない
- 台帳（1日2回・夜間・停止）／監査ログに値が出ない／保存の関数（次→今・読み戻し・失敗時は両方残す）
- 送金経路（jarvis_transfer_otp の fetch_otp）とログイン経路が混ざらない
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_credential_store as store  # noqa: E402
import jarvis_login_otp as lo  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_gate as gate  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
APPLE_EPOCH = 978307200
FAKE_CODE = "482913"
FAKE_PASSWORD = "Zq7!fake-pass-Word"


class _TmpState(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.tmp)})
        self._env.start()
        audit.clear_secrets()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def audit_text(self) -> str:
        p = self.tmp / "relogin_audit.jsonl"
        return p.read_text(encoding="utf-8") if p.is_file() else ""


# ------------------------------------------------------------------ コード取得（ログイン専用）


class ExtractCodeTest(unittest.TestCase):
    def test_exact_digits_only(self) -> None:
        self.assertEqual(lo.extract_code(f"【テスト銀行】認証コードは {FAKE_CODE} です"), FAKE_CODE)
        # 4〜8 桁の何でも拾う動きはしない
        self.assertIsNone(lo.extract_code("暗証 1234 です"))
        self.assertIsNone(lo.extract_code("番号 1234567 です"))
        self.assertEqual(lo.extract_code("コード 12345678", digits=(8,)), "12345678")

    def test_ambiguous_returns_none(self) -> None:
        self.assertIsNone(lo.extract_code("111111 と 222222"))
        self.assertEqual(lo.extract_code("111111 と 111111"), "111111")

    def test_generic_hints_are_dropped(self) -> None:
        self.assertEqual(lo.specific_hints("三菱UFJ|ＭＵＦＧ|認証"), ["三菱UFJ", "ＭＵＦＧ"])
        self.assertEqual(lo.specific_hints("認証|ワンタイム|OTP"), [])
        self.assertEqual(lo.specific_hints(""), [])


def _make_chat_db(path: Path, rows: list[tuple[str, str | bytes | None, float]]) -> None:
    """rows: (handle_id, text, epoch_seconds)。text が bytes なら attributedBody に入れる。"""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)")
    con.execute(
        "CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, "
        "handle_id INTEGER, is_from_me INTEGER, date INTEGER)"
    )
    for i, (handle, text, epoch) in enumerate(rows, start=1):
        con.execute("INSERT INTO handle VALUES (?, ?)", (i, handle))
        t = text if isinstance(text, str) else None
        b = text if isinstance(text, bytes) else None
        con.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?, 0, ?)",
            (i, t, b, i, int((epoch - APPLE_EPOCH) * 1_000_000_000)),
        )
    con.commit()
    con.close()


class SmsLoginTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "chat.db"
        self.now = time.time()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def fetch(self, since: float, hint: str = "テスト銀行", **kw):
        return lo.fetch_login_sms_otp(
            sender_hint=hint, since_epoch=since, db=self.db, timeout_sec=1, poll_sec=0.01, **kw
        )

    def test_picks_code_that_arrived_after_click(self) -> None:
        click = self.now
        _make_chat_db(self.db, [("+81000", f"【テスト銀行】認証コード {FAKE_CODE}", click + 3)])
        self.assertEqual(self.fetch(click), FAKE_CODE)

    def test_old_code_before_click_is_ignored(self) -> None:
        click = self.now
        _make_chat_db(self.db, [("+81000", f"【テスト銀行】認証コード {FAKE_CODE}", click - 120)])
        with self.assertRaises(lo.OtpFetchError) as cm:
            lo.fetch_login_sms_otp(
                sender_hint="テスト銀行", since_epoch=click, db=self.db, timeout_sec=1, poll_sec=0.01
            )
        self.assertEqual(str(cm.exception), "sms_otp_timeout")

    def test_sender_mismatch_is_ignored(self) -> None:
        click = self.now
        _make_chat_db(self.db, [("+81000", f"【別の会社】認証コード {FAKE_CODE}", click + 2)])
        with self.assertRaises(lo.OtpFetchError):
            lo.fetch_login_sms_otp(
                sender_hint="テスト銀行", since_epoch=click, db=self.db, timeout_sec=1, poll_sec=0.01
            )

    def test_transfer_wording_is_never_used(self) -> None:
        click = self.now
        for body in (
            f"【テスト銀行】振込の認証コード {FAKE_CODE}",
            f"【テスト銀行】送金確認コード {FAKE_CODE}",
            f"【テスト銀行】お取引の認証コード {FAKE_CODE}",
        ):
            with self.subTest(body=body):
                _make_chat_db(self.db, [("+81000", body, click + 2)]) if not self.db.exists() else None
                con = sqlite3.connect(self.db)
                con.execute("UPDATE message SET text=?", (body,))
                con.commit()
                con.close()
                with self.assertRaises(lo.OtpFetchError):
                    lo.fetch_login_sms_otp(
                        sender_hint="テスト銀行",
                        since_epoch=click,
                        db=self.db,
                        timeout_sec=5,
                        poll_sec=0.01,
                    )

    def test_login_message_wins_over_newer_transfer_message(self) -> None:
        click = self.now
        _make_chat_db(
            self.db,
            [
                ("+81000", f"【テスト銀行】ログイン認証コード {FAKE_CODE}", click + 2),
                ("+81000", "【テスト銀行】振込認証コード 999999", click + 5),
            ],
        )
        self.assertEqual(self.fetch(click), FAKE_CODE)

    def test_generic_only_hint_is_refused(self) -> None:
        click = self.now
        _make_chat_db(self.db, [("+81000", f"認証コード {FAKE_CODE}", click + 2)])
        with self.assertRaises(lo.OtpFetchError) as cm:
            self.fetch(click, hint="認証")
        self.assertEqual(str(cm.exception), "sender_hint_required")

    def test_since_is_required(self) -> None:
        _make_chat_db(self.db, [("+81000", f"【テスト銀行】コード {FAKE_CODE}", self.now)])
        with self.assertRaises(lo.OtpFetchError) as cm:
            self.fetch(0)
        self.assertEqual(str(cm.exception), "since_required")

    def test_attributed_body_fallback(self) -> None:
        click = self.now
        text = f"【テスト銀行】認証コード {FAKE_CODE}".encode("utf-8")
        blob = b"\x00NSString" + b"\x01\x94\x84\x01\x2b" + bytes([len(text)]) + text
        _make_chat_db(self.db, [("+81000", blob, click + 2)])
        self.assertEqual(self.fetch(click), FAKE_CODE)

    def test_exception_text_has_no_code(self) -> None:
        click = self.now
        _make_chat_db(self.db, [("+81000", f"【別】コード {FAKE_CODE}", click + 2)])
        try:
            lo.fetch_login_sms_otp(
                sender_hint="テスト銀行", since_epoch=click, db=self.db, timeout_sec=1, poll_sec=0.01
            )
        except lo.OtpFetchError as e:
            self.assertNotIn(FAKE_CODE, str(e))


class GmailLoginTest(unittest.TestCase):
    def msg(self, *, frm: str, subject: str, body: str, internal_ms: int) -> dict:
        import base64

        return {
            "internalDate": str(internal_ms),
            "snippet": body[:40],
            "payload": {
                "headers": [{"name": "From", "value": frm}, {"name": "Subject", "value": subject}],
                "mimeType": "text/plain",
                "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
            },
        }

    def test_after_from_and_deny(self) -> None:
        after = 1_800_000_000_000
        good = self.msg(frm="テスト銀行 <a@example.com>", subject="ログイン", body=f"コード {FAKE_CODE}", internal_ms=after + 5000)
        old = self.msg(frm="テスト銀行 <a@example.com>", subject="ログイン", body="コード 111111", internal_ms=after - 5000)
        other = self.msg(frm="別会社 <b@example.com>", subject="ログイン", body="コード 222222", internal_ms=after + 5000)
        xfer = self.msg(frm="テスト銀行 <a@example.com>", subject="振込", body="コード 333333", internal_ms=after + 5000)
        pick = lambda ms: lo.pick_gmail_code(ms, hints=["テスト銀行"], digits=(6,), after_ms=after)  # noqa: E731
        self.assertEqual(pick([old, other, xfer, good]), FAKE_CODE)
        self.assertIsNone(pick([old, other, xfer]))

    def test_missing_internal_date_is_ignored(self) -> None:
        m = self.msg(frm="テスト銀行 <a@example.com>", subject="x", body="コード 444444", internal_ms=0)
        self.assertIsNone(lo.pick_gmail_code([m], hints=["テスト銀行"], digits=(6,), after_ms=1))

    def test_entry_requires_hint_and_since(self) -> None:
        with self.assertRaises(lo.OtpFetchError):
            lo.fetch_login_otp(otp_channel="gmail_api", sender_hint="認証", since_epoch=time.time())
        with self.assertRaises(lo.OtpFetchError):
            lo.fetch_login_otp(otp_channel="gmail_api", sender_hint="テスト銀行", since_epoch=0)

    def test_app_and_passkey_go_to_human(self) -> None:
        for ch in ("app_onetime_pw", "passkey_or_bio"):
            with self.assertRaises(lo.NeedsUserOtp):
                lo.fetch_login_otp(otp_channel=ch, sender_hint="x", since_epoch=1.0)
        self.assertIsNone(lo.fetch_login_otp(otp_channel="none", sender_hint="", since_epoch=1.0))


class PreflightTest(unittest.TestCase):
    def test_missing_db(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(lo.check_messages_access(Path(d) / "nope.db"), (False, "messages_db_missing"))

    def test_ok_and_body_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "chat.db"
            _make_chat_db(db, [("+81000", f"コード {FAKE_CODE}", time.time())])
            self.assertEqual(lo.check_messages_access(db), (True, "ok"))

    @unittest.skipIf(os.geteuid() == 0, "root は権限拒否にならない")
    def test_permission_denied_is_full_disk_access(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "chat.db"
            _make_chat_db(db, [("+81000", "x", time.time())])
            os.chmod(db, 0)
            try:
                ok, why = lo.check_messages_access(db)
            finally:
                os.chmod(db, stat.S_IRUSR | stat.S_IWUSR)
            self.assertFalse(ok)
            self.assertEqual(why, "full_disk_access_missing")

    def test_only_sms_channel_checks_db(self) -> None:
        with mock.patch.object(lo, "check_messages_access", return_value=(False, "x")) as m:
            self.assertEqual(lo.preflight("gmail_api"), (True, "ok"))
            m.assert_not_called()
            self.assertEqual(lo.preflight("sms_messages"), (False, "x"))

    def test_launchd_detection(self) -> None:
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "0"}, clear=False):
            os.environ.pop("JARVIS_LAUNCHD", None)
            self.assertFalse(lo.launched_by_launchd())
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "jp.example.zaim_bank_sync"}):
            self.assertTrue(lo.launched_by_launchd())
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "application.com.example.App"}):
            os.environ.pop("JARVIS_LAUNCHD", None)
            self.assertFalse(lo.launched_by_launchd())


# ------------------------------------------------------------------ 台帳


class LedgerTest(_TmpState):
    NOON = datetime(2026, 12, 7, 12, 0, tzinfo=JST)

    def test_daily_limit_two(self) -> None:
        self.assertTrue(ledger.check("mufg_ap", now=self.NOON).ok)
        ledger.record_attempt("mufg_ap", "ok", run_id="r1", now=self.NOON)
        self.assertTrue(ledger.check("mufg_ap", now=self.NOON).ok)
        ledger.record_attempt("mufg_ap", "otp_required", run_id="r2", now=self.NOON)
        d = ledger.check("mufg_ap", now=self.NOON)
        self.assertEqual((d.ok, d.reason), (False, "daily_limit"))
        # 他のサイトと翌日には影響しない
        self.assertTrue(ledger.check("sbi", now=self.NOON).ok)
        self.assertTrue(ledger.check("mufg_ap", now=self.NOON.replace(day=8)).ok)

    def test_night_window(self) -> None:
        for h, expect in ((6, False), (7, True), (21, True), (22, False), (23, False)):
            d = ledger.check("sbi", now=self.NOON.replace(hour=h))
            self.assertEqual(d.ok, expect, h)
        self.assertEqual(ledger.check("sbi", now=self.NOON.replace(hour=23)).reason, "night")
        self.assertTrue(ledger.check("sbi", now=self.NOON.replace(hour=23), enforce_night=False).ok)

    def test_stop_until_cleared(self) -> None:
        ledger.stop("sbi", "password_rejected", run_id="r1", now=self.NOON)
        self.assertEqual(ledger.check("sbi", now=self.NOON).reason, "stopped")
        self.assertTrue(ledger.clear_stop("sbi"))
        self.assertTrue(ledger.check("sbi", now=self.NOON).ok)
        self.assertFalse(ledger.clear_stop("sbi"))

    def test_global_off(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_RELOGIN_DISABLE": "1"}):
            self.assertEqual(ledger.check("sbi", now=self.NOON).reason, "global_off")

    def test_unreadable_ledger_is_not_treated_as_empty(self) -> None:
        (self.tmp / "relogin_ledger.json").write_text("{not json", encoding="utf-8")
        d = ledger.check("sbi", now=self.NOON)
        self.assertEqual((d.ok, d.reason), (False, "ledger_unreadable"))

    def test_ledger_holds_no_values(self) -> None:
        ledger.record_attempt("sbi", "ok", run_id="r1", now=self.NOON)
        raw = (self.tmp / "relogin_ledger.json").read_text(encoding="utf-8")
        self.assertEqual(set(json.loads(raw)["sites"]["sbi"]["attempts"][0]), {"at", "result", "run_id"})


# ------------------------------------------------------------------ 監査ログ


class AuditTest(_TmpState):
    def test_unknown_keys_dropped_and_secrets_scrubbed(self) -> None:
        audit.register_secret(FAKE_PASSWORD)
        row = audit.record(
            "x",
            run_id="r1",
            site="sbi",
            reason=f"failed with {FAKE_PASSWORD}",
            password=FAKE_PASSWORD,  # 許可されていないキー
            code=FAKE_CODE,  # 許可されていないキー
            check=FAKE_CODE,  # 許可キーでも、コードに見える値は伏せる
        )
        text = self.audit_text()
        self.assertNotIn(FAKE_PASSWORD, text)
        self.assertNotIn(FAKE_CODE, text)
        self.assertNotIn("password", row)
        self.assertEqual(row["check"], "***")
        self.assertIn("***", row["reason"])

    def test_long_text_truncated(self) -> None:
        row = audit.record("x", reason="a" * 500)
        self.assertLessEqual(len(row["reason"]), 81)

    def test_write_failure_does_not_raise(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": "/dev/null/x"}):
            row = audit.record("x", site="s")
        self.assertTrue(row.get("write_failed"))


# ------------------------------------------------------------------ 入力欄・ボタン（推測しない）


class _El:
    def __init__(self, visible: bool = True) -> None:
        self.visible = visible
        self.filled: str | None = None
        self.clicked = False

    def is_visible(self) -> bool:
        return self.visible

    def fill(self, v: str) -> None:
        self.filled = v

    def click(self) -> None:
        self.clicked = True


class _Loc:
    def __init__(self, els: list[_El]) -> None:
        self.els = els

    def count(self) -> int:
        return len(self.els)

    def nth(self, i: int) -> _El:
        return self.els[i]


class _Page:
    def __init__(self, css: dict[str, list[_El]], roles: dict[tuple[str, str], list[_El]] | None = None) -> None:
        self.css = css
        self.roles = roles or {}
        self.asked: list[str] = []

    def locator(self, sel: str) -> _Loc:
        self.asked.append(sel)
        return _Loc(self.css.get(sel, []))

    def get_by_role(self, role: str, name: str = "", exact: bool = False) -> _Loc:
        return _Loc(self.roles.get((role, name), []))


class ResolveFormTest(unittest.TestCase):
    def test_uses_only_configured_or_one_time_code_input(self) -> None:
        inp, btn = _El(), _El()
        page = _Page(
            {gate.DEFAULT_OTP_INPUT: [inp], "input[type='text']": [_El()], "input[type='password']": [_El()]},
            {("button", "認証する"): [btn]},
        )
        got_in, got_btn, why = gate.resolve_otp_form(page, {"otp_submit_text": "認証する"})
        self.assertEqual(why, "ok")
        self.assertIs(got_in, inp)
        self.assertIs(got_btn, btn)
        # 汎用の text / password 欄や「確認」「OK」を探しにいっていない
        self.assertEqual(page.asked, [gate.DEFAULT_OTP_INPUT])

    def test_no_default_input_means_human(self) -> None:
        page = _Page({"input[type='text']": [_El()]}, {("button", "OK"): [_El()]})
        self.assertEqual(gate.resolve_otp_form(page, {"otp_submit_text": "OK"})[2], "no_input")

    def test_two_visible_inputs_is_ambiguous(self) -> None:
        page = _Page({gate.DEFAULT_OTP_INPUT: [_El(), _El()]}, {("button", "OK"): [_El()]})
        self.assertEqual(gate.resolve_otp_form(page, {"otp_submit_text": "OK"})[2], "no_input")

    def test_hidden_duplicate_is_fine(self) -> None:
        a = _El()
        page = _Page({gate.DEFAULT_OTP_INPUT: [a, _El(visible=False)]}, {("button", "OK"): [_El()]})
        got, _btn, why = gate.resolve_otp_form(page, {"otp_submit_text": "OK"})
        self.assertEqual(why, "ok")
        self.assertIs(got, a)

    def test_no_submit_config_means_do_not_press(self) -> None:
        page = _Page({gate.DEFAULT_OTP_INPUT: [_El()]}, {("button", "確認"): [_El()]})
        self.assertEqual(gate.resolve_otp_form(page, {})[2], "no_submit")

    def test_configured_selectors(self) -> None:
        inp, btn = _El(), _El()
        page = _Page({"#otp": [inp], "#go": [btn]})
        got_in, got_btn, why = gate.resolve_otp_form(page, {"otp_input_selector": "#otp", "otp_submit_selector": "#go"})
        self.assertEqual((why, got_in, got_btn), ("ok", inp, btn))


class GateNamesTest(_TmpState):
    CFG = {
        "accounts": [
            {"id": "mufg_ap", "match": "★MUFG", "otp_channel": "sms"},
            {"id": "shiga", "match": "★滋賀銀行"},
        ]
    }
    NOON = datetime(2026, 12, 7, 12, 0, tzinfo=JST)

    def run_gate(self, names, **kw):
        defaults = dict(run_id="r1", launchd=True, try_otp=True, enforce_ledger=True)
        defaults.update(kw)
        return gate.gate_names(names, self.CFG, **defaults)

    def test_sms_account_skipped_when_chat_db_unreadable(self) -> None:
        with mock.patch.object(lo, "preflight", return_value=(False, "full_disk_access_missing")), mock.patch.object(
            ledger, "check", return_value=ledger.Decision(True)
        ):
            allowed, skipped = self.run_gate(["★MUFG(アパート経営)", "★滋賀銀行"])
        self.assertEqual(allowed, ["★滋賀銀行"])  # SMS を使わない口座は進められる
        self.assertEqual(skipped[0]["reason"], "preflight_failed")
        self.assertEqual(skipped[0]["detail"], "full_disk_access_missing")
        self.assertIn("full_disk_access_missing", self.audit_text())
        self.assertIn('"launchd": true', self.audit_text())

    def test_preflight_not_needed_without_try_otp(self) -> None:
        with mock.patch.object(lo, "preflight", return_value=(False, "x")) as pf, mock.patch.object(
            ledger, "check", return_value=ledger.Decision(True)
        ):
            allowed, skipped = self.run_gate(["★MUFG(アパート経営)"], try_otp=False)
        self.assertEqual((allowed, skipped), (["★MUFG(アパート経営)"], []))
        pf.assert_not_called()

    def test_ledger_gate_only_for_automatic_runs(self) -> None:
        ledger.record_attempt("shiga", "ok", now=datetime.now(JST))
        ledger.record_attempt("shiga", "ok", now=datetime.now(JST))
        with mock.patch.object(ledger, "is_night", return_value=False):
            allowed, skipped = self.run_gate(["★滋賀銀行"], try_otp=False)
            self.assertEqual(allowed, [])
            self.assertEqual(skipped[0]["skipped"], "daily_limit")
            # 人が名前を指定した実行（enforce_ledger=False）は止めない
            allowed, _ = self.run_gate(["★滋賀銀行"], try_otp=False, enforce_ledger=False)
            self.assertEqual(allowed, ["★滋賀銀行"])

    def test_site_id_never_collides_for_japanese_names(self) -> None:
        a = gate.site_id_for(None, "★滋賀銀行")
        b = gate.site_id_for(None, "★名古屋銀行")
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^[a-z0-9_]+$")

    def test_log_attempt_records_ledger_and_audit_without_values(self) -> None:
        n = {"name": "★MUFG", "ok": False, "reason": "otp_required", "otp": "needs_user", "channel": "sms_messages"}
        gate.log_attempt("★MUFG", self.CFG, n, run_id="r9", launchd=False)
        self.assertEqual(ledger.attempts_today("mufg_ap"), 1)
        self.assertIn('"attempt_no": 1', self.audit_text())


# ------------------------------------------------------------------ 保存の関数


class _FakeSecurity:
    """security コマンドの代わり。キーチェーンの中身を辞書で持つ。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.calls: list[list[str]] = []
        self.stdin: list[str] = []

    def __call__(self, cmd, input=None, capture_output=True, text=True):  # noqa: A002
        self.calls.append(list(cmd))
        out = mock.Mock(returncode=0, stdout="", stderr="")
        if cmd[:2] == ["security", "-i"]:
            self.stdin.append(input or "")
            m = re.search(r"-a (\S+) -s (\S+) -X (\S+)", input or "")
            self.items[(m.group(2), m.group(1))] = bytes.fromhex(m.group(3)).decode("ascii")
        elif cmd[1] == "find-generic-password":
            key = (cmd[cmd.index("-s") + 1], cmd[cmd.index("-a") + 1])
            if key in self.items:
                out.stdout = self.items[key] + "\n"
            else:
                out.returncode = 44
        elif cmd[1] == "delete-generic-password":
            self.items.pop((cmd[cmd.index("-s") + 1], cmd[cmd.index("-a") + 1]), None)
        return out


class _FlakyBackend(store.MemoryBackend):
    """読み戻しが違う値を返す保存先。"""

    name = "flaky"

    def get(self, site, field, slot):
        v = super().get(site, field, slot)
        return None if v is None else v + "x"


class _FailOnCurrent(store.MemoryBackend):
    name = "failcur"

    def set(self, site, field, slot, value):
        if slot == "current":
            raise store.CredentialStoreError("keychain_write_failed")
        super().set(site, field, slot, value)


class CredentialStoreTest(_TmpState):
    def test_next_then_promote_keeps_previous(self) -> None:
        be = store.MemoryBackend()
        be.set("nomura", "password", "current", "old-pass")
        store.save_next("nomura", "password", FAKE_PASSWORD, run_id="r1", backend=be)
        # 今の値は上書きされない
        self.assertEqual(store.read("nomura", "password", backend=be), "old-pass")
        self.assertEqual(store.read("nomura", "password", slot="next", backend=be), FAKE_PASSWORD)
        store.promote("nomura", "password", run_id="r1", backend=be)
        self.assertEqual(store.read("nomura", "password", backend=be), FAKE_PASSWORD)
        self.assertEqual(store.read("nomura", "password", slot="previous", backend=be), "old-pass")
        self.assertFalse(store.exists("nomura", "password", slot="next", backend=be))

    def test_readback_mismatch_fails_and_keeps_current(self) -> None:
        be = _FlakyBackend()
        be._d[("nomura", "password", "current")] = "old-pass"
        with self.assertRaises(store.CredentialStoreError) as cm:
            store.save_next("nomura", "password", FAKE_PASSWORD, run_id="r1", backend=be)
        self.assertEqual(str(cm.exception), "readback_mismatch")
        self.assertNotIn(FAKE_PASSWORD, str(cm.exception))
        self.assertEqual(be._d[("nomura", "password", "current")], "old-pass")

    def test_promote_failure_leaves_current_and_next(self) -> None:
        be = _FailOnCurrent()
        be._d[("nomura", "password", "current")] = "old-pass"
        store.save_next("nomura", "password", FAKE_PASSWORD, backend=be)
        with self.assertRaises(store.CredentialStoreError):
            store.promote("nomura", "password", backend=be)
        self.assertEqual(be._d[("nomura", "password", "current")], "old-pass")
        self.assertEqual(be._d[("nomura", "password", "next")], FAKE_PASSWORD)

    def test_promote_without_next_fails(self) -> None:
        with self.assertRaises(store.CredentialStoreError) as cm:
            store.promote("nomura", "password", backend=store.MemoryBackend())
        self.assertEqual(str(cm.exception), "no_next")

    def test_audit_has_item_time_store_but_never_values(self) -> None:
        be = store.MemoryBackend()
        be.set("nomura", "password", "current", "old-pass-VALUE")
        store.save_next("nomura", "password", FAKE_PASSWORD, run_id="run-1", backend=be)
        store.promote("nomura", "password", run_id="run-1", backend=be)
        text = self.audit_text()
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual([r["event"] for r in rows], ["cred_save_next", "cred_promote"])
        for r in rows:
            self.assertEqual(
                (r["site"], r["changed_field"], r["store"], r["run_id"], r["result"]),
                ("nomura", "password", "memory", "run-1", "ok"),
            )
            self.assertIn("at", r)
        for v in (FAKE_PASSWORD, "old-pass-VALUE"):
            self.assertNotIn(v, text)

    def test_names_are_validated(self) -> None:
        for bad in ("../x", "A B", "", "x" * 50):
            with self.assertRaises(store.CredentialStoreError):
                store.exists(bad, "password", backend=store.MemoryBackend())

    def test_default_backend_is_1password_and_swappable(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_CRED_BACKEND": ""}):
            self.assertEqual(store.default_backend().name, "1password")  # 65_（12/6）の本線
        with mock.patch.dict(os.environ, {"JARVIS_CRED_BACKEND": "keychain"}):
            self.assertEqual(store.default_backend().name, "keychain")
        with mock.patch.dict(os.environ, {"JARVIS_CRED_BACKEND": "nope"}):
            with self.assertRaises(store.CredentialStoreError):
                store.default_backend()

        class Custom(store.MemoryBackend):
            name = "custom"

        store.register_backend("custom", Custom)
        try:
            with mock.patch.dict(os.environ, {"JARVIS_CRED_BACKEND": "custom"}):
                store.save_next("nomura", "password", FAKE_PASSWORD, run_id="r")
        finally:
            store._BACKENDS.pop("custom", None)

    def test_keychain_value_never_on_argv_and_roundtrips(self) -> None:
        fake = _FakeSecurity()
        be = store.KeychainBackend(runner=fake)
        tricky = "p@ss \"quoted\" 'and' \\back $x 日本語"
        store.save_next("nomura", "password", tricky, run_id="r1", backend=be)
        for cmd in fake.calls:
            for part in cmd:
                self.assertNotIn(tricky, part)
                self.assertNotIn(FAKE_PASSWORD, part)
        # 値は標準入力（16 進）だけに載る。平文は載らない
        self.assertTrue(fake.stdin)
        self.assertNotIn(tricky, fake.stdin[0])
        self.assertEqual(store.read("nomura", "password", slot="next", backend=be), tricky)
        store.promote("nomura", "password", backend=be)
        self.assertEqual(store.read("nomura", "password", backend=be), tricky)
        self.assertFalse(store.exists("nomura", "password", slot="next", backend=be))
        self.assertNotIn(tricky, self.audit_text())

    def test_keychain_write_error_is_reported_without_value(self) -> None:
        def runner(cmd, input=None, capture_output=True, text=True):  # noqa: A002
            return mock.Mock(returncode=0, stdout="", stderr="security: SecKeychainItemCreate error -25308")

        with self.assertRaises(store.CredentialStoreError) as cm:
            store.save_next("nomura", "password", FAKE_PASSWORD, backend=store.KeychainBackend(runner=runner))
        self.assertNotIn(FAKE_PASSWORD, str(cm.exception))


# ------------------------------------------------------------------ 送金経路との分離


class SeparationTest(unittest.TestCase):
    IMPORT_TRANSFER = re.compile(r"^\s*(from|import)\s+jarvis_transfer_otp\b", re.M)
    IMPORT_LOGIN = re.compile(r"^\s*(from|import)\s+(jarvis_login_otp|jarvis_relogin_\w+|jarvis_credential_store)\b", re.M)

    def read(self, name: str) -> str:
        return (REPO / "scripts" / name).read_text(encoding="utf-8")

    def test_login_side_never_imports_transfer_fetch_otp(self) -> None:
        for name in (
            "jarvis_zaim_reconnect.py",
            "jarvis_zaim_bank_sync_manual.py",
            "jarvis_relogin_gate.py",
            "jarvis_relogin_ledger.py",
            "jarvis_relogin_audit.py",
            "jarvis_credential_store.py",
        ):
            src = self.read(name)
            self.assertIsNone(self.IMPORT_TRANSFER.search(src), name)
            self.assertNotIn("fetch_otp(", src.replace("fetch_login_otp(", ""), name)

    def test_login_otp_only_reuses_exceptions_and_token_path(self) -> None:
        src = self.read("jarvis_login_otp.py")
        m = re.search(r"from jarvis_transfer_otp import ([^\n]+)", src)
        self.assertIsNotNone(m)
        names = {n.strip() for n in m.group(1).split(",")}
        self.assertEqual(names, {"NeedsUserOtp", "OtpFetchError", "_token_path"})

    def test_transfer_side_never_touches_login_modules(self) -> None:
        for p in (REPO / "scripts").glob("*.py"):
            if re.search(r"transfer|ib_|airwallet", p.name) and p.name != "jarvis_transfer_otp.py":
                self.assertIsNone(self.IMPORT_LOGIN.search(p.read_text(encoding="utf-8")), p.name)
        self.assertIsNone(self.IMPORT_LOGIN.search(self.read("jarvis_transfer_otp.py")))

    def test_reconnect_does_not_fetch_codes(self) -> None:
        src = self.read("jarvis_zaim_reconnect.py")
        self.assertNotIn("fetch_login_otp", src)
        self.assertNotIn("fetch_otp", src)


if __name__ == "__main__":
    unittest.main()
