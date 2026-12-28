#!/usr/bin/env python3
"""Zaim 重複外しの設定・記録・CLI。架空の値だけ。ネットワーク・ブラウザ・Slack に出ない（判定は test_zaim_dup_exclude.py）。"""
from __future__ import annotations

import contextlib
import csv
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import jarvis_zaim_dup_exclude as dup  # noqa: E402

ENV_KEYS = ("JARVIS_ZAIM_STATE_DIR", "JARVIS_ZAIM_LOG_DIR", "JARVIS_PYTHON_MAC")
INC = "常に集計に含める"
COLS = ["日付", "方法", "カテゴリ", "支払元", "品目", "メモ", "お店", "支出", "集計の設定"]


def row(day, amount, *, card="テストカードX", item="", cat="食費", shop="テスト商店"):
    return dict(zip(COLS, [day, "payment", cat, card, item, "", shop, str(amount), INC]))


def cfg(**extra):
    return {"card_pay_keywords": ["テストカード"], "daily_shop_keywords": ["テスト商店"], **extra}


def fresh_module(**env):
    """環境変数を変えて読み直した別のモジュール（ほかのテストが使う物は入れ替えない）。"""
    base = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    with mock.patch.dict(os.environ, {**base, **env}, clear=True), mock.patch.dict(sys.modules):
        sys.modules.pop("jarvis_zaim_dup_exclude")
        return importlib.import_module("jarvis_zaim_dup_exclude")


class PathTests(unittest.TestCase):
    def test_defaults_are_unchanged(self):
        m = fresh_module()
        self.assertEqual(m.RECORD_PATH, REPO / ".jarvis_state" / "zaim_dup_exclusions.json")
        self.assertEqual(m.PLAYWRIGHT_LOCK, Path.home() / "Library/Logs/jarvis_zaim/zaim_playwright.lock")

    def test_env_overrides_and_tilde(self):
        m = fresh_module(JARVIS_ZAIM_STATE_DIR="~/st_test", JARVIS_ZAIM_LOG_DIR="/tmp/lg_test")
        self.assertEqual(m.RECORD_PATH, Path.home() / "st_test" / "zaim_dup_exclusions.json")
        self.assertEqual(m.PLAYWRIGHT_LOCK, Path("/tmp/lg_test/zaim_playwright.lock"))

    def test_child_python_uses_setting_and_falls_back(self):
        with tempfile.NamedTemporaryFile() as f, mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": f.name}):
            self.assertEqual(dup._child_python(), f.name)
        with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": "/no/such/python"}):
            self.assertEqual(dup._child_python(), sys.executable)

    def test_source_has_no_user_home_path(self):
        self.assertNotIn("/Users/", Path(dup.__file__).read_text(encoding="utf-8"))


class SettingsTests(unittest.TestCase):
    def test_missing_section_and_repo_config_both_give_defaults(self):
        self.assertEqual(dup.dup_settings({}), dup.DEFAULT_SETTINGS)
        self.assertEqual(dup.dup_settings(dup.qc.load_cfg()), dup.DEFAULT_SETTINGS)

    def test_partial_override(self):
        got = dup.dup_settings({"dup_exclude": {"max_per_run": 2}})
        self.assertEqual((got["max_per_run"], got["scan"]), (2, dup.DEFAULT_SETTINGS["scan"]))

    def test_bad_values_stop(self):
        for bad in ({"max_per_run": 6}, {"max_per_run": 0}, {"max_per_run": "3"}, {"max_per_run": True},
                    {"scan": 0}, {"lock_wait_sec": -1}, {"extra_exclude_words": "交通"},
                    {"extra_exclude_words": [""]}, {"max_per_rum": 1}, ["x"], []):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                dup.dup_settings({"dup_exclude": bad})

    def test_extra_exclude_words_change_type_b(self):
        rows = [row("2026-02-01", 400, item="品", cat="書籍"), row("2026-02-01", 400, cat="書籍")]
        self.assertEqual(len(dup.type_b_candidates(rows, cfg(), set())[0]), 1)
        got, skips = dup.type_b_candidates(rows, cfg(dup_exclude={"extra_exclude_words": ["書籍"]}), set())
        self.assertEqual(got, [])
        self.assertEqual(skips["B: 交通・高速"], 1)


class RecordTests(unittest.TestCase):
    def test_missing_is_empty_but_broken_stops_and_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            self.assertEqual(dup.load_record(p)["entries"], [])
            for broken in ('{"entries": [', "[]", '{"entries": {}}'):
                p.write_text(broken, encoding="utf-8")
                with self.subTest(broken=broken), self.assertRaises(SystemExit):
                    dup.load_record(p)
                self.assertEqual(p.read_text(encoding="utf-8"), broken)


