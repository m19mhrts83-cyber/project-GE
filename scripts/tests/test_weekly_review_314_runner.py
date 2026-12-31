"""launchd/weekly_review_314_runner.sh のテスト（本物の Supabase・Slack・Chrome・launchctl には触れない・外部送信なし）。

ランナーをリポの形のまま一時ディレクトリへ写し（launchd/ と scripts/ を偽物に差し替え）、
偽の Python（呼ばれたスクリプト名・引数・作業場所・秘密の有無を書き、FAKE_FAIL に名前があれば 1 で終わる）と
偽の .env で動かす。本物の scripts/ は呼ばない。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "weekly_review_314_runner.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("WEEKLY_REVIEW_314", "JARVIS_WEEKLY_REVIEW_314", "JARVIS_PRIVATE", "JARVIS_PYTHON",
        "JARVIS_SUPABASE", "DUMMY_SECRET", "FAKE_FAIL")
NOTE_DIR = "Documents/500_Obsidian_r1/03_Literature Note(まとめノート)/仕事術・AI連携/ループウェア週次"
NOTE_STEP = "jarvis_owner_decisions_weekly.py"
STEPS = [
    ("jarvis_cursor_usage_fetch.py", ""),
    ("jarvis_ai_usage_weekly.py", "--push"),
    ("jarvis_ai_usage_watch.py", "--weekly --push --post"),
    ("jarvis_loopware_weekly.py", "--publish"),
    (NOTE_STEP, "--obsidian-dir {home}/" + NOTE_DIR + " --out {root}/.jarvis_state/loopware/decisions.md"),
    ("jarvis_loopware_status.py", ""),
    ("jarvis_agent_weekly_activity.py", "--push"),
    ("jarvis_agent_stage_review.py", "--push"),
    ("agent_handoff_weekly.py", "--push"),
    ("jarvis_weekly_review_314.py", "--post"),
]


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        'name=$(basename "$1"); shift\n'
        f'echo "$name|$*|$(pwd)|${{DUMMY_SECRET_KEY:+key=set}}|${{JARVIS_WEEKLY_REVIEW_314_DISABLE:-}}" >> "{log}"\n'
        'echo "out-of-$name"\n'
        'case " $FAKE_FAIL " in *" $name "*) exit 1;; esac\n'
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class WeeklyReview314RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        # リポの形の写し: <root>/launchd/runner.sh と <root>/scripts/（中身は空でよい。偽 Python が名前だけ見る）
        self.root = self.d / "repo"
        (self.root / "launchd").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        self.runner = self.root / "launchd" / RUNNER.name
        shutil.copy2(RUNNER, self.runner)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        _fake_python(self.fake_py, self.log)
        self.ai_log = self.d / "ai_logs"
        self.home = self.d / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *, base: dict[str, str] | None = None, cwd: Path | None = None,
             **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env["HOME"] = str(self.home)
        env.update(base if base is not None else {
            "WEEKLY_REVIEW_314_ENV_FILE": str(self.env_file),
            "WEEKLY_REVIEW_314_PYTHON": str(self.fake_py),
            "WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR": str(self.ai_log),
        })
        env.update(extra)
        return subprocess.run([ZSH, str(self.runner)], env=env, capture_output=True, text=True,
                              timeout=30, cwd=str(cwd or self.d))

    def _steps(self) -> list[tuple[str, str]]:
        return [(n, a.format(home=self.home, root=self.root)) for n, a in STEPS]

    def _calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [ln.split("|") for ln in self.log.read_text(encoding="utf-8").splitlines()]

    def test_runs_all_steps_in_order_with_same_args(self):
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        # macOS は /var と /private/var の見え方が違うので、そろえて比べる
        self.assertEqual([(c[0], c[1].replace("/private/var/", "/var/")) for c in calls],
                         [(n, a.replace("/private/var/", "/var/")) for n, a in self._steps()])
        root = str(self.root.resolve())
        for c in calls:
            self.assertEqual(Path(c[2]).resolve(), Path(root), "リポのルートで動く")
            self.assertEqual(c[3], "key=set", ".env の秘密が子に渡る")

    def test_secret_value_and_source_output_not_logged(self):
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        outputs = [r.stdout, r.stderr]
        for p in [*self.ai_log.glob("*"), *(self.root / ".jarvis_state" / "loopware").glob("*")]:
            outputs.append(p.read_text(encoding="utf-8"))
        for text in outputs:
            self.assertNotIn("dummy-secret-value", text)
            self.assertNotIn("leaked-by-source", text)

    def test_logs_go_to_the_same_places(self):
        self._run()
        self.assertIn("out-of-jarvis_cursor_usage_fetch.py", (self.ai_log / "cursor_fetch.log").read_text())
        self.assertIn("out-of-jarvis_ai_usage_watch.py", (self.ai_log / "watch.log").read_text())
        lw = self.root / ".jarvis_state" / "loopware"
        self.assertEqual((lw / "weekly.md").read_text().strip(), "out-of-jarvis_loopware_weekly.py")
        self.assertIn("out-of-jarvis_loopware_status.py", (lw / "weekly.err").read_text())

    def test_default_ai_log_dir_is_under_home(self):
        r = self._run(base={"WEEKLY_REVIEW_314_ENV_FILE": str(self.env_file),
                            "WEEKLY_REVIEW_314_PYTHON": str(self.fake_py)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / "Library" / "Logs" / "jarvis_ai_usage" / "cursor_fetch.log").exists())

    def test_middle_failures_do_not_stop_and_final_rc_is_314(self):
        r = self._run(FAKE_FAIL="jarvis_ai_usage_weekly.py agent_handoff_weekly.py jarvis_loopware_weekly.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), len(STEPS))
        self.assertIn("611 ai_usage_weekly failed", r.stderr)
        self.assertIn("agent_handoff_weekly failed", r.stderr)
        r2 = self._run(FAKE_FAIL="jarvis_weekly_review_314.py")
        self.assertEqual(r2.returncode, 1)

    def test_note_failure_posts_one_line_to_ops_and_continues(self):
        r = self._run(FAKE_FAIL=f"{NOTE_STEP} jarvis_slack_webhook_post.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        names = [c[0] for c in self._calls()]
        self.assertEqual(names.count("jarvis_slack_webhook_post.py"), 1)
        self.assertEqual(names[-1], "jarvis_weekly_review_314.py")
        post = next(c[1] for c in self._calls() if c[0] == "jarvis_slack_webhook_post.py")
        self.assertIn("--channel ops", post)
        self.assertIn("ループウェア週報", post)

    def test_missing_env_stops_clearly_without_calling(self):
        r = self._run(WEEKLY_REVIEW_314_ENV_FILE=str(self.d / "nope.env"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("秘密の .env が無い", r.stderr)
        self.assertEqual(self._calls(), [])

    def test_env_file_falls_back_to_jarvis_private_then_repo_root(self):
        r = self._run(base={"JARVIS_PRIVATE_ENV_FILE": str(self.env_file),
                            "WEEKLY_REVIEW_314_PYTHON": str(self.fake_py),
                            "WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR": str(self.ai_log)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls()[0][3], "key=set")
        self.log.unlink()
        shutil.copy2(self.env_file, self.root / ".env.jarvis_private")
        r = self._run(base={"WEEKLY_REVIEW_314_PYTHON": str(self.fake_py),
                            "WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR": str(self.ai_log)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls()[0][3], "key=set")

    def test_python_from_jarvis_python_or_env_file(self):
        r = self._run(base={"WEEKLY_REVIEW_314_ENV_FILE": str(self.env_file),
                            "JARVIS_PYTHON": str(self.fake_py),
                            "WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR": str(self.ai_log)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), len(STEPS))
        self.log.unlink()
        env2 = self.d / "with_py.env"
        env2.write_text(f"WEEKLY_REVIEW_314_PYTHON={self.fake_py}\n", encoding="utf-8")
        r = self._run(base={"WEEKLY_REVIEW_314_ENV_FILE": str(env2),
                            "WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR": str(self.ai_log)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._calls()), len(STEPS))

    def test_disable_is_passed_to_python(self):
        self._run(JARVIS_WEEKLY_REVIEW_314_DISABLE="1")
        self.assertEqual(self._calls()[-1][4], "1")

    def test_dry_run_calls_nothing_and_shows_commands(self):
        r = self._run(WEEKLY_REVIEW_314_RUNNER_DRY_RUN="1", cwd=self.root / "launchd")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), [])
        self.assertFalse(self.ai_log.exists())
        root = str(self.root)  # pwd の見え方（/var と /private/var）はそろえず、そのまま比べる
        for name, args in self._steps():
            self.assertIn(f"{root}/scripts/{name} {args}".rstrip(), r.stdout)
        self.assertNotIn("dummy-secret-value", r.stdout)

    def test_no_home_absolute_path_in_runner(self):
        text = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)


if __name__ == "__main__":
    unittest.main()
