"""scripts/jarvis_westudy_forum_post_watch.py のテスト。

ネットに出ない。Supabase は偽のクライアント、worker の起動は subprocess.run をモックする。
state と pid は一時ディレクトリ（JARVIS_WESTUDY_FORUM_STATE_DIR）に置く。秘密は架空の値だけ。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "jarvis_westudy_forum_post_watch.py"
PREFIX = ("JARVIS_WESTUDY_FORUM_", "JARVIS_PYTHON", "JARVIS_SUPABASE_")


def load(env: dict[str, str] | None = None):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(PREFIX)}
    clean.update(env or {})
    with mock.patch.dict(os.environ, clean, clear=True):
        spec = importlib.util.spec_from_file_location("wsf_watch_under_test", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
    return mod


class FakeQuery:
    def __init__(self, table: "FakeTable") -> None:
        self.t = table

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def upsert(self, row):
        self.t.upserts.append(row)
        return self

    def execute(self):
        if self.t.fail:
            raise RuntimeError("架空の失敗")
        return SimpleNamespace(data=self.t.data, count=self.t.count)


class FakeTable:
    def __init__(self, data=None, count=None, fail=False) -> None:
        self.data = data or []
        self.count = count
        self.fail = fail
        self.upserts: list[dict] = []


class FakeSB:
    def __init__(self, **tables: FakeTable) -> None:
        self.tables = tables

    def table(self, name: str):
        return FakeQuery(self.tables.setdefault(name, FakeTable()))


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.m = load({"JARVIS_WESTUDY_FORUM_STATE_DIR": str(self.state)})


class ConfigTest(unittest.TestCase):
    def test_defaults_keep_previous_values(self) -> None:
        m = load()
        self.assertEqual(m.POLL_SEC, 3)
        self.assertEqual(m.FALLBACK_POLL_SEC, 30)
        self.assertEqual(m.MAX_BACKOFF_SEC, 300)
        self.assertEqual(m.HEARTBEAT_DB_EVERY_SEC, 300)
        self.assertEqual(m.WAKE_NETWORK_WAIT_SEC, 4)
        self.assertEqual(m.DRAIN_LIMIT, 5)
        self.assertEqual(m.DRAIN_TIMEOUT_SEC, 1900)
        self.assertEqual(m.STATE_PATH, REPO / ".jarvis_state" / "westudy_forum_post_watch.json")
        self.assertEqual(m.LOCK_PATH, REPO / ".jarvis_state" / "westudy_forum_post_watch.pid")
        self.assertEqual(m.PY, Path.home() / "selenium_env" / "venv" / "bin" / "python")

    def test_env_overrides(self) -> None:
        m = load(
            {
                "JARVIS_WESTUDY_FORUM_PYTHON": "/opt/fake/python",
                "JARVIS_PYTHON": "/opt/other/python",
                "JARVIS_WESTUDY_FORUM_STATE_DIR": "/tmp/fake_state",
                "JARVIS_WESTUDY_FORUM_POLL_SEC": "7",
                "JARVIS_WESTUDY_FORUM_DRAIN_LIMIT": "2",
                "JARVIS_WESTUDY_FORUM_DRAIN_TIMEOUT_SEC": "60",
            }
        )
        self.assertEqual(m.PY, Path("/opt/fake/python"))
        self.assertEqual(m.STATE_PATH.parent, Path("/tmp/fake_state"))
        self.assertEqual(m.POLL_SEC, 7)
        self.assertEqual(m.DRAIN_LIMIT, 2)
        self.assertEqual(m.DRAIN_TIMEOUT_SEC, 60)

    def test_jarvis_python_fallback_and_bad_int(self) -> None:
        m = load({"JARVIS_PYTHON": "/opt/other/python", "JARVIS_WESTUDY_FORUM_POLL_SEC": "abc"})
        self.assertEqual(m.PY, Path("/opt/other/python"))
        self.assertEqual(m.POLL_SEC, 3)

    def test_no_home_absolute_path_in_source(self) -> None:
        self.assertNotIn("/Users/", SCRIPT.read_text(encoding="utf-8"))

    def test_no_supabase_env_means_no_client(self) -> None:
        m = load()
        self.assertIsNone(m.sb_client())
        self.assertEqual(m.queued_count(), 0)
        self.assertFalse(m.kick_meta_changed())


class PollDelayTest(Base):
    def test_backoff(self) -> None:
        m = self.m
        self.assertEqual(m.next_poll_delay(), 3.0)
        m._realtime_ok = True
        self.assertEqual(m.next_poll_delay(), 30.0)
        m._note_sb(False)
        self.assertEqual(m.next_poll_delay(), 60.0)
        for _ in range(10):
            m._note_sb(False)
        self.assertEqual(m.next_poll_delay(), 300.0)
        m._note_sb(True)
        self.assertEqual(m.next_poll_delay(), 30.0)


class SupabaseReadTest(Base):
    def test_queued_count_uses_count(self) -> None:
        self.m._sb_cached = FakeSB(glucon_report_drafts=FakeTable(data=[{"id": 1}], count=4))
        self.assertEqual(self.m.queued_count(), 4)
        self.assertEqual(self.m._sb_fail_streak, 0)

    def test_queued_count_failure_counts_streak(self) -> None:
        self.m._sb_cached = FakeSB(glucon_report_drafts=FakeTable(fail=True))
        with mock.patch("builtins.print"):
            self.assertEqual(self.m.queued_count(), 0)
        self.assertEqual(self.m._sb_fail_streak, 1)

    def test_kick_meta_first_seen_then_changed(self) -> None:
        meta = FakeTable(data=[{"value": "x", "updated_at": "t1"}])
        self.m._sb_cached = FakeSB(sync_meta=meta)
        self.assertFalse(self.m.kick_meta_changed())  # 初回は覚えるだけ
        self.assertFalse(self.m.kick_meta_changed())
        meta.data = [{"value": "x", "updated_at": "t2"}]
        self.assertTrue(self.m.kick_meta_changed())


class HeartbeatTest(Base):
    def test_local_state_merged_and_db_throttled(self) -> None:
        meta = FakeTable()
        self.m._sb_cached = FakeSB(sync_meta=meta)
        self.m.write_heartbeat(started_at="s")
        self.m.write_heartbeat()  # extra なし・300秒以内 → DB は書かない
        data = json.loads(self.m.STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["started_at"], "s")
        self.assertEqual(data["poll_sec"], 3)
        self.assertEqual(len(meta.upserts), 1)
        self.assertEqual(meta.upserts[0]["key"], "westudy_forum_post_watch")


class LockTest(Base):
    def test_lock_and_release(self) -> None:
        self.m.acquire_lock()
        self.assertEqual(self.m.LOCK_PATH.read_text(encoding="utf-8"), str(os.getpid()))
        self.m.release_lock()
        self.assertFalse(self.m.LOCK_PATH.exists())

    def test_other_live_pid_blocks(self) -> None:
        self.state.mkdir(parents=True)
        self.m.LOCK_PATH.write_text(str(os.getppid()), encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.m.acquire_lock()

    def test_stale_pid_is_taken_over(self) -> None:
        self.state.mkdir(parents=True)
        self.m.LOCK_PATH.write_text("999999", encoding="utf-8")
        with mock.patch.object(self.m.os, "kill", side_effect=OSError):
            self.m.acquire_lock()
        self.assertEqual(self.m.LOCK_PATH.read_text(encoding="utf-8"), str(os.getpid()))


class DrainTest(Base):
    def test_idle_poll_does_not_start_worker(self) -> None:
        with mock.patch.object(self.m, "queued_count", return_value=0), mock.patch.object(
            self.m.subprocess, "run"
        ) as run:
            self.assertEqual(self.m.drain_once(reason="poll"), 0)
        run.assert_not_called()
        self.assertEqual(json.loads(self.m.STATE_PATH.read_text())["queued"], 0)

    def test_queued_starts_worker_with_confirm_flag(self) -> None:
        done = SimpleNamespace(returncode=0, stdout="# posted 1\n", stderr="")
        with mock.patch.object(self.m, "queued_count", return_value=2), mock.patch.object(
            self.m.subprocess, "run", return_value=done
        ) as run, mock.patch("builtins.print"):
            self.assertEqual(self.m.drain_once(reason="realtime"), 0)
        args, kwargs = run.call_args
        cmd = args[0]
        self.assertEqual(cmd[1], str(self.m.WORKER))
        self.assertEqual(cmd[2:], ["--i-confirm-post", "--limit", "5"])
        self.assertNotIn("--show", cmd)  # headless のまま
        self.assertEqual(kwargs["timeout"], 1900)
        self.assertEqual(kwargs["cwd"], str(REPO))
        state = json.loads(self.m.STATE_PATH.read_text())
        self.assertEqual(state["last_drain_exit"], 0)
        self.assertEqual(state["last_drain_queued"], 2)

    def test_missing_python_falls_back_to_current(self) -> None:
        self.m.PY = Path(self.tmp.name) / "no_such_python"
        done = SimpleNamespace(returncode=3, stdout="", stderr="x")
        with mock.patch.object(self.m, "queued_count", return_value=0), mock.patch.object(
            self.m.subprocess, "run", return_value=done
        ) as run, mock.patch("builtins.print"):
            self.assertEqual(self.m.drain_once(reason="startup"), 3)  # startup は 0 件でも起動
        self.assertEqual(run.call_args[0][0][0], sys.executable)

    def test_busy_lock_skips(self) -> None:
        self.m._drain_lock.acquire()
        try:
            with mock.patch("builtins.print"):
                self.assertEqual(self.m.drain_once(reason="poll"), -1)
        finally:
            self.m._drain_lock.release()


if __name__ == "__main__":
    unittest.main()
