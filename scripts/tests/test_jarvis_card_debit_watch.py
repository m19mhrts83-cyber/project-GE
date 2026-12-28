"""jarvis_card_debit_watch.py のテスト（ネット・画面・ログインなし）。

Gmail・Vpass・Supabase は必ず偽物に差し替え、.env も読まない。口座・金額・日付はすべて架空。
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_card_debit_watch as mod  # noqa: E402

TODAY = date(2030, 1, 15)
DUE = "2030-01-26"
OLIVE = "olive_infinite"


class FakeSupabase:
    """表ごとの行を返し、upsert と eq の中身を覚える。"""

    def __init__(self, **tables):
        self.tables, self.upserts, self.eqs = tables, [], []

    def table(self, name):
        query = mock.MagicMock()
        for step in ("select", "in_", "order", "limit"):
            getattr(query, step).return_value = query
        query.eq.side_effect = lambda key, value: (self.eqs.append((name, key, value)), query)[1]
        query.upsert.side_effect = lambda row, **_: (self.upserts.append(row), query)[1]
        query.execute.return_value = types.SimpleNamespace(data=self.tables.get(name, []))
        return query


def gmail(*messages):
    """scan_gmail が呼ぶ list → get だけを持つ偽物。どの検索にも同じ一覧を返す。"""
    by_id = {m["id"]: m for m in messages}
    svc = mock.MagicMock()
    api = svc.users.return_value.messages.return_value
    api.list.return_value.execute.return_value = {"messages": [{"id": i} for i in by_id]}
    api.get.side_effect = lambda userId, id, format: mock.Mock(execute=lambda: by_id[id])
    return svc


def mail(mid, subject, body, sent="Thu, 10 Jan 2030 09:00:00 +0900"):
    data = base64.urlsafe_b64encode(body.encode()).decode()
    headers = [{"name": "Subject", "value": subject}, {"name": "Date", "value": sent}]
    return {"id": mid, "payload": {"mimeType": "text/html", "headers": headers, "body": {"data": data}}}


class Base(unittest.TestCase):
    def setUp(self):
        self.settings: dict[str, str] = {}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state_path = self.tmp / "state" / "card_debit_watch.json"
        self.sb = FakeSupabase(liquidity_snapshots=[{"balance_jpy": "30000.0"}])
        for name, value in {
            "personal_value": lambda key: self.settings.get(key, ""),
            "today_jst": lambda: TODAY,
            "STATE_PATH": self.state_path,
            "MANUAL": self.tmp,
            "_sb": lambda: self.sb,
            "gmail_service": mock.Mock(side_effect=AssertionError("Gmail を開いた")),
            "fetch_vpass_payment": mock.Mock(side_effect=AssertionError("Vpass を開いた")),
        }.items():
            patcher = mock.patch.object(mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_state(self, **state):
        self.state_path.parent.mkdir(exist_ok=True)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def read_state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mod.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class SettingTests(Base):
    def test_account_order_is_setting_then_last_record(self):
        self.assertEqual(mod.account_id({}), "")
        self.assertEqual(mod.account_id({"smbc_account_id": "bank_old"}), "bank_old")
        self.settings["CARD_DEBIT_ACCOUNT_ID"] = "bank_new"
        self.assertEqual(mod.account_id({"smbc_account_id": "bank_old"}), "bank_new")

    def test_threshold_falls_back_when_empty_or_broken(self):
        for raw, want in (("", 5), ("abc", 5), ("1,000", 1000)):
            self.settings["CARD_DEBIT_LEAD_DAYS"] = raw
            self.assertEqual(mod.env_int("CARD_DEBIT_LEAD_DAYS", 5), want)

    def test_token_default_order(self):
        with self.assertRaises(FileNotFoundError):
            mod.gmail_token_path()
        for name in reversed(mod.TOKEN_NAMES):
            (self.tmp / name).touch()
            self.assertEqual(mod.gmail_token_path().name, name)

    def test_custom_token_never_falls_back_to_another_account(self):
        (self.tmp / mod.TOKEN_NAMES[0]).touch()
        self.settings["CARD_DEBIT_GMAIL_TOKEN_PATH"] = str(self.tmp / "token_x.json")
        with self.assertRaises(FileNotFoundError):
            mod.gmail_token_path()
        (self.tmp / "token_x.json").touch()
        self.assertEqual(mod.gmail_token_path().name, "token_x.json")

    def test_no_personal_values_in_code(self):
        text = Path(mod.__file__).read_text(encoding="utf-8")
        for word in ("/Users/", "kariya", "刈谷", "@gmail.com"):
            self.assertNotIn(word, text)


class MailTests(Base):
    def test_amount_and_due_from_html(self):
        body = "<p>Ｏｌｉｖｅ ＩＮＦ</p>お支払い金額：12,345&nbsp;円<br>お支払い日 1月26日"
        hit, = mod.scan_gmail(gmail(mail("a", "お支払い金額のお知らせ", body)))
        self.assertEqual((hit["card_id"], hit["amount_jpy"], hit["due_date"]), (OLIVE, 12345, DUE))
        self.assertEqual((hit["notice_date"], hit["amount_pending"]), ("2030-01-10", False))

    def test_amount_hidden_uses_default_day(self):
        self.settings["CARD_DEBIT_DEFAULT_DUE_DAY"] = "5"
        hit, = mod.scan_gmail(gmail(mail("a", "お支払い金額のお知らせ", "Olive INF のお支払い")))
        self.assertEqual((hit["amount_jpy"], hit["due_date"]), (None, "2030-02-05"))

    def test_usage_notice_and_unknown_card_are_skipped(self):
        usage = mail("a", "ご利用のお知らせ", "Olive INF 合計 1,000円")
        unknown = mail("b", "お支払い金額のお知らせ", "カードX 合計 1,000円")
        self.assertEqual(mod.scan_gmail(gmail(usage, unknown)), [])

    def test_due_guide_without_card_name_goes_to_primary(self):
        hit, = mod.scan_gmail(gmail(mail("a", "お支払い日のご案内", "お支払い日 1月26日")))
        self.assertEqual((hit["card_id"], hit["mail_kind"]), (OLIVE, "due_guide"))

    def test_default_due_crosses_the_year(self):
        self.assertEqual(mod.default_due(date(2030, 12, 27)), date(2031, 1, 26))


class AlertTests(Base):
    def alerts(self, amount=40000, balance=30000, **kwargs):
        cards = {OLIVE: {"primary": True, "amount_jpy": amount, "due_date": DUE}}
        return mod.build_alerts(cards, balance, **kwargs)

    def test_shortfall_warns(self):
        alert, = self.alerts()
        self.assertEqual((alert["level"], alert["smbc_shortfall"]), ("warn", 10000))
        self.assertEqual(alert["href"], f"/money-ops?due={DUE}&need=40000&card={OLIVE}")

    def test_enough_balance_is_only_attention(self):
        self.assertEqual(self.alerts(balance=50000)[0]["level"], "attention")

    def test_threshold_setting_is_used(self):
        self.settings["CARD_DEBIT_OLIVE_WARN_YEN"] = "40000"
        self.assertEqual(self.alerts(balance=50000)[0]["level"], "warn")

    def test_settled_and_plan_ready(self):
        self.assertEqual(self.alerts(settled_due=DUE), [])
        self.assertEqual(self.alerts(plan_ready_due=DUE)[0]["level"], "attention")


class MainTests(Base):
    def test_manual_set_writes_state_and_meta(self):
        self.settings.update(CARD_DEBIT_ACCOUNT_ID="bank_x", CARD_DEBIT_ACCOUNT_LABEL="銀行X")
        code, out, _ = self.run_main("--set", OLIVE, "--amount", "40000", "--due", DUE)
        self.assertEqual(code, 0)
        self.assertIn("- 銀行X: 30,000円", out)
        self.assertIn(("liquidity_snapshots", "account_id", "bank_x"), self.sb.eqs)
        state = self.read_state()
        self.assertEqual((state["smbc_account_id"], state["smbc_balance_jpy"]), ("bank_x", 30000))
        self.assertEqual(state["cards"][OLIVE]["amount_jpy_manual"], 40000)
        self.assertEqual([r["key"] for r in self.sb.upserts], ["card_debit_watch_summary", "card_debit_lifecycle"])

    def test_without_setting_the_recorded_account_is_kept(self):
        self.write_state(smbc_account_id="bank_old", cards={})
        self.run_main("--no-gmail")
        self.assertIn(("liquidity_snapshots", "account_id", "bank_old"), self.sb.eqs)
        self.assertEqual(self.read_state()["smbc_account_id"], "bank_old")

    def test_unknown_account_is_told_and_not_read(self):
        code, out, err = self.run_main("--no-gmail")
        self.assertEqual(code, 0)
        self.assertIn("- 引落口座: —", out)
        self.assertIn("CARD_DEBIT_ACCOUNT_ID", err)
        self.assertNotIn("liquidity_snapshots", [t for t, _, _ in self.sb.eqs])

    def test_dry_run_writes_nothing(self):
        self.run_main("--dry-run", "--no-gmail")
        self.assertFalse(self.state_path.exists())
        self.assertEqual(self.sb.upserts, [])

    def test_gmail_failure_does_not_stop_the_rest(self):
        mod.gmail_service.side_effect = RuntimeError("つながらない")
        code, _, err = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("つながらない", err)
        self.assertEqual(len(self.sb.upserts), 2)

    def test_gmail_account_name_comes_from_the_token(self):
        mod.gmail_service.side_effect = None
        mod.gmail_service.return_value = (gmail(), "token_x.json")
        self.run_main()
        self.assertEqual(self.read_state()["gmail_account"], "x")

    def test_vpass_opens_only_while_pending(self):
        mod.fetch_vpass_payment.side_effect = None
        mod.fetch_vpass_payment.return_value = {"ok": True, "amount_jpy": 40000, "due_date": DUE}
        self.run_main("--no-gmail", "--fetch-vpass-if-pending")
        mod.fetch_vpass_payment.assert_called_once_with(headless=False)
        self.assertEqual(self.read_state()["cards"][OLIVE]["amount_jpy"], 40000)
        self.run_main("--no-gmail", "--fetch-vpass-if-pending")
        mod.fetch_vpass_payment.assert_called_once()
        self.run_main("--no-gmail", "--fetch-vpass", "--headless")
        mod.fetch_vpass_payment.assert_called_with(headless=True)

    def test_dismiss_due(self):
        self.write_state(cards={OLIVE: {"primary": True, "amount_jpy": 40000, "due_date": DUE}})
        self.assertEqual(self.run_main("--dismiss-due", "1/26")[0], 2)
        self.assertEqual(self.run_main("--dismiss-due", DUE)[0], 0)
        state = self.read_state()
        self.assertEqual((state["settled_due"], state["alerts"]), (DUE, []))

    def test_disabled_does_nothing(self):
        self.write_state(disabled=True)
        self.assertIn("disabled", self.run_main()[1])
        self.assertEqual(self.sb.upserts, [])


class VpassCallTests(unittest.TestCase):
    def test_headless_is_passed_and_errors_are_returned(self):
        fake = types.ModuleType("jarvis_vpass_payment_fetch")
        fake.fetch_olive_payment = mock.Mock(return_value={"ok": True})
        with mock.patch.dict(sys.modules, {"jarvis_vpass_payment_fetch": fake}):
            self.assertEqual(mod.fetch_vpass_payment(headless=True), {"ok": True})
            fake.fetch_olive_payment.assert_called_once_with(headless=True)
            fake.fetch_olive_payment.side_effect = RuntimeError("だめ")
            self.assertEqual(mod.fetch_vpass_payment(), {"ok": False, "error": "だめ"})


if __name__ == "__main__":
    unittest.main()
