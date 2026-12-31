"""scripts/jarvis_zaim_bank_sync_manual.py の単体テスト（ネット・ブラウザ・Zaim には出ない）。

playwright と zaim_budget_apply は偽モジュールに差し替えて読み込む。口座名はすべて架空。
"""
from __future__ import annotations

import importlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

JST = ZoneInfo("Asia/Tokyo")
ENV_KEYS = (
    "JARVIS_ZAIM_BANK_SYNC_DEFAULT_NAMES",
    "JARVIS_ZAIM_BANK_SYNC_CFG",
    "JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG",
    "JARVIS_ZAIM_STATE_DIR",
    "JARVIS_ZAIM_LOG_DIR",
    "JARVIS_ZAIM_HEADLESS",
    "JARVIS_CAPTCHA_AI",
)


def _fake_modules(storage_state: Path) -> dict[str, types.ModuleType]:
    pw = types.ModuleType("playwright")
    pw_sync = types.ModuleType("playwright.sync_api")

    def _no_browser(*a, **k):  # pragma: no cover - 呼ばれたらテスト失敗
        raise AssertionError("ブラウザを起動しようとした")

    pw_sync.sync_playwright = _no_browser
    pw.sync_api = pw_sync
    zaim = types.ModuleType("zaim_budget_apply")
    zaim.STORAGE_STATE = storage_state
    zaim.is_login_page = lambda page: False
    zaim.save_storage_state = lambda ctx: None
    return {"playwright": pw, "playwright.sync_api": pw_sync, "zaim_budget_apply": zaim}


def load_module(env: dict[str, str], storage_state: Path):
    """環境変数を与えて新しく import する（モジュール定数は import 時に決まるため）。"""
    clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    clean.update(env)
    with mock.patch.dict(os.environ, clean, clear=True), mock.patch.dict(
        sys.modules, _fake_modules(storage_state)
    ):
        sys.modules.pop("jarvis_zaim_bank_sync_manual", None)
        mod = importlib.import_module("jarvis_zaim_bank_sync_manual")
    sys.modules.pop("jarvis_zaim_bank_sync_manual", None)
    return mod


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.storage = self.dir / "storage.json"
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for k in ENV_KEYS:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def mod(self, **env: str):
        return load_module(env, self.storage)


