"""python3 -m unittest scripts/tests/test_jarvis_weekly_review_314.py
314 週次チェックの設定と --check（アイテム570）。集計の中身は test_weekly_review_*.py。
ネット・gh・Slack・本物の .env は使わない。値はすべて架空。
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_weekly_review_314 as wr  # noqa: E402

HOOKS = ("SLACK_WEBHOOK_AI_TEAM_OPS", "SLACK_WEBHOOK_AI_TEAM_HUB", "SLACK_WEBHOOK_AI_TEAM_REPORT")
SECRET = "dummy-secret-value"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.settings = {}
        for p in (
            mock.patch.object(wr, "personal_value", lambda k: os.environ.get(k) or self.settings.get(k, "")),
            mock.patch.dict(os.environ, {"PATH": os.environ.get("PATH", ""), "HOME": str(self.dir)}, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)


class Settings(Base):
    def test_dashboard_from_setting(self):
        self.settings["JARVIS_DASHBOARD_URL"] = "https://dash.example.test/"
        self.assertEqual(wr.dashboard_link("/review#stage", "決める"),
                         ["<https://dash.example.test/review#stage|決める>"])

    def test_dashboard_from_profile_then_none(self):
        import agent_profile

        with mock.patch.object(agent_profile, "load", return_value={"dashboard": {"base_url": "https://p.example.test"}}):
            self.assertEqual(wr.dashboard_base(), "https://p.example.test")
        with mock.patch.object(agent_profile, "load", return_value={}):
            self.assertEqual(wr.dashboard_link("/x", "y"), [])
        err = io.StringIO()
        with mock.patch.object(agent_profile, "load", side_effect=agent_profile.ProfileError("/secret/path")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(wr.dashboard_link("/x", "y"), [])
        self.assertNotIn("/secret/path", err.getvalue())

    def test_broken_env_file_falls_back_to_environment(self):
        with mock.patch.object(wr, "personal_value", side_effect=ValueError("No closing quotation")):
            self.assertEqual(wr.setting("OWNER_NAME"), "")

    def test_owner_name_in_cursor_flag(self):
        p = self.dir / "usage.json"
        p.write_text(json.dumps({"latest": {"generated_at": "2026-01-03T09:00:00", "cursor_fetch_line": "x"}}))
        self.assertTrue(wr.cursor_fetch_flag("2026-01-03", p).endswith("再ログインはオーナーさん"))
        self.settings["OWNER_NAME"] = "見本"
        self.assertTrue(wr.cursor_fetch_flag("2026-01-03", p).endswith("再ログインは見本さん"))

    def test_log_root_from_environment(self):
        code = "import jarvis_weekly_review_314 as w; print(w.LOG_ROOT)"
        for env, want in (({"JARVIS_AGENT_ACTIVITY_LOG_ROOT": "/tmp/dummy-logs"}, "/tmp/dummy-logs"),
                          ({}, str(self.dir / "Library" / "Logs"))):
            r = subprocess.run([sys.executable, "-c", code], cwd=SCRIPTS, capture_output=True, text=True,
                               env={**os.environ, **env})
            self.assertEqual(r.stdout.strip(), want, r.stderr)

    def test_no_personal_literals(self):
        text = Path(wr.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"/Users/|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|https://[\w-]+\.vercel\.app", text))


class TestsEnv(Base):
    def test_strips_names_from_main_checkout_too(self):
        # 別 worktree にはリポ直下の .env が無い。本体側の名前でも外す
        main = self.dir / "git-repos"
        main.mkdir()
        (main / ".env.jarvis_private").write_text(f"DUMMY_KEY={SECRET}\n", encoding="utf-8")
        with mock.patch.object(wr, "REPO", self.dir / "worktree"):
            self.assertEqual(wr.tests_env({"DUMMY_KEY": SECRET, "KEEP": "1"}), {"KEEP": "1"})

    def test_named_file_is_the_only_one(self):
        env = {"WEEKLY_REVIEW_314_ENV_FILE": "/tmp/a.env", "JARVIS_PRIVATE_ENV_FILE": "/tmp/b.env"}
        self.assertEqual(wr.private_env_files(env), [Path("/tmp/a.env")])


class Check(Base):
    def setUp(self):
        super().setUp()
        self.logs = self.dir / "logs"
        (self.logs / "jarvis_sample").mkdir(parents=True)
        self.out = self.dir / "out"
        self.settings.update({k: SECRET for k in HOOKS})
        self.settings.update({"OWNER_NAME": "見本", "JARVIS_DASHBOARD_URL": "https://dash.example.test"})
        self.local = mock.Mock(return_value=True)
        for p in (
            mock.patch.object(wr, "LOG_ROOT", self.logs),
            mock.patch.object(wr, "OUT_DIR", self.out),
            mock.patch.object(wr, "OFFSETS_PATH", self.out / "log_offsets.json"),
            mock.patch.object(wr, "_local_ok", self.local),
            mock.patch.object(wr.shutil, "which", return_value="/usr/bin/true"),
            mock.patch.object(wr, "_run", side_effect=AssertionError("通信しない")),
            mock.patch.object(wr, "post_slack", side_effect=AssertionError("送らない")),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            rc = wr.main()
        return rc, out.getvalue()

    def test_ok_without_network_or_writes(self):
        rc, out = self.run_main("--check")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.out.exists())
        for hidden in (SECRET, "見本", "dash.example.test", str(self.dir)):
            self.assertNotIn(hidden, out)

    def test_missing_items_are_ng(self):
        del self.settings[HOOKS[1]]
        self.local.return_value = False
        rc, out = self.run_main("--check")
        self.assertEqual(rc, 1)
        for name in ("git の origin/main", "gh（GitHub CLI）", HOOKS[1]):
            self.assertIn(f"NG {name}", out)

    def test_optional_settings_do_not_fail(self):
        del self.settings["OWNER_NAME"]
        rc, out = self.run_main("--check")
        self.assertEqual(rc, 0, out)
        self.assertIn("-- OWNER_NAME", out)

    def test_broken_offsets(self):
        self.out.mkdir()
        (self.out / "log_offsets.json").write_text("{", encoding="utf-8")
        rc, out = self.run_main("--check")
        self.assertEqual(rc, 1)
        self.assertIn("NG 前回読んだ位置", out)

    def test_disabled_still_checks(self):
        os.environ["JARVIS_WEEKLY_REVIEW_314_DISABLE"] = "1"
        rc, out = self.run_main("--check")
        self.assertEqual(rc, 0)
        self.assertIn("-- 停止スイッチ", out)
        self.assertEqual(self.run_main("--post"), (0, f"{wr.LOG}: disabled\n"))

    def test_check_with_post_is_refused(self):
        for other in ("--post", "--dry-run"):
            with self.assertRaises(SystemExit) as e:
                self.run_main("--check", other)
            self.assertEqual(e.exception.code, 2)


class LocalOk(unittest.TestCase):
    def test_output_is_discarded(self):
        with mock.patch.object(wr.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertTrue(wr._local_ok(["gh", "auth", "token"]))
        self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

    def test_missing_command(self):
        self.assertFalse(wr._local_ok(["no-such-command-314"]))


if __name__ == "__main__":
    unittest.main()