class LockTests(unittest.TestCase):
    def test_second_acquire_fails_until_released(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "zaim_playwright.lock"
            with mock.patch.object(dup, "LOG_DIR", Path(d)), mock.patch.object(dup, "PLAYWRIGHT_LOCK", lock):
                self.assertTrue(dup.acquire_lock(wait_sec=0))
                self.assertFalse(dup.acquire_lock(wait_sec=0))
                dup.release_lock()
                self.assertFalse(lock.exists())


class FakeEdit:
    """Zaim の画面の代役。開き方（画面なしか）と変更の回数を覚える。"""

    def __init__(self, *, login_ok=True):
        self.login_ok, self.sessions, self.changes = login_ok, [], []

    @contextlib.contextmanager
    def web_session(self, **kw):
        self.sessions.append(kw)
        if not self.login_ok:
            raise RuntimeError("login")
        yield object()

    def locate_target(self, page, action):
        return {"edit_url": "/money/4242/edit", "calc_title": "常に含める（標準）"}, "ok"

    def change_aggregate_by_id(self, page, **kw):
        self.changes.append(kw)
        return {"ok": True, "message": "ok", "prev_agg": "10", "verified": True}


class CliTests(unittest.TestCase):
    """CSV を読む所から終了コードまで。型Bの候補が3日分ある CSV を使う。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.record = self.dir / "st" / "rec.json"
        folder = self.dir / "2026年度"
        folder.mkdir()
        with (folder / "Zaim.2026年度.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, COLS)
            w.writeheader()
            for d in ("2026-02-01", "2026-02-02", "2026-02-03"):
                w.writerows([row(d, 400, item="品"), row(d, 400)])
        self.cfg = cfg()
        self.zedit = FakeEdit()
        self.slack = mock.Mock(return_value=0)
        self.quiet = mock.Mock(return_value=True)
        for p in (
            mock.patch.dict(os.environ, {"ZAIM_CSV_BASE_DIR": str(self.dir)}),
            mock.patch.object(dup.qc, "load_cfg", lambda: self.cfg),
            mock.patch.object(dup, "LOG_DIR", self.dir),
            mock.patch.object(dup, "PLAYWRIGHT_LOCK", self.dir / "pw.lock"),
            mock.patch.object(dup, "load_record", lambda: self.load()),
            mock.patch.object(dup, "save_record", self.save),
            mock.patch.object(dup, "_import_edit", lambda: self.zedit),
            mock.patch.object(dup, "post_slack", self.slack),
            mock.patch.object(dup.quiet_report, "record", self.quiet),
        ):
            p.start()
            self.addCleanup(p.stop)

    def load(self):
        return json.loads(self.record.read_text(encoding="utf-8")) if self.record.is_file() else {"entries": []}

    def save(self, data):
        self.record.parent.mkdir(exist_ok=True)
        self.record.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = dup.main(["--year", "2026", *argv])
        return rc, out.getvalue()

    def assert_no_side_effects(self):
        self.assertEqual(self.zedit.changes, [])
        self.assertFalse(self.record.exists())
        self.slack.assert_not_called()
        self.quiet.assert_not_called()

    def test_no_web_never_opens_browser(self):
        rc, out = self.run_main("--no-web")
        self.assertEqual(rc, 0)
        self.assertIn("候補 3件（型A 0・型B 3）", out)
        self.assertEqual(self.zedit.sessions, [])
        self.assert_no_side_effects()

    def test_default_is_headless_dry_run_without_side_effects(self):
        rc, out = self.run_main()
        self.assertEqual(rc, 0)
        self.assertIn("特定できた=3", out)
        self.assertTrue(self.zedit.sessions[0]["headless"])
        self.assert_no_side_effects()
        self.assertFalse((self.dir / "pw.lock").exists())

    def test_headed_is_opt_in(self):
        self.run_main("--headed")
        self.assertFalse(self.zedit.sessions[0]["headless"])

    def test_apply_needs_yes_and_rejects_dry_run(self):
        self.assertEqual(self.run_main("--apply")[0], 1)
        self.assertEqual(self.run_main("--apply", "--yes", "--dry-run")[0], 1)
        self.assertEqual(self.zedit.sessions, [])

    def test_argument_cannot_exceed_configured_max(self):
        self.cfg = cfg(dup_exclude={"max_per_run": 2})
        rc, out = self.run_main("--apply", "--yes", "--max", "5")
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.zedit.changes), 2)
        self.assertIn("left_over=1", out)
        self.assertEqual(len(self.load()["entries"]), 2)
        self.quiet.assert_called_once()
        self.slack.assert_not_called()

    def test_configured_scan_limits_lookups(self):
        self.cfg = cfg(dup_exclude={"scan": 1})
        self.assertIn("特定できた=1", self.run_main()[1])

    def test_type_a_only_leaves_type_b_untouched(self):
        rc, out = self.run_main("--apply", "--yes", "--types", "A")
        self.assertEqual(rc, 0)
        self.assertIn("typeB_candidates=3", out)
        self.assert_no_side_effects()

    def test_lock_busy_returns_3(self):
        (self.dir / "pw.lock").mkdir()
        self.assertEqual(self.run_main("--lock-wait", "0")[0], 3)
        self.assertEqual(self.zedit.sessions, [])

    def test_login_failure_returns_4_and_releases_lock(self):
        self.zedit = FakeEdit(login_ok=False)
        self.assertEqual(self.run_main()[0], 4)
        self.slack.assert_not_called()
        self.assertEqual(self.run_main("--apply", "--yes")[0], 4)
        self.assertEqual(self.slack.call_args[0][0], "ops")
        self.assertFalse((self.dir / "pw.lock").exists())

    def test_revert_default_is_dry_run(self):
        self.save({"entries": [{"zaim_id": "4242", "run_id": "r1", "status": dup.ST_EXCLUDED,
                                "date": "2026-02-01", "amount": 400, "type": "B"}]})
        rc, out = self.run_main("--revert", "4242")
        self.assertEqual(rc, 0)
        self.assertIn("戻す対象 1件", out)
        self.assertEqual(self.zedit.sessions, [])


if __name__ == "__main__":
    unittest.main()