class PathTest(Base):
    def test_defaults_are_repo_relative_and_home(self) -> None:
        m = self.mod()
        self.assertEqual(m.STATE_PATH, REPO / ".jarvis_state" / "zaim_bank_sync.json")
        self.assertEqual(m.AUTO_STATE, REPO / ".jarvis_state" / "zaim_bank_auto.json")
        self.assertEqual(m.CFG_PATH, REPO / "config" / "zaim_bank_sync_watch.yaml")
        self.assertEqual(
            m.PRIVATE_CFG_PATH, REPO / ".jarvis_state" / "zaim_bank_sync_watch.private.json"
        )
        self.assertEqual(m.LOG_DIR, Path.home() / "Library" / "Logs" / "jarvis_zaim")
        self.assertEqual(m.PLAYWRIGHT_LOCK, m.LOG_DIR / "zaim_playwright.lock")

    def test_env_overrides(self) -> None:
        m = self.mod(
            JARVIS_ZAIM_STATE_DIR=str(self.dir / "st"),
            JARVIS_ZAIM_BANK_SYNC_CFG=str(self.dir / "c.yaml"),
            JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG=str(self.dir / "p.json"),
            JARVIS_ZAIM_LOG_DIR=str(self.dir / "logs"),
        )
        self.assertEqual(m.STATE_PATH, self.dir / "st" / "zaim_bank_sync.json")
        self.assertEqual(m.AUTO_STATE, self.dir / "st" / "zaim_bank_auto.json")
        self.assertEqual(m.CFG_PATH, self.dir / "c.yaml")
        self.assertEqual(m.PRIVATE_CFG_PATH, self.dir / "p.json")
        self.assertEqual(m.PLAYWRIGHT_LOCK, self.dir / "logs" / "zaim_playwright.lock")

    def test_tilde_is_expanded(self) -> None:
        m = self.mod(JARVIS_ZAIM_STATE_DIR="~/zaim_state_test")
        self.assertEqual(m.STATE_DIR, Path.home() / "zaim_state_test")

    def test_source_has_no_home_absolute_path_or_account_names(self) -> None:
        src = (SCRIPTS / "jarvis_zaim_bank_sync_manual.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("DEFAULT_NAMES = [", src)


class DefaultNamesTest(Base):
    def test_env_wins_and_splits_on_bar(self) -> None:
        m = self.mod()
        p = self.dir / "p.json"
        p.write_text(json.dumps({"default_names": ["ファイル側"]}), encoding="utf-8")
        got = m.default_names({m.DEFAULT_NAMES_ENV: " 架空A | 架空 B(x) ||"}, p)
        self.assertEqual(got, ["架空A", "架空 B(x)"])

    def test_private_file_used_when_env_empty(self) -> None:
        m = self.mod()
        p = self.dir / "p.json"
        p.write_text(
            json.dumps({"online_match": {}, "default_names": ["架空A", " ", "架空B"]}),
            encoding="utf-8",
        )
        self.assertEqual(m.default_names({}, p), ["架空A", "架空B"])

    def test_missing_or_broken_file_gives_empty(self) -> None:
        m = self.mod()
        self.assertEqual(m.default_names({}, self.dir / "none.json"), [])
        bad = self.dir / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(m.default_names({}, bad), [])
        self.assertIn("読めない", err.getvalue())

    def test_module_level_path_is_used(self) -> None:
        p = self.dir / "p.json"
        p.write_text(json.dumps({"default_names": ["架空C"]}), encoding="utf-8")
        m = self.mod(JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG=str(p))
        self.assertEqual(m.default_names({}), ["架空C"])

    def test_example_file_has_key(self) -> None:
        ex = REPO / ".jarvis_state" / "zaim_bank_sync_watch.private.example.json"
        self.assertIsInstance(json.loads(ex.read_text(encoding="utf-8")).get("default_names"), list)


class StaleTest(Base):
    def test_names_from_stale_skips_off_unlinkable_cooldown_and_dupes(self) -> None:
        st = self.dir / "st"
        st.mkdir()
        cfg = self.dir / "c.yaml"
        cfg.write_text(
            "auto_update_cooldown_hours: 20\n"
            "accounts:\n"
            "  - id: a\n    match: '架空A'\n"
            "  - id: b\n    match: '架空B'\n    automation: off\n"
            "  - id: c\n    match: '架空C'\n    unlinkable: true\n"
            "  - id: d\n    match: '架空D'\n",
            encoding="utf-8",
        )
        (st / "zaim_bank_sync.json").write_text(
            json.dumps(
                {
                    "stale": [
                        {"match": "架空A"},
                        {"match": "架空A"},
                        {"match": "架空B"},
                        {"match": "架空C"},
                        {"csv_name": "架空D"},
                        "壊れた行",
                    ]
                }
            ),
            encoding="utf-8",
        )
        recent = (datetime.now(JST) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S%z")
        (st / "zaim_bank_auto.json").write_text(
            json.dumps({"attempts": {"架空D": {"at": recent}}}), encoding="utf-8"
        )
        m = self.mod(JARVIS_ZAIM_STATE_DIR=str(st), JARVIS_ZAIM_BANK_SYNC_CFG=str(cfg))
        self.assertEqual(m.names_from_stale(), ["架空A"])
        self.assertEqual(
            m.names_from_stale(respect_automation=False), ["架空A", "架空B", "架空C", "架空D"]
        )

    def test_in_cooldown(self) -> None:
        m = self.mod()
        old = (datetime.now(JST) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%S%z")
        new = (datetime.now(JST) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S%z")
        auto = {"attempts": {"x": {"at": old}, "y": {"at": new}, "z": {"at": "bad"}}}
        self.assertFalse(m.in_cooldown(auto, "x", 20))
        self.assertTrue(m.in_cooldown(auto, "y", 20))
        self.assertFalse(m.in_cooldown(auto, "z", 20))
        self.assertFalse(m.in_cooldown(auto, "none", 20))

    def test_load_cfg_missing_is_empty(self) -> None:
        m = self.mod(JARVIS_ZAIM_BANK_SYNC_CFG=str(self.dir / "none.yaml"))
        self.assertEqual(m.load_cfg(), {})


class OpenSessionTest(Base):
    """ログイン画面なら 1 回だけ入り直す。403・画像認証は繰り返さない。"""

    def setup_session(self, login_pages: list[bool], error: Exception | None = None):
        m = self.mod()
        browser, ctx = mock.Mock(), mock.Mock()
        ctx.new_page.return_value = mock.Mock(url="https://zaim.net/online_accounts")
        m.zaim.open_browser_context = mock.Mock(return_value=(browser, ctx, None))
        m.zaim.ensure_logged_in = mock.Mock(side_effect=error)
        m.zaim.is_login_page = mock.Mock(side_effect=login_pages)
        for name in ("DEFAULT_LOGIN_EMAIL", "DEFAULT_LOGIN_PASSWORD", "DEFAULT_GOOGLE_EMAIL"):
            setattr(m.zaim, name, "dummy")
        err = io.StringIO()
        with mock.patch.object(m, "open_online"), redirect_stderr(err):
            session = m.open_session(mock.Mock(), headless=True)
        return m, session, browser, err.getvalue()

    def test_alive_session_does_not_log_in(self) -> None:
        m, session, _, _ = self.setup_session([False])
        self.assertIsNotNone(session)
        m.zaim.ensure_logged_in.assert_not_called()

    def test_expired_session_logs_in_once(self) -> None:
        m, session, _, _ = self.setup_session([True, False])
        self.assertIsNotNone(session)
        m.zaim.ensure_logged_in.assert_called_once()

    def test_still_login_page_gives_up(self) -> None:
        m, session, browser, err = self.setup_session([True, True])
        self.assertIsNone(session)
        m.zaim.ensure_logged_in.assert_called_once()
        browser.close.assert_called_once()
        self.assertIn("再ログインできませんでした", err)

    def test_blocked_is_not_retried(self) -> None:
        for reason, label in (("http_403", "403"), ("captcha", "画像認証")):
            exc = RuntimeError("secret-url")
            exc.reason = reason
            m, session, _, err = self.setup_session([True], exc)
            self.assertIsNone(session)
            m.zaim.ensure_logged_in.assert_called_once()
            self.assertIn(label, err)
            self.assertNotIn("secret-url", err)


class LockTest(Base):
    def test_lock_acquire_busy_release(self) -> None:
        m = self.mod(JARVIS_ZAIM_LOG_DIR=str(self.dir / "logs"))
        self.assertTrue(m.acquire_playwright_lock())
        self.assertTrue((m.PLAYWRIGHT_LOCK / "owner.txt").is_file())
        self.assertFalse(m.acquire_playwright_lock(wait_sec=0))
        m.release_playwright_lock()
        self.assertFalse(m.PLAYWRIGHT_LOCK.exists())


class MainArgsTest(Base):
    def run_main(self, m, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = m.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_no_names_configured_stops_before_browser(self) -> None:
        m = self.mod(JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG=str(self.dir / "none.json"))
        with mock.patch.object(m, "gate_names") as gate:
            code, out, err = self.run_main(m, [])
        self.assertEqual(code, 1)
        self.assertIn("--names", err)
        gate.assert_not_called()

    def test_default_names_reach_gate(self) -> None:
        self.storage.write_text("{}", encoding="utf-8")
        m = self.mod(JARVIS_ZAIM_BANK_SYNC_CFG=str(self.dir / "none.yaml"))
        skipped = [{"name": "架空A", "ok": True}, {"name": "架空B", "ok": True}]
        # 既定の口座は実行時の環境変数から読む
        os.environ["JARVIS_ZAIM_BANK_SYNC_DEFAULT_NAMES"] = "架空A|架空B"
        with mock.patch.object(m, "gate_names", return_value=([], skipped)) as gate, mock.patch.object(
            m.audit, "new_run_id", return_value="run-test"
        ), mock.patch.object(m.login_otp, "launched_by_launchd", return_value=False):
            code, out, _ = self.run_main(m, [])
        self.assertEqual(code, 0)
        self.assertEqual(gate.call_args.args[0], ["架空A", "架空B"])
        self.assertFalse(gate.call_args.kwargs["try_otp"])
        self.assertFalse(gate.call_args.kwargs["enforce_ledger"])
        self.assertEqual(json.loads(out), skipped)

    def test_names_arg_wins_over_default(self) -> None:
        self.storage.write_text("{}", encoding="utf-8")
        m = self.mod()
        os.environ["JARVIS_ZAIM_BANK_SYNC_DEFAULT_NAMES"] = "架空A"
        with mock.patch.object(m, "gate_names", return_value=([], [])) as gate, mock.patch.object(
            m.audit, "new_run_id", return_value="run-test"
        ), mock.patch.object(m.login_otp, "launched_by_launchd", return_value=False):
            self.run_main(m, ["--names", "架空Z", "--try-otp"])
        self.assertEqual(gate.call_args.args[0], ["架空Z"])
        self.assertTrue(gate.call_args.kwargs["try_otp"])

    def test_missing_session_stops(self) -> None:
        m = self.mod()
        code, _, err = self.run_main(m, ["--names", "架空A"])
        self.assertEqual(code, 1)
        self.assertIn("login", err)

    def test_from_stale_empty_is_ok(self) -> None:
        st = self.dir / "st"
        st.mkdir()
        m = self.mod(
            JARVIS_ZAIM_STATE_DIR=str(st), JARVIS_ZAIM_BANK_SYNC_CFG=str(self.dir / "none.yaml")
        )
        code, out, _ = self.run_main(m, ["--from-stale"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["results"], [])

    def test_manual_only_passes_flags(self) -> None:
        m = self.mod()
        with mock.patch.object(m, "run_manual_only", return_value=0) as run:
            self.run_main(m, ["--manual-only", "--list", "--headless", "--lock-wait", "7", "--wait-sec", "9"])
        run.assert_called_once_with(
            headless=True, lock_wait=7, wait_sec=9, list_only=True, question_only=False, ignore_recent=False,
            keepalive=False, keepalive_only=False,
        )

    def test_headless_from_env(self) -> None:
        m = self.mod()
        with mock.patch.dict(os.environ, {"JARVIS_ZAIM_HEADLESS": "1"}), mock.patch.object(
            m, "run_manual_only", return_value=0
        ) as run:
            self.run_main(m, ["--manual-only"])
        self.assertTrue(run.call_args.kwargs["headless"])
        with mock.patch.object(m, "run_manual_only", return_value=0) as run:
            self.run_main(m, ["--manual-only"])
        self.assertFalse(run.call_args.kwargs["headless"])


class ActionLogTest(Base):
    """アイテム825: 押した結果が、値なしの行動の記録（zaim_link_actions.jsonl）に残る。"""

    CFG = {"accounts": [{"id": "bank_a", "label": "架空銀行A", "match": "架空銀行A"}]}

    def log_lines(self, path: Path) -> list[dict]:
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]

    def test_log_pressed_question_and_manual_rows(self) -> None:
        m = self.mod()
        log = self.dir / "actions.jsonl"
        os.environ["JARVIS_ZAIM_LINK_LOG"] = str(log)
        row = {"website": "架空銀行A", "account": "架空銀行A 本店"}
        m._log_pressed(row, False, "updated", None, self.CFG, "run1")
        m._log_pressed({"website": "架空カード", "account": ""}, True, "needs_human", ("no_code", 1.0), self.CFG, "run1")
        got = self.log_lines(log)
        self.assertEqual([(e["action"], e["trigger"], e["result"]) for e in got], [
            ("update_press", "manual_only", "updated"),
            ("update_press", "question", "needs_human"),
            ("question_code", "question", "no_code"),
        ])
        self.assertEqual(got[0]["key"], "bank_a")
        self.assertTrue(got[1]["key"].startswith("x_"))
        self.assertNotIn("架空", log.read_text(encoding="utf-8"))

    def test_log_failure_does_not_stop_main_line(self) -> None:
        m = self.mod()
        os.environ["JARVIS_ZAIM_LINK_LOG"] = str(self.dir)  # ディレクトリ＝書けない
        m._log_pressed({"website": "架空銀行A", "account": ""}, False, "updated", None, self.CFG, "run1")  # 例外を出さない

    def test_stale_path_records_each_result(self) -> None:
        self.storage.write_text("{}", encoding="utf-8")
        st = self.dir / "st"
        st.mkdir()
        cfgp = self.dir / "cfg.yaml"
        cfgp.write_text("accounts:\n  - id: bank_a\n    label: 架空銀行A\n    match: 架空銀行A\n", encoding="utf-8")
        log = self.dir / "actions.jsonl"
        os.environ["JARVIS_ZAIM_LINK_LOG"] = str(log)
        m = self.mod(JARVIS_ZAIM_STATE_DIR=str(st), JARVIS_ZAIM_BANK_SYNC_CFG=str(cfgp))
        results = [{"name": "架空銀行A", "ok": True, "clicked": "連携データを更新"},
                   {"name": "架空別口座", "ok": False, "reason": "otp_required"}]
        pw = mock.MagicMock()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(m, "gate_names", return_value=(["架空銀行A", "架空別口座"], [])), \
            mock.patch.object(m.audit, "new_run_id", return_value="run-test"), \
            mock.patch.object(m.login_otp, "launched_by_launchd", return_value=False), \
            mock.patch.object(m, "build_human", return_value=None), \
            mock.patch.object(m, "acquire_playwright_lock", return_value=True), \
            mock.patch.object(m, "release_playwright_lock"), \
            mock.patch.object(m, "sync_playwright", return_value=pw), \
            mock.patch.object(m, "open_session", return_value=(mock.Mock(), mock.Mock(), mock.Mock(url="https://zaim.net/online_accounts"))), \
            mock.patch.object(m, "update_one", side_effect=results), \
            mock.patch.object(m, "log_attempt"), \
            mock.patch.object(m, "open_help_requests"), \
            redirect_stdout(out), redirect_stderr(err):
            code = m.main(["--names", "架空銀行A", "架空別口座", "--try-otp"])
        self.assertEqual(code, 3)
        got = self.log_lines(log)
        self.assertEqual([(e["key"].startswith("x_") or e["key"], e["action"], e["trigger"], e["result"]) for e in got], [
            ("bank_a", "update_press", "request", "pressed"),
            (True, "update_press", "request", "otp_required"),
        ])
        self.assertNotIn("架空", log.read_text(encoding="utf-8"))


class OtpNotLoggedTest(Base):
    def test_try_fill_otp_never_prints_code(self) -> None:
        m = self.mod()
        code = "918273"
        cfg = {"accounts": [{"id": "x", "match": "架空A", "otp_channel": "sms_messages", "otp_sender_hint": "架空"}]}
        page = mock.Mock()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(m, "resolve_otp_form", return_value=(mock.Mock(), mock.Mock(), "ok")), \
            mock.patch.object(m.login_otp, "fetch_login_otp", return_value=code), \
            mock.patch.object(m, "fill_form", return_value=True), \
            mock.patch.object(m, "detect_auth_blocker", return_value=None), \
            mock.patch.object(m.audit, "register_secret") as reg, \
            mock.patch.object(m.audit, "record") as rec, \
            redirect_stdout(out), redirect_stderr(err):
            res = m.try_fill_otp(page, "架空A", cfg, since_epoch=1.0, run_id="r")
        self.assertEqual(res["otp"], "submitted")
        reg.assert_called_once_with(code)
        self.assertNotIn(code, json.dumps(res, ensure_ascii=False))
        self.assertNotIn(code, out.getvalue() + err.getvalue())
        self.assertNotIn(code, repr(rec.call_args_list))

    def test_form_not_found_does_not_fetch(self) -> None:
        m = self.mod()
        cfg = {"accounts": [{"id": "x", "match": "架空A", "otp_channel": "sms_messages"}]}
        with mock.patch.object(m, "resolve_otp_form", return_value=(None, None, "missing")), \
            mock.patch.object(m.login_otp, "fetch_login_otp") as fetch, \
            mock.patch.object(m.audit, "record"):
            res = m.try_fill_otp(mock.Mock(), "架空A", cfg, since_epoch=1.0)
        fetch.assert_not_called()
        self.assertEqual(res["otp"], "needs_user")


if __name__ == "__main__":
    unittest.main()
