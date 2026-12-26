"""318 の停止通知と大佐向け一覧。外部サービスには接続しない。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/tests").is_dir())
sys.path.insert(0, str(ROOT / "scripts/tests"))
from test_todoist_318_triage import Base, FakeReader, TODAY, task


class Unavailable(FakeReader):
    def get(self, path):
        raise HTTPError(path, 503, "", {}, None)


class StaleOpsTest(Base):
    def test_http_503(self):
        for dry, send in [(True, True), (False, False), (False, True)]:
            run = self.run_once(Unavailable([]), dry=dry, send_slack=send)
            self.assertEqual(run["result"], "failed")
            self.assertIn("503", run["stop_reason"])
            if send and not dry:
                saved = json.loads((self.paths.runs / (run["run_id"] + ".json")).read_text())
                self.assertTrue(saved["notify"]["ops_sent"])
                self.assertEqual([ch for ch, _ in self.posts], ["ops", "hub"])
                self.assertIn("503", self.posts[0][1])
                self.assertEqual(len(self.posts[0][1].splitlines()), 2)
                self.assertEqual(self.posts[0][1].splitlines()[1], "判定: 🔴 処理失敗")
            else:
                self.assertEqual(self.posts, [])

    def test_stale_boundary_and_lifecycle(self):
        old = (TODAY - timedelta(days=30)).isoformat()
        tasks = [task("a", added_at=old, note_count=0, due=None),
                 task("b", updated_at=old, note_count=1),
                 task("c", updated_at=TODAY.isoformat(), added_at=old),
                 task("d", added_at=old, checked=True)]
        comments = {"b": [{"id": "comment", "posted_at": old + "T18:00:00Z"}]}
        self.sb.decisions = [{"target_id": "a", "action": "defer"}]
        reader = FakeReader(tasks, comments)
        path = self.paths.root / "colonel_stale.json"
        dry = self.run_once(reader, dry=True, max_tasks=1)
        self.assertEqual(dry["colonel_stale"], {"new": 1, "continuing": 0, "unknown": 0})
        self.assertFalse(path.exists())
        self.assertFalse(self.paths.history.exists())
        self.paths.history.write_text(json.dumps({"tasks": {"a": {"last_evaluated": TODAY.isoformat()}}}))
        self.run_once(reader)
        items = json.loads(path.read_text())["items"]
        self.assertEqual([(i["task_id"], i["last_activity_day"], i["owner_answer"]) for i in items],
                         [("a", old, "defer")])
        again = self.run_once(reader)
        self.assertIn("新規0・継続1", again["hub_report_draft"])
        tasks[0]["checked"] = True
        self.run_once(reader)
        self.assertEqual(json.loads(path.read_text())["items"], [])
        history = json.loads(self.paths.history.read_text())["tasks"]
        self.assertFalse(history["a"].get("stale_for_colonel"))

    def test_failed_comment_read_never_assumes_stale(self):
        old = (TODAY - timedelta(days=40)).isoformat()
        run = self.run_once(FakeReader([task("a", added_at=old)], fail_comments=["a"]))
        self.assertEqual(run["colonel_stale"], {"new": 0, "continuing": 0, "unknown": 1})


@unittest.skipUnless(shutil.which("zsh"), "launchd runner requires zsh")
class RunnerTest(unittest.TestCase):
    def test_only_current_run_can_suppress_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runner = root / "launchd/jarvis_todoist_318_runner.sh"
            runner.parent.mkdir()
            shutil.copy2(ROOT / "launchd" / runner.name, runner)
            py = root / "selenium_env/venv/bin/python"
            py.parent.mkdir(parents=True)
            py.symlink_to(sys.executable)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "jarvis_slack_webhook_post.py").write_text(
                "from pathlib import Path\nimport sys\nassert '--channel' in sys.argv and 'ops' in sys.argv\n"
                "Path('posted').touch()\n")
            marker = root / "posted"
            for name in ("jarvis_todoist_313_done_elsewhere.py", "jarvis_todoist_313_weekly.py"):
                (scripts / name).write_text("raise SystemExit(0)")
            logs = root / ".jarvis_state/todoist_318/runs"
            logs.mkdir(parents=True)
            rid = "r318-20261204T103005-abcd"
            (logs / (rid + ".json")).write_text('{"notify":{"ops_sent":true}}')
            for rc, current, flag, expected in [(2, "", True, True), (2, rid, True, False),
                                                (1, "", True, True), (0, "", True, False),
                                                (2, "", False, False)]:
                (scripts / "jarvis_todoist_318_triage.py").write_text(
                    f"print('318_run_id={current}')\nraise SystemExit({rc})")
                env = dict(os.environ, HOME=tmp, TODOIST_318_RUN_FLAGS="--send-slack" if flag else "")
                result = subprocess.run(["zsh", str(runner)], env=env)
                self.assertEqual(result.returncode, rc)
                self.assertEqual(marker.exists(), expected)
                marker.unlink(missing_ok=True)


@unittest.skipUnless(shutil.which("zsh"), "launchd runner requires zsh")
class Runner313Test(unittest.TestCase):
    """313 の定時2本（閉じ漏れ＝毎朝・週の整理＝金曜だけ）を 318 の runner で回す（2026-12-05 統合）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = root = Path(self._tmp.name)
        self.runner = root / "launchd/jarvis_todoist_318_runner.sh"
        self.runner.parent.mkdir()
        shutil.copy2(ROOT / "launchd" / self.runner.name, self.runner)
        py = root / "selenium_env/venv/bin/python"
        py.parent.mkdir(parents=True)
        py.symlink_to(sys.executable)
        self.scripts = root / "scripts"
        self.scripts.mkdir()
        (self.scripts / "jarvis_slack_webhook_post.py").write_text(
            "from pathlib import Path\nimport sys\nPath('posted').write_text(sys.argv[-1])\n")
        (self.scripts / "jarvis_todoist_318_triage.py").write_text("raise SystemExit(0)")

    def tearDown(self):
        self._tmp.cleanup()

    def fake(self, name, rc=0):
        (self.scripts / name).write_text(
            "from pathlib import Path\nimport sys\n"
            f"Path('ran_{name}').write_text(' '.join(sys.argv[1:]))\nraise SystemExit({rc})")

    def run_runner(self, dow, **extra):
        env = dict(os.environ, HOME=str(self.root), TODOIST_318_RUN_FLAGS="--send-slack", T318_DOW_OVERRIDE=dow)
        env.update(extra)
        return subprocess.run(["zsh", str(self.runner)], env=env).returncode

    def ran(self, name):
        p = self.root / f"ran_{name}"
        return p.read_text() if p.exists() else None

    def test_weekly_only_on_friday_and_leak_every_day(self):
        self.fake("jarvis_todoist_313_done_elsewhere.py")
        self.fake("jarvis_todoist_313_weekly.py")
        self.assertEqual(self.run_runner("3"), 0)
        self.assertEqual(self.ran("jarvis_todoist_313_done_elsewhere.py"), "--publish")
        self.assertIsNone(self.ran("jarvis_todoist_313_weekly.py"))
        self.assertEqual(self.run_runner("5"), 0)
        self.assertEqual(self.ran("jarvis_todoist_313_weekly.py"), "--apply")
        self.assertFalse((self.root / "posted").exists())

    def test_313_failure_is_reported_and_exit_nonzero(self):
        self.fake("jarvis_todoist_313_done_elsewhere.py", rc=2)
        self.fake("jarvis_todoist_313_weekly.py")
        self.assertEqual(self.run_runner("5"), 1)
        self.assertIsNotNone(self.ran("jarvis_todoist_313_weekly.py"))  # 片方が落ちても他方は回す
        self.assertIn("313閉じ漏れ exit 2", (self.root / "posted").read_text())

    def set_last_weekly(self, days_ago):
        state = self.root / ".jarvis_state/todoist_313_weekly.json"
        state.parent.mkdir(exist_ok=True)
        at = datetime.now(timezone(timedelta(hours=9))) - timedelta(days=days_ago)
        state.write_text(json.dumps({"at": at.isoformat()}))

    def test_missed_friday_is_caught_up(self):
        self.fake("jarvis_todoist_313_done_elsewhere.py")
        self.fake("jarvis_todoist_313_weekly.py")
        self.set_last_weekly(0)
        self.assertEqual(self.run_runner("6"), 0)
        self.assertIsNone(self.ran("jarvis_todoist_313_weekly.py"))
        self.set_last_weekly(8)
        self.assertEqual(self.run_runner("6"), 0)
        self.assertEqual(self.ran("jarvis_todoist_313_weekly.py"), "--apply")

    def test_318_stop_switch_also_stops_313(self):
        self.fake("jarvis_todoist_313_done_elsewhere.py")
        self.fake("jarvis_todoist_313_weekly.py")
        self.assertEqual(self.run_runner("5", TODOIST_318_STOP="1"), 0)
        stop = self.root / ".jarvis_state/todoist_318/STOP"
        stop.parent.mkdir(parents=True)
        stop.touch()
        self.assertEqual(self.run_runner("5"), 0)
        self.assertIsNone(self.ran("jarvis_todoist_313_done_elsewhere.py"))
        self.assertIsNone(self.ran("jarvis_todoist_313_weekly.py"))

    def test_skip_switch(self):
        self.fake("jarvis_todoist_313_done_elsewhere.py")
        self.fake("jarvis_todoist_313_weekly.py")
        self.assertEqual(self.run_runner("5", TODOIST_318_SKIP_313="1"), 0)
        self.assertIsNone(self.ran("jarvis_todoist_313_done_elsewhere.py"))
        self.assertIsNone(self.ran("jarvis_todoist_313_weekly.py"))
