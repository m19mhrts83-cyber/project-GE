#!/usr/bin/env python3
"""811 ダッシュボード受け入れ係のテスト（ネット・gh に出ない）。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_dashboard_acceptance_811 as t  # noqa: E402

NOW = datetime(2026, 12, 27, 17, 45, tzinfo=t.JST)


class Fake(t.SampleRepo):
    """SampleRepo の一部だけを差し替える。"""

    def __init__(self, **kw):
        super().__init__(NOW)
        self.kw = kw

    def fetch(self):
        return self.kw.get("fetch", True)

    def production_sha(self):
        return self.kw.get("sha", ("a" * 40, "ok"))

    def is_ancestor(self, a, b):
        return self.kw.get("ancestor", True)

    def deploy_status(self, sha):
        return self.kw.get("status", ("success", "Deployment has completed"))

    def last_commit(self, ref, path):
        return "b" * 40, NOW - timedelta(minutes=self.kw.get("age_min", 180))

    def read(self, ref, path):
        for suffix, text in self.kw.get("files", {}).items():
            if path.endswith(suffix):
                return text
        return super().read(ref, path)


def run(repo, env=None, **kw):
    return t.run_trial(repo, NOW, env or {}, **kw)


class Acceptance811Test(unittest.TestCase):
    def test_all_match_is_ok_and_sends_nothing(self):
        r = run(Fake())
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["mismatches"], 0)
        states = {s["step"]: s["state"] for s in r["steps"]}
        self.assertEqual(sorted(states), [f"n0{i}" for i in range(1, 9)])
        self.assertEqual((states["n07"], states["n08"]), ("not_run", "not_run"))

    def test_status_and_node_mismatch_fail(self):
        team = json.dumps({"agents": [{"id": "999", "name": "見本係", "status": "運用"}]})
        flow = json.dumps({"flow": {"nodes": [{"id": "n01", "number": 1, "title": "別の名前", "actor": "プログラム"}]}})
        r = run(Fake(files={"agentTeam.json": team, "999.json": flow}))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["summary"]["mismatches"], 2)
        self.assertTrue(any("名前が違う" in p for p in r["problems"]))

    def test_missing_screen_flow_and_missing_agent_fail(self):
        r = run(Fake(files={"agentTeam.json": '{"agents": []}', "999.json": None}))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["summary"]["mismatches"], 2)

    def test_old_deploy_fails_but_fresh_merge_waits(self):
        self.assertEqual(run(Fake(ancestor=False))["status"], "failed")
        self.assertEqual(run(Fake(ancestor=False, age_min=5))["status"], "partial")

    def n02(self, **kw):
        r = run(Fake(ancestor=False, **kw))
        return r, next(s for s in r["steps"] if s["step"] == "n02")

    def test_failed_deploy_is_failed_even_when_fresh(self):
        # 2026-12-29 の取り違え: 9分後でも、上限で止まった物は待ちではない
        r, n02 = self.n02(age_min=9, status=("failure", "Deployment rate limited — retry in 24 hours."))
        self.assertEqual((r["status"], n02["verdict"], r["summary"]["mismatches"]), ("failed", "failed", 1))
        self.assertIn("Vercel の配備回数の上限で止まった", n02["problems"][0])
        self.assertIn("retry in 24 hours", n02["problems"][0])
        for state in ("failure", "error"):
            _, n02 = self.n02(age_min=9, status=(state, "Deployment has failed"))
            self.assertEqual(n02["verdict"], "failed")
            self.assertIn("Deployment has failed", n02["problems"][0])
            self.assertNotIn("上限", n02["problems"][0])

    def test_pending_waits_until_limit(self):
        for age, verdict, status in ((9, "unknown", "partial"), (60, "unknown", "partial"), (61, "failed", "failed")):
            r, n02 = self.n02(age_min=age, status=("pending", "Vercel is deploying your app"))
            self.assertEqual((n02["verdict"], r["status"]), (verdict, status))

    def test_unreadable_deploy_status(self):
        r, n02 = self.n02(age_min=9, status=(None, "gh で commit status が読めない"))
        self.assertEqual((n02["verdict"], r["status"]), ("unknown", "partial"))
        self.assertIn("commit status が読めない", n02["problems"][0])
        # 猶予を過ぎて本番に無いことは、status が読めなくても分かる（これまでと同じ mismatch）
        _, n02 = self.n02(age_min=180, status=(None, "gh で commit status が読めない"))
        self.assertEqual(n02["verdict"], "mismatch")

    def test_deploy_status_parses_github_reply(self):
        repo, calls = t.Repo(), []

        def reply(out):
            repo._run = lambda *a, **k: (calls.append(a), out)[1]
            return repo.deploy_status("c" * 40)

        rows = [{"context": "Vercel – agent-team-builder-demo", "state": "success", "description": "x"},
                {"context": "Vercel – jarvis-dashboard", "state": "failure", "description": "y"}]
        self.assertEqual(reply(json.dumps({"statuses": rows})), ("failure", "y"))
        for bad in (None, "{", "[]", '{"statuses": []}', json.dumps({"statuses": rows[:1]})):
            self.assertIsNone(reply(bad)[0])
        for c in calls:  # 読むだけ（GET のまま。書く指定を付けない）
            self.assertEqual((c[:2], len(c)), (("gh", "api"), 3))

    def test_unreadable_is_never_ok(self):
        for repo, kw in ((Fake(sha=(None, "x")), {}), (Fake(fetch=False), {}), (Fake(), {"remote": False}),
                         (Fake(ancestor=None), {}), (Fake(files={"agentTeam.json": "{"}), {}),
                         (Fake(files={"flow.json": "{"}), {})):
            self.assertEqual(run(repo, **kw)["status"], "partial")

    def test_stop_switch(self):
        for key in t.DISABLE_ENVS:
            self.assertEqual(run(Fake(), env={key: "1"}, mode="run")["status"], "skipped_disabled")

    def test_production_run_records_only(self):
        r = run(Fake(), mode="run", trigger="定時（launchd）")
        self.assertEqual((r["mode"], r["status"], r["steps"][0]["trigger"]), ("run", "ok", "定時（launchd）"))
        states = {s["step"]: s["state"] for s in r["steps"]}
        self.assertEqual((states["n07"], states["n08"]), ("not_run", "not_run"))  # 起票・Slack は入れていない
        with tempfile.TemporaryDirectory() as d:
            t.save_run(r, Path(d))
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["latest.json", "run.log", "runs"])
            self.assertIn("（本番）", (Path(d) / "run.log").read_text(encoding="utf-8"))

    def test_run_exit_code_and_flags(self):
        bad = Fake(files={"agentTeam.json": '{"agents": []}'})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(t, "Repo", lambda: bad), \
                mock.patch.dict(os.environ, {k: "" for k in t.DISABLE_ENVS}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(t.main(["run", "--state-dir", d]), 0)  # 食い違いは定時の失敗にしない
            self.assertIn('"status": "failed"', (Path(d) / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(t.main(["trial", "--state-dir", d]), 1)
            for flag in ("--sample", "--no-remote"):
                with self.assertRaises(SystemExit):
                    t.main(["run", flag, "--state-dir", d])

    def test_record_and_cli_sample(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(t.main(["trial", "--sample", "--state-dir", d]), 0)
            self.assertTrue((Path(d) / "trial.log").is_file())
            self.assertFalse((Path(d) / "latest.json").exists())  # 見本は「直近の実績」にしない

    def test_repo_reads_real_git(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                               cwd=d, check=True, capture_output=True)
            git("init", "-q")
            (Path(d) / "名前.txt").write_text("x", encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "c")
            repo = t.Repo(Path(d))
            self.assertEqual(repo.read("HEAD", "名前.txt"), "x")
            sha = repo.last_commit("HEAD", "名前.txt")[0]
            self.assertTrue(repo.is_ancestor(sha, "HEAD"))
            self.assertIsNone(repo.is_ancestor("f" * 40, "HEAD"))
            self.assertIsNone(repo.read("HEAD", "なし"))


if __name__ == "__main__":
    unittest.main()
