"""scripts/jarvis_kurashift_job_kick.py のテスト。

本物の watch にシグナルは送らず、worker も動かさない（kill と subprocess.call は偽物）。
pid ファイルは一時フォルダだけ。ブラウザ・画面・ログイン・launchd も使わない。
"""

from __future__ import annotations

import io
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_job_kick as k  # noqa: E402


class _Kill:
    """os.kill の偽物。alive=False なら OSError を出す。送ったシグナルを記録する。"""

    def __init__(self, alive: bool) -> None:
        self.alive = alive
        self.sent: list[tuple[int, int]] = []

    def __call__(self, pid: int, sig: int) -> None:
        if not self.alive:
            raise ProcessLookupError("no such process")
        self.sent.append((pid, sig))


class _Call:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[tuple[list, dict]] = []

    def __call__(self, cmd, **kw) -> int:
        self.calls.append((cmd, kw))
        return self.rc


class TmpDir(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.pid_path = self.dir / "watch.pid"


class TestReadPid(TmpDir):
    def test_missing(self) -> None:
        self.assertEqual(k.read_pid(self.pid_path), 0)

    def test_empty_and_garbage(self) -> None:
        self.pid_path.write_text("", encoding="utf-8")
        self.assertEqual(k.read_pid(self.pid_path), 0)
        self.pid_path.write_text("abc", encoding="utf-8")
        self.assertEqual(k.read_pid(self.pid_path), 0)

    def test_number(self) -> None:
        self.pid_path.write_text(" 4321\n", encoding="utf-8")
        self.assertEqual(k.read_pid(self.pid_path), 4321)


class TestResolvePython(TmpDir):
    def test_env_existing(self) -> None:
        py = self.dir / "py"
        py.write_text("", encoding="utf-8")
        got = k.resolve_worker_python({k.WORKER_PYTHON_ENV: str(py)}, home=self.dir)
        self.assertEqual(got, str(py))

    def test_env_missing_falls_back_to_current(self) -> None:
        got = k.resolve_worker_python({k.WORKER_PYTHON_ENV: str(self.dir / "nope")}, home=self.dir)
        self.assertEqual(got, sys.executable)

    def test_home_default(self) -> None:
        py = self.dir / k.WORKER_PYTHON_REL_DEFAULT
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        self.assertEqual(k.resolve_worker_python({}, home=self.dir), str(py))

    def test_no_home_python(self) -> None:
        self.assertEqual(k.resolve_worker_python({}, home=self.dir), sys.executable)


class TestKick(TmpDir):
    def test_alive_sends_sigusr1(self) -> None:
        self.pid_path.write_text("777", encoding="utf-8")
        kill, call = _Kill(alive=True), _Call()
        with redirect_stdout(io.StringIO()) as out:
            rc = k.kick(self.pid_path, kill=kill, call=call, env={})
        self.assertEqual(rc, 0)
        self.assertEqual(kill.sent, [(777, 0), (777, signal.SIGUSR1)])
        self.assertEqual(call.calls, [])
        self.assertIn("kicked watch pid=777", out.getvalue())

    def test_dead_runs_worker_once(self) -> None:
        self.pid_path.write_text("777", encoding="utf-8")
        kill, call = _Kill(alive=False), _Call(rc=5)
        with redirect_stdout(io.StringIO()) as out:
            rc = k.kick(self.pid_path, kill=kill, call=call, env={k.WORKER_PYTHON_ENV: ""})
        self.assertEqual(rc, 5)
        self.assertEqual(len(call.calls), 1)
        cmd, kw = call.calls[0]
        self.assertEqual(cmd[1:], [str(k.WORKER), "--once"])
        self.assertEqual(kw["cwd"], str(k.REPO))
        self.assertIn("not alive", out.getvalue())

    def test_no_pid_file_runs_worker(self) -> None:
        kill, call = _Kill(alive=True), _Call()
        with redirect_stdout(io.StringIO()):
            k.kick(self.pid_path, kill=kill, call=call, env={})
        self.assertEqual(kill.sent, [])
        self.assertEqual(len(call.calls), 1)


class TestDryRun(TmpDir):
    def test_describe_does_not_send(self) -> None:
        self.pid_path.write_text("777", encoding="utf-8")
        kill = _Kill(alive=True)
        lines = k.describe(self.pid_path, kill=kill, env={})
        self.assertEqual(kill.sent, [(777, 0)])  # 生死確認だけ。SIGUSR1 は送らない
        self.assertTrue(any("SIGUSR1 を pid=777" in s for s in lines))

    def test_main_dry_run_no_side_effects(self) -> None:
        with mock.patch.object(k, "PID_PATH", self.pid_path), mock.patch.object(
            k.subprocess, "call"
        ) as call, mock.patch.object(k.os, "kill") as kill, redirect_stdout(io.StringIO()) as out:
            rc = k.main(["--dry-run"])
        self.assertEqual(rc, 0)
        call.assert_not_called()
        kill.assert_not_called()  # pid ファイルが無いので生死確認もしない
        self.assertIn("worker --once を動かす", out.getvalue())

    def test_parse_args_default(self) -> None:
        self.assertFalse(k.parse_args([]).dry_run)


if __name__ == "__main__":
    unittest.main()
