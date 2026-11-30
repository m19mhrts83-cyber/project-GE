#!/usr/bin/env python3
"""保存直後の画面再読み込みと確認の開き直しが重なったときの扱い。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import argparse
import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"))

# CI に Playwright は無いので、型の import だけ差し替えて読み込む（patch.dict で他のテストには残さない）
_api = types.ModuleType("playwright.sync_api")
for _name in ("Browser", "BrowserContext", "Page", "sync_playwright", "TimeoutError"):
    setattr(_api, _name, object)
with mock.patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"), "playwright.sync_api": _api}):
    import zaim_money_edit as zedit  # noqa: E402

INTERRUPTED = 'Page.goto: Navigation to "X" is interrupted by another navigation to "X"\nCall log:\n  - x'


class FakePage:
    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        self.goto_n = 0
        self.url = "https://zaim.net/money"

    def goto(self, url, **_kw):
        self.goto_n += 1
        if self.errors:
            raise RuntimeError(self.errors.pop(0))

    def wait_for_load_state(self, *_a, **_kw):
        pass

    def wait_for_timeout(self, _ms):
        pass

    def wait_for_function(self, *_a, **_kw):
        pass


class GotoRetryTests(unittest.TestCase):
    def test_interrupted_navigation_is_retried(self):
        page = FakePage([INTERRUPTED])
        zedit._goto_day(page, "2000-01-02")
        self.assertEqual(page.goto_n, 2)

    def test_gives_up_as_edit_error(self):
        page = FakePage([INTERRUPTED] * zedit.GOTO_ATTEMPTS)
        with self.assertRaises(zedit.EditError):
            zedit._goto_day(page, "2000-01-02")
        self.assertEqual(page.goto_n, zedit.GOTO_ATTEMPTS)

    def test_other_errors_are_not_retried(self):
        page = FakePage(["net::ERR_FAILED"])
        with self.assertRaises(zedit.EditError):
            zedit._goto_day(page, "2000-01-02")
        self.assertEqual(page.goto_n, 1)


class RunApplyTests(unittest.TestCase):
    def test_one_unexpected_failure_keeps_the_rest_and_records_results(self):
        @contextlib.contextmanager
        def session(**_kw):
            yield FakePage([])

        actions = [{"action": "set_aggregate", "date": "2000-01-02", "amount": n, "value": "include"} for n in (1, 2)]
        args = argparse.Namespace(
            dry_run=False, apply=True, yes=True, connect_cdp="x", headless=True, limit=5,
            login_method="email", login_email="", login_password="", google_email="",
        )
        results = [RuntimeError("boom"), {"ok": True, "message": "ok", "verified": True}]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(zedit, "REPO", Path(tmp)), \
                mock.patch.object(zedit, "web_session", session), \
                mock.patch.object(zedit, "apply_one_ex", side_effect=results), \
                mock.patch.object(zedit.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = zedit.run_apply(actions, args)
            saved = (Path(tmp) / ".jarvis_state" / "zaim_money_apply_last.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 2)
        self.assertIn('"ok_n": 1', saved)
        self.assertIn('"fail_n": 1', saved)


if __name__ == "__main__":
    unittest.main()
