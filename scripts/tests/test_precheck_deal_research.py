"""アイテム589: 物件の詳しい調査の事前チェック。依頼あり・依頼なし・読めない の3通り（通信しない・架空の依頼）。"""
from __future__ import annotations

import contextlib
import io
import re
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_heartbeat as hb  # noqa: E402
import jarvis_schedule_watch as sw  # noqa: E402
import precheck_deal_research as pc  # noqa: E402

JOB = "orca:1234abcd"
DONE = '[{"id": "a", "status": "done"}]'
WAIT = '[{"id": "b", "status": "requested"}]'


class PrecheckDealResearchTest(unittest.TestCase):
    def call(self, waiting="[]", everything=DONE, rc=0, exc=None, argv=("--beat-job", JOB)):
        """main() を通しで動かす。(最後の行, 終了コード, 心拍に渡した引数の一覧)"""
        beats = []

        def fake_run(cmd, **_kw):
            if "jarvis_heartbeat.py" in cmd[1]:
                beats.append(cmd[2:])
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if exc:
                raise exc
            out = waiting if cmd[cmd.index("--status") + 1] == "requested" else everything
            return subprocess.CompletedProcess(cmd, rc, out, "")

        buf = io.StringIO()
        with mock.patch.object(pc.subprocess, "run", fake_run), mock.patch.object(hb, "load_env"), \
                contextlib.redirect_stdout(buf):
            code = pc.main(list(argv))
        return buf.getvalue().strip().splitlines()[-1], code, beats

    # ---- 依頼あり
    def test_waiting_wakes(self):
        self.assertEqual(self.call(waiting=WAIT, everything=DONE[:-1] + ", " + WAIT[1:]), ("seen=2 new=1", 0, []))

    # ---- 依頼なし
    def test_none_skips(self):
        self.assertEqual(self.call(), ("seen=1 new=0", 1, []))

    def test_empty_table_skips(self):
        self.assertEqual(self.call(everything="[]"), ("seen=0 new=0", 1, []))

    # ---- 読めない
    def test_unreadable_wakes_and_leaves_error(self):
        cases = {
            "list": {"rc": 1, "waiting": ""},
            "timeout": {"exc": subprocess.TimeoutExpired("x", 1)},
            "FileNotFoundError": {"exc": FileNotFoundError()},
            "shape": {"waiting": ""},
        }
        for why, kw in cases.items():
            with self.subTest(why):
                line, code, beats = self.call(**kw)
                self.assertEqual((line, code), (f"seen=0 new=1 error={why}", 0))
                self.assertEqual(len(beats), 1)
                self.assertEqual(beats[0][:4], ["--job", JOB, "--result", "error"])

    def test_wrong_shape_is_unreadable(self):
        for out in ("{}", "null", '["x"]', '[{"id": "a"}]'):
            with self.subTest(out):
                self.assertEqual(self.call(waiting=out)[:2], ("seen=0 new=1 error=shape", 0))

    def test_second_list_unreadable(self):
        self.assertEqual(self.call(everything="oops")[:2], ("seen=0 new=1 error=shape", 0))

    def test_without_beat_job_writes_nothing(self):
        self.assertEqual(self.call(rc=1, argv=()), ("seen=0 new=1 error=list", 0, []))

    def test_beat_failure_still_wakes(self):
        with mock.patch.object(pc.subprocess, "run", side_effect=OSError()), mock.patch.object(hb, "load_env"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pc.main(["--beat-job", JOB]), 0)


class WatchCountsItTest(unittest.TestCase):
    """見張りの数え方: 起こしただけでは 🟢。error を残すと 🔴、次に読めた回で戻る。"""

    def test_error_is_red_until_next_good_run(self):
        now = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)
        run_at = now - timedelta(minutes=30)
        seen_re = re.compile(r"seen=(\d+)")

        def run_of(at, status, code, out, n):
            return sw.orca_event({"scheduledFor": at.timestamp() * 1000, "status": status, "runNumber": n,
                                  "precheckResult": {"exitCode": code, "stdout": out}}, seen_re)

        def state(st, at):
            job = {"plan": sw.Plan(every_min=420), "has_precheck": True, "last_result": st["last_result"],
                   "last_why": st.get("last_why"), "last_run_at": datetime.fromisoformat(st["last_run_at"])}
            return sw.judge_job(job, st["days"], at, {})[0]

        st = {}
        sw.fold({"events": [run_of(run_at, "completed", 0, "seen=0 new=1 error=list", 1)]}, st, 45, now)
        self.assertEqual(state(st, now), "green")  # 起こしただけだと隠れる
        beat = hb.make_beat(JOB, "error", None, "読めない", run_at + timedelta(seconds=5))
        row = hb.merge_beat(None, beat)
        sw.apply_writer(st, [row])
        self.assertEqual(state(st, now), "red")

        later = now + timedelta(hours=7)
        sw.fold({"events": [run_of(later, "skipped_precheck", 1, "seen=1 new=0", 2)]}, st, 45, later)
        sw.apply_writer(st, [row])
        self.assertEqual(state(st, later), "green")


if __name__ == "__main__":
    unittest.main()
