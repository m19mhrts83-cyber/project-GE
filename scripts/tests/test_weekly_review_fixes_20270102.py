"""314 週次レビュー 2027-01-02 の修正の確認。"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_agent_weekly_activity as act  # noqa: E402
import jarvis_weekly_review_314 as wr  # noqa: E402

SINCE = datetime(2026, 12, 26, tzinfo=timezone.utc)


class GhaPerWorkflowTest(unittest.TestCase):
    def test_files_from_config(self):
        cfg = {"agents": {"1": {"gha": {"workflows": ["b.yml", "a.yml"]}}, "2": {"gha": {"workflows": ["a.yml"]}},
                          "3": {"logs": {}}, "4": None}}
        self.assertEqual(act.gha_workflow_files(cfg), ["a.yml", "b.yml"])

    def test_each_workflow_is_fetched_separately(self):
        calls = []

        def run(cmd, **_):
            wf = cmd[cmd.index("--workflow") + 1]
            calls.append(wf)
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"workflowName": wf}]), "")

        with mock.patch.object(act.subprocess, "run", run):
            got = act.fetch_gha_runs(SINCE, ["a.yml", "b.yml"])
        self.assertEqual(sorted(calls), ["a.yml", "b.yml"])
        self.assertEqual([r["workflowName"] for r in got], ["a.yml", "b.yml"])

    def test_one_failure_is_not_hidden(self):
        def run(cmd, **_):
            bad = "b.yml" in cmd
            return subprocess.CompletedProcess(cmd, int(bad), "[]", "boom" if bad else "")

        with mock.patch.object(act.subprocess, "run", run), self.assertRaises(RuntimeError):
            act.fetch_gha_runs(SINCE, ["a.yml", "b.yml"])


class WorkflowDepsTest(unittest.TestCase):
    def deps(self, files):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "scripts").mkdir()
            (root / ".github" / "workflows").mkdir(parents=True)
            for name, text in files.items():
                (root / "scripts" / name).write_text(text, encoding="utf-8")
            (root / ".github" / "workflows" / "w.yml").write_text("run: python scripts/main.py\n", encoding="utf-8")
            with mock.patch.object(wr, "REPO", root):
                return wr.collect_workflow_deps()

    def test_lazy_import_deep_in_a_helper_is_not_missing(self):
        self.assertEqual(self.deps({
            "main.py": "def f():\n    import helper\n",
            "helper.py": "def g():\n    import yaml\n    import deep\n",
            "deep.py": "import yaml\n",
        }), [])

    def test_real_missing_is_still_found(self):
        self.assertEqual(self.deps({"main.py": "def f():\n    import yaml\n"}), ["w.yml: pyyaml"])
        self.assertEqual(self.deps({"main.py": "def f():\n    import helper\n", "helper.py": "import yaml\n"}),
                         ["w.yml: pyyaml"])


class LineJudgeTest(unittest.TestCase):
    def test_empty_error_value_is_normal(self):
        self.assertFalse(wr.is_error_line('  "error": ""'))
        self.assertTrue(wr.is_error_line('  "error": "timeout"'))

    def test_ai_mentions_are_not_calls(self):
        for ln in ('BUNDLE_ID = "com.openai.sky.dive"', "find_cursor_agent() {", "  for name in agent cursor-agent; do",
                   'return Unit("other", "本体（手動・launchd の claude -p など）")',
                   "  JARVIS_CURSOR_AGENT_BIN            場所（無ければ PATH の agent / cursor-agent）"):
            self.assertFalse(wr.is_ai_call_line(ln), ln)

    def test_real_calls_are_kept(self):
        for ln in ("agent = find_cursor_agent()", "import openai", 'subprocess.run(["cursor-agent", "-p", q])',
                   'claude -p "要約して"'):
            self.assertTrue(wr.is_ai_call_line(ln), ln)


if __name__ == "__main__":
    unittest.main()
