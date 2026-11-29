# -*- coding: utf-8 -*-
"""WeStudy の Drive アーカイブと HTML バックアップ: オンライン専用ファイル・やり直し・取れていないのに成功にしない。"""
from __future__ import annotations

import errno
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests  # noqa: F401  先に読み込む（下の sys.modules の差し替えで巻き戻さないため）

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import macos_materialize_dataless as materialize  # noqa: E402
import westudy_html_backup as backup  # noqa: E402

ZSH = shutil.which("zsh")


def _load_forum_scraper():
    """selenium なしで読み込む（差し替えは読み込みの間だけ。他のテストに残さない）。"""
    names = (
        "selenium", "selenium.webdriver", "selenium.webdriver.chrome", "selenium.webdriver.chrome.options",
        "selenium.webdriver.chrome.service", "selenium.webdriver.common", "selenium.webdriver.common.by",
        "selenium.webdriver.common.keys", "selenium.common", "selenium.common.exceptions",
        "selenium.webdriver.support", "selenium.webdriver.support.ui",
        "selenium.webdriver.support.expected_conditions",
    )

    class _SeleniumError(Exception):
        pass

    fakes = {n: mock.MagicMock() for n in names}
    for n in ("TimeoutException", "InvalidSessionIdException", "WebDriverException", "JavascriptException",
              "NoSuchElementException", "StaleElementReferenceException"):
        setattr(fakes["selenium.common.exceptions"], n, type(n, (_SeleniumError,), {}))
    sys.path.insert(0, str(REPO / "ProgramCode" / "alfred_python"))
    try:
        with mock.patch.dict(sys.modules, fakes):
            sys.modules.pop("westudy_forum_all", None)
            return importlib.import_module("westudy_forum_all")
    finally:
        sys.path.pop(0)


w = _load_forum_scraper()


def _deadlock() -> OSError:
    return OSError(errno.EDEADLK, "Resource deadlock avoided")


class RetryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sleeps: list[float] = []
        p = mock.patch.object(w.time, "sleep", self.sleeps.append)
        p.start()
        self.addCleanup(p.stop)

    def test_transient_error_is_retried(self) -> None:
        fn = mock.Mock(side_effect=[_deadlock(), _deadlock(), "ok"])
        self.assertEqual(w.retry_io(fn, "x"), "ok")
        self.assertEqual(self.sleeps, list(w.IO_RETRY_WAITS_SEC[:2]))

    def test_gives_up_after_last_wait(self) -> None:
        fn = mock.Mock(side_effect=_deadlock())
        with self.assertRaises(OSError):
            w.retry_io(fn, "x")
        self.assertEqual(fn.call_count, len(w.IO_RETRY_WAITS_SEC) + 1)

    def test_permanent_error_is_not_retried(self) -> None:
        fn = mock.Mock(side_effect=OSError(errno.ENOENT, "no"))
        with self.assertRaises(OSError):
            w.retry_io(fn, "x")
        self.assertEqual(fn.call_count, 1)


class _TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.td, True)


