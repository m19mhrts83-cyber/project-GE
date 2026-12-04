"""318 の停止通知と大佐向け一覧。外部サービスには接続しない。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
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
                self.assertEqual(len(self.posts[0][1].splitlines()), 1)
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
