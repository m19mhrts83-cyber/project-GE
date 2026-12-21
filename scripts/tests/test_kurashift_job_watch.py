"""scripts/jarvis_kurashift_job_watch.py のテスト。

本物の Supabase・worker には触れない（supabase は無い扱い、worker は一時フォルダの偽スクリプト）。
ブラウザ・画面・ログイン・launchd も使わない。心拍・ロックは一時フォルダだけ。値はすべて仮のもの。
"""

from __future__ import annotations

import io
import json
import os
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_job_watch as w  # noqa: E402

NO_KEYS = {k: "" for k in w.SUPABASE_KEYS}


class _TmpState(unittest.TestCase):
    """STATE_PATH / LOCK_PATH を一時フォルダへ向け、Supabase の鍵を空にする。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        for name, val in (
            ("STATE_PATH", self.dir / "st" / "watch.json"),
            ("LOCK_PATH", self.dir / "st" / "watch.pid"),
        ):
            p = mock.patch.object(w, name, val)
            p.start()
            self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, NO_KEYS)
        e.start()
        self.addCleanup(e.stop)
        # supabase が入っている環境でも通信しないよう、import を失敗させる
        m = mock.patch.dict(sys.modules, {"supabase": None})
        m.start()
        self.addCleanup(m.stop)


class ResolveWorkerPythonTest(unittest.TestCase):
    def test_env_value_used_when_exists(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            py = Path(d) / "py"
            py.write_text("", encoding="utf-8")
            got = w.resolve_worker_python({w.WORKER_PYTHON_ENV: str(py)}, home=Path(d) / "h")
            self.assertEqual(got, str(py))

    def test_home_default_when_env_missing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            py = home / w.WORKER_PYTHON_REL_DEFAULT
            py.parent.mkdir(parents=True)
            py.write_text("", encoding="utf-8")
            self.assertEqual(w.resolve_worker_python({}, home=home), str(py))

    def test_falls_back_to_current_python(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(w.resolve_worker_python({}, home=Path(d)), sys.executable)
            self.assertEqual(
                w.resolve_worker_python({w.WORKER_PYTHON_ENV: str(Path(d) / "none")}, home=Path(d)),
                sys.executable,
            )

    def test_no_home_absolute_path_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_kurashift_job_watch.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class HeartbeatTest(_TmpState):
    def test_writes_and_merges_without_db(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            w.write_heartbeat(a=1)
            w.write_heartbeat(b=2)
        data = json.loads(w.STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["a"], 1)
        self.assertEqual(data["b"], 2)
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["mode"], "keepalive_poll_plus_realtime")
        self.assertIn("heartbeat db skip", out.getvalue())

    def test_broken_state_file_is_replaced(self) -> None:
        w.STATE_PATH.parent.mkdir(parents=True)
        w.STATE_PATH.write_text("{broken", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            w.write_heartbeat(c=3)
        self.assertEqual(json.loads(w.STATE_PATH.read_text(encoding="utf-8"))["c"], 3)


class LockTest(_TmpState):
    def test_acquire_and_release(self) -> None:
        w.acquire_lock()
        self.assertEqual(w.LOCK_PATH.read_text(encoding="utf-8"), str(os.getpid()))
        w.release_lock()
        self.assertFalse(w.LOCK_PATH.exists())

    def test_stale_lock_is_taken_over(self) -> None:
        w.LOCK_PATH.parent.mkdir(parents=True)
        w.LOCK_PATH.write_text("999999999", encoding="utf-8")
        with mock.patch.object(w.os, "kill", side_effect=OSError):
            w.acquire_lock()
        self.assertEqual(w.LOCK_PATH.read_text(encoding="utf-8"), str(os.getpid()))

    def test_live_other_process_blocks(self) -> None:
        w.LOCK_PATH.parent.mkdir(parents=True)
        w.LOCK_PATH.write_text("12345", encoding="utf-8")
        with mock.patch.object(w.os, "kill", return_value=None):
            with self.assertRaises(SystemExit) as cm:
                w.acquire_lock()
        self.assertIn("another watch running pid=12345", str(cm.exception))

    def test_release_keeps_other_pid_lock(self) -> None:
        w.LOCK_PATH.parent.mkdir(parents=True)
        w.LOCK_PATH.write_text("12345", encoding="utf-8")
        w.release_lock()
        self.assertTrue(w.LOCK_PATH.exists())


class DrainTest(_TmpState):
    def _fake_worker(self, body: str) -> Path:
        p = self.dir / "fake_worker.py"
        p.write_text(body, encoding="utf-8")
        return p

    def test_runs_worker_with_limit_and_records(self) -> None:
        worker = self._fake_worker(
            "import sys\nprint('args', ' '.join(sys.argv[1:]))\nsys.exit(3)\n"
        )
        out = io.StringIO()
        with mock.patch.object(w, "WORKER", worker), mock.patch.dict(
            os.environ, {w.WORKER_PYTHON_ENV: sys.executable}
        ), redirect_stdout(out):
            rc = w.drain_once(reason="test")
        self.assertEqual(rc, 3)
        self.assertIn(f"args --limit {w.DRAIN_LIMIT}", out.getvalue())
        data = json.loads(w.STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["last_drain_exit"], 3)
        self.assertEqual(data["last_drain_reason"], "test")
        self.assertIn("args --limit", data["last_drain_tail"])

    def test_worker_gets_env(self) -> None:
        worker = self._fake_worker(
            "import os\nprint('mode', os.environ.get('KURASHIFT_FORM_FILL_MODE'))\n"
        )
        out = io.StringIO()
        with mock.patch.object(w, "WORKER", worker), mock.patch.dict(
            os.environ, {"KURASHIFT_FORM_FILL_MODE": "headless"}
        ), redirect_stdout(out):
            self.assertEqual(w.drain_once(reason="env"), 0)
        self.assertIn("mode headless", out.getvalue())

    def test_busy_returns_minus_one(self) -> None:
        self.assertTrue(w._drain_lock.acquire(blocking=False))
        try:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(w.drain_once(reason="busy"), -1)
        finally:
            w._drain_lock.release()


class SignalTest(unittest.TestCase):
    def tearDown(self) -> None:
        w._stop = False
        w._wake.clear()

    def test_sigusr1_requests_drain(self) -> None:
        with redirect_stdout(io.StringIO()):
            w.on_signal(signal.SIGUSR1, None)
        self.assertTrue(w._wake.is_set())
        self.assertEqual(getattr(w._wake, "reason"), "sigusr1")
        self.assertFalse(w._stop)

    def test_sigterm_stops(self) -> None:
        with redirect_stdout(io.StringIO()):
            w.on_signal(signal.SIGTERM, None)
        self.assertTrue(w._stop)
        self.assertTrue(w._wake.is_set())


class DryRunTest(unittest.TestCase):
    def test_dry_run_prints_presence_only(self) -> None:
        secret = "dummy-secret-value"
        env = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": secret}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(
            w, "acquire_lock", side_effect=AssertionError("no lock in dry-run")
        ), mock.patch.object(w, "drain_once", side_effect=AssertionError("no drain")), redirect_stdout(out):
            self.assertEqual(w.main(["--dry-run"]), 0)
        text = out.getvalue()
        self.assertNotIn(secret, text)
        self.assertNotIn("example.invalid", text)
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY=あり", text)
        self.assertIn("# worker:", text)

    def test_missing_keys_shown_as_none(self) -> None:
        lines = w.describe_config(NO_KEYS)
        self.assertIn("JARVIS_SUPABASE_URL=なし", lines[-1])

    def test_no_args_is_normal_mode(self) -> None:
        self.assertFalse(w.parse_args([]).dry_run)


class RealtimeNoEnvTest(_TmpState):
    def test_realtime_skips_without_keys(self) -> None:
        fake = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"supabase": fake}), redirect_stdout(io.StringIO()):
            w.realtime_thread_main()
        fake.create_async_client.assert_not_called()
        data = json.loads(w.STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["realtime"], "skip:no_env")


if __name__ == "__main__":
    unittest.main()