class ForumStrictTest(_TmpCase):
    """--strict: 取れていない・保存できていないトピックがある回は、終了コード 2。"""

    def setUp(self) -> None:
        super().setUp()
        for target, value in (
            ("OUTPUT_ROOT", self.td / "out"), ("STATE_DIR", self.td / "state"), ("LOG_PATH", None),
            ("HEARTBEAT_PATH", None), ("DONE_TOPICS_PATH", self.td / "state" / "done_topics.json"),
            ("create_driver", mock.Mock()), ("login_wordpress", mock.Mock()), ("start_watchdog", mock.Mock()),
            ("cleanup", mock.Mock()), ("WebDriverWait", mock.Mock()),
        ):
            p = mock.patch.object(w, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(w.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        (self.td / "out").mkdir()
        (self.td / "state").mkdir()
        self.topics = [("板A", "https://westudy.co.jp/forum/a"), ("板B", "https://westudy.co.jp/forum/b")]

    def _args(self, strict: bool):
        return SimpleNamespace(strict=strict, force=True, url_contains=[], url_exclude=[], save_attachments=False)

    def _main(self, harvest, strict: bool = True, topics=None) -> int:
        with mock.patch.object(w, "_CLI_ARGS", self._args(strict)), \
             mock.patch.object(w, "get_topics", lambda: self.topics if topics is None else topics), \
             mock.patch.object(w, "harvest_topic", harvest):
            return w.main()

    @staticmethod
    def _rows(n: int) -> list[dict]:
        return [{"comment_id": str(i), "body": "x"} for i in range(n)]

    def _flag(self, url: str) -> Path:
        return w.topic_output_paths("板A" if url.endswith("a") else "板B", url)[2]

    def test_all_ok(self) -> None:
        self.assertEqual(self._main(lambda *a, **k: self._rows(3)), 0)
        done = json.loads(w.DONE_TOPICS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(done["urls"]), 2)

    def test_skipped_topic_fails_run_but_others_are_saved(self) -> None:
        def harvest(title, url, expected_count=None):
            if title == "板A":
                raise RuntimeError("boom")
            return self._rows(3)

        self.assertEqual(self._main(harvest), 2)
        self.assertFalse(self._flag(self.topics[0][1]).exists())
        self.assertTrue(self._flag(self.topics[1][1]).exists())

    def test_non_strict_keeps_previous_behaviour(self) -> None:
        harvest = mock.Mock(side_effect=RuntimeError("boom"))
        self.assertEqual(self._main(harvest, strict=False), 0)

    def test_no_topics_fails(self) -> None:
        self.assertEqual(self._main(mock.Mock(), topics=[]), 2)

    def test_csv_write_failure_is_not_done(self) -> None:
        with mock.patch.object(w, "write_topic_csv", side_effect=_deadlock()):
            self.assertEqual(self._main(lambda *a, **k: self._rows(3)), 2)
        self.assertFalse(self._flag(self.topics[0][1]).exists())

    def test_empty_result_keeps_previous_csv(self) -> None:
        self.assertEqual(self._main(lambda *a, **k: self._rows(30)), 0)
        csv_path = w.topic_output_paths(*self.topics[0])[1]
        before = csv_path.read_bytes()
        self.assertEqual(self._main(lambda *a, **k: []), 2)
        self.assertEqual(csv_path.read_bytes(), before)
        self.assertEqual(json.loads(self._flag(self.topics[0][1]).read_text(encoding="utf-8"))["rows"], 30)
        self.assertEqual(self._main(lambda *a, **k: self._rows(10)), 2)
        self.assertEqual(self._main(lambda *a, **k: self._rows(29)), 0)

    def test_board_that_was_always_empty_is_ok(self) -> None:
        self.assertEqual(self._main(lambda *a, **k: []), 0)
        self.assertEqual(self._main(lambda *a, **k: []), 0)

    def test_unreadable_done_list_is_not_overwritten(self) -> None:
        w.DONE_TOPICS_PATH.write_text("{broken", encoding="utf-8")
        self.assertEqual(self._main(lambda *a, **k: self._rows(3)), 2)
        self.assertEqual(w.DONE_TOPICS_PATH.read_text(encoding="utf-8"), "{broken")

    def test_attachment_storage_error_is_reported_but_dead_link_is_not(self) -> None:
        rows = [{"comment_id": "1", "attachments": [
            {"url": "https://example.invalid/a.pdf", "name": "a.pdf"},
            {"url": "https://example.invalid/b.pdf", "name": "b.pdf"},
        ]}]
        session = mock.Mock()
        session.get.side_effect = [
            w.requests.ConnectionError("dead link"),
            SimpleNamespace(status_code=200, content=b"x"),
        ]
        errors: list[str] = []
        topic_dir = self.td / "out" / "t"
        with mock.patch.object(w, "selenium_cookie_session", lambda: session), \
             mock.patch.object(Path, "write_bytes", side_effect=_deadlock()):
            self.assertEqual(w.save_comment_attachments(rows, topic_dir, "u", errors), 0)
        self.assertEqual(len(errors), 1)
        self.assertIn("b.pdf", errors[0])

    def test_ajax_failure_is_an_error_only_when_strict(self) -> None:
        driver = mock.Mock()
        driver.execute_script.side_effect = [{"endpoint": "e", "post_id": 1, "comment_num": 100}, "", ""] * 2
        driver.page_source = ""
        session = mock.Mock()
        session.post.side_effect = w.requests.ConnectionError("down")
        with mock.patch.object(w, "driver", driver), \
             mock.patch.object(w, "_selenium_cookie_session", lambda: session), \
             mock.patch.object(w, "_count_top_level_comments", lambda: 50):
            with mock.patch.object(w, "_CLI_ARGS", self._args(True)), self.assertRaises(RuntimeError):
                w.harvest_via_more_comments_ajax("u")
            self.assertEqual(session.post.call_count, len(w.AJAX_RETRY_WAITS_SEC) + 1)
            with mock.patch.object(w, "_CLI_ARGS", self._args(False)):
                self.assertEqual(w.harvest_via_more_comments_ajax("u"), [])


class CompletenessTest(_TmpCase):
    PREV = {"pages_by_status": {"ok": 300}}

    def _problems(self, by_status: dict, previous=None) -> list[str]:
        return backup.completeness_problems(backup.load_config(), {"pages_by_status": by_status}, previous)

    def test_normal_run(self) -> None:
        self.assertEqual(self._problems({"ok": 305, "error": 2}, self.PREV), [])
        self.assertEqual(self._problems({"ok": 10}), [])

    def test_no_pages(self) -> None:
        self.assertTrue(self._problems({"error": 3}))

    def test_many_errors(self) -> None:
        self.assertTrue(self._problems({"ok": 280, "error": 40}, self.PREV))

    def test_far_fewer_than_previous(self) -> None:
        self.assertTrue(self._problems({"ok": 20}, self.PREV))

    def test_main_does_not_replace_previous_backup_with_partial_one(self) -> None:
        dest = self.td / "dest"
        dest.mkdir()
        (dest / "latest.json").write_text(json.dumps(self.PREV), encoding="utf-8")
        old = dest / "westudy_html_backup_20260101-000000.zip"
        old.write_bytes(b"old")
        summary = {"run_id": "R", "pages_by_status": {"ok": 5}, "assets_by_status": {}}

        class FakeBackup:
            CHECKPOINT = backup.SiteBackup.CHECKPOINT

            def __init__(self, cfg, work, headless=True):
                pass

            def run(self, run_id, max_pages, resume=False):
                return summary

        env = {"WESTUDY_BACKUP_DEST_TYPE": "local", "WESTUDY_BACKUP_DEST_PATH": str(dest)}
        argv = ["--work-root", str(self.td / "work")]
        with mock.patch.dict(os.environ, env), mock.patch.object(backup, "SiteBackup", FakeBackup):
            self.assertEqual(backup.main(argv), 1)
            self.assertTrue(old.exists())
            self.assertEqual(json.loads((dest / "latest.json").read_text(encoding="utf-8")), self.PREV)
            # 読めない latest.json は「前回なし」とみなさない
            (dest / "latest.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(backup.main(argv), 1)
            self.assertTrue(old.exists())
            self.assertEqual(backup.main([*argv, "--allow-partial"]), 0)
            self.assertFalse(old.exists())


class MaterializeTest(unittest.TestCase):
    def test_command_runs_through_wrapper(self) -> None:
        r = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "macos_materialize_dataless.py"), "/bin/sh", "-c", "exit 7"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r.returncode, 7, r.stderr)

    @unittest.skipUnless(sys.platform == "darwin", "macOS の I/O 方針")
    def test_policy_is_inherited_by_child(self) -> None:
        probe = "import ctypes; print(ctypes.CDLL(None).getiopolicy_np(3, 0))"
        off = "import ctypes,os,sys; ctypes.CDLL(None).setiopolicy_np(3,0,1); os.execv(sys.executable,[sys.executable,*sys.argv[1:]])"
        r = subprocess.run(
            [sys.executable, "-c", off, str(REPO / "scripts" / "macos_materialize_dataless.py"),
             sys.executable, "-c", probe],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r.stdout.strip(), str(materialize.IOPOL_MATERIALIZE_DATALESS_FILES_ON), r.stderr)


@unittest.skipUnless(ZSH and Path("/usr/bin/caffeinate").exists(), "Mac の zsh と caffeinate が必要")
class HtmlRunnerTest(_TmpCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo, self.home = self.td / "repo", self.td / "home"
        for rel in (
            "launchd/westudy_html_backup_runner.sh", "scripts/westudy_credentials.sh",
            "scripts/macos_materialize_dataless.py", "config/op/westudy.env",
        ):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, self.repo / rel)
        self.env_file = self.td / "westudy.env"
        self.env_file.write_text("WESTUDY_USER=dummy-user\nWESTUDY_PASS=dummy-pass\n", encoding="utf-8")

    def _run(self, *args: str, py_exit: int = 0, env_file: Path | None = None) -> subprocess.CompletedProcess:
        fake_py = self.td / "python"
        # 認証が渡っていなければ 9
        fake_py.write_text(f'#!/bin/sh\n[ "$WESTUDY_USER" = dummy-user ] || exit 9\nexit {py_exit}\n', encoding="utf-8")
        fake_py.chmod(0o755)
        return subprocess.run(
            [ZSH, "-f", str(self.repo / "launchd/westudy_html_backup_runner.sh"), *args],
            capture_output=True, text=True, timeout=60,
            env={
                "HOME": str(self.home), "PATH": "/usr/bin:/bin", "USER": "tester",
                "OP_BIN": str(self.td / "no-op"), "JARVIS_PYTHON": str(fake_py),
                "WESTUDY_ENV_FILE": str(env_file or self.env_file),
            },
        )

    def test_check_auth_uses_env_file_without_printing_values(self) -> None:
        r = self._run("--check-auth")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".env から読んだ", r.stdout)
        self.assertNotIn("dummy-pass", r.stdout + r.stderr)

    def test_missing_credentials_stop_before_python(self) -> None:
        r = self._run(env_file=self.td / "none.env")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertNotIn("done ", r.stdout)

    def test_success_and_failure(self) -> None:
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("done ", r.stdout)
        r = self._run(py_exit=1)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("done ", r.stdout)

    def test_stale_lock_is_removed(self) -> None:
        lock = self.repo / ".jarvis_state/westudy_html_backup/.running"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("999999\n", encoding="utf-8")
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        if "already running" not in r.stdout:  # 本物のバックアップが動いている Mac では外さないのが正しい
            self.assertIn("古いロックを外す", r.stdout)
            self.assertFalse(lock.exists())

    def test_live_lock_is_respected(self) -> None:
        lock = self.repo / ".jarvis_state/westudy_html_backup/.running"
        lock.mkdir(parents=True)
        (lock / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
        r = self._run()
        self.assertIn("already running", r.stdout)
        self.assertNotIn("done ", r.stdout)
        self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main()
