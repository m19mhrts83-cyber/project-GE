"""314 週次: 直った PR の失敗を数えない・赤の理由を先頭に出す（2026-12-26 アイテム589。ネットワーク不要）。"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_red_streaks as rs  # noqa: E402
import jarvis_weekly_review_314 as wr  # noqa: E402


def run(i, at, *, wf="PR Checks", event="pull_request", branch="b"):
    return {"databaseId": i, "workflowName": wf, "createdAt": at, "event": event, "headBranch": branch}


class FixedPrFailureTest(unittest.TestCase):
    def left(self, failed, passed):
        rows, n = wr.drop_fixed_pr_failures(failed, lambda b: [r for r in passed if r["headBranch"] == b])
        self.assertEqual(n, len(failed) - len(rows))
        return [r["databaseId"] for r in rows]

    def test_only_later_success_of_same_check_counts(self):
        f = [run(1, "2026-12-17T00:04:35Z")]
        self.assertEqual(self.left(f, [run(2, "2026-12-17T00:06:09Z")]), [])
        self.assertEqual(self.left(f, []), [1])
        self.assertEqual(self.left(f, [run(2, "2026-12-17T00:01:00Z")]), [1])  # 通った後に壊れた
        self.assertEqual(self.left(f, [run(2, "2026-12-17T00:06:09Z", wf="Public guard")]), [1])
        self.assertEqual(self.left(f, [run(2, "2026-12-17T00:06:09Z", branch="other")]), [1])

    def test_main_and_schedule_failures_stay(self):
        f = [run(1, "2026-12-20T00:00:00Z", event="schedule", branch="main"),
             run(2, "2026-12-20T00:00:00Z", event="workflow_dispatch", branch="main")]
        ok = [run(3, "2026-12-21T00:00:00Z", event="schedule", branch="main")]
        self.assertEqual(self.left(f, ok), [1, 2])

    def test_unreadable_branch_keeps_failure(self):
        def boom(_):
            raise RuntimeError("gh")
        rows, n = wr.drop_fixed_pr_failures([run(1, "2026-12-20T00:00:00Z")], boom)
        self.assertEqual((len(rows), n), (1, 0))

    def test_collect_reads_failures_and_schedule_separately(self):
        def fake(cmd, **_):
            if cmd[1] == "workflow":
                return "[]"
            if "schedule" in cmd:
                return json.dumps([run(9, "2026-12-20T00:00:00Z", event="schedule", branch="main")])
            if "failure" in cmd:
                return json.dumps([run(1, "2026-12-20T00:00:00Z"), run(2, "2026-12-20T00:00:00Z", branch="c")])
            return json.dumps([run(3, "2026-12-20T00:05:00Z")] if cmd[-1] == "b" else [])
        with mock.patch.object(wr, "_run", side_effect=fake):
            g = wr.collect_gha(datetime(2026, 12, 19, tzinfo=timezone.utc))
        self.assertEqual(g["failures"], [{"workflow": "PR Checks", "count": 1, "sample_run_id": 2}])
        self.assertEqual((g["runs"], g["fixed_pr_failures"]), (1, 1))


class RedReasonFirstTest(unittest.TestCase):
    def test_card_value_is_the_red_reason(self):
        facts = {"flags": ["時刻ずれ: 22 本", *[f"繰り返しエラー: {i}" for i in range(6)], "テスト失敗: test_x.py"],
                 "commits": {"count": 1}, "activity": []}
        text = wr.slack_text(facts)
        head, rest = text.split("\n", 1)
        obs = rs.parse_message(f"{head}\n判定: 🔴 要対応\n{rest}")
        self.assertEqual([(o.color, o.line) for o in obs], [("red", "テスト失敗: test_x.py")])

    def test_grok_activity_line_is_not_the_reason(self):
        text = ("【ops】314 業務品質監査・週次\n判定: :red_circle: 要対応\nコミット1件／要確認2件\n"
                "・テスト失敗: test_x.py\n・時刻ずれ: 22 本\n\n・:red_circle: Grok app_dev 係: 今週は動いた跡なし")
        self.assertEqual([o.line for o in rs.parse_message(text)], ["テスト失敗: test_x.py"])
        own = "【ops】Grok の見張り\n判定: 🔴 要対応\n・🔴 Grok app_dev: 止まった"
        self.assertIn("Grok app_dev", rs.parse_message(own)[0].line)


class WorkflowPathsTest(unittest.TestCase):
    def test_trigger_paths_are_not_executions(self):
        """`paths:` に名前があるだけの scripts は依存不足にしない。実行する物は拾う（2026-12-28）"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / "scripts" / "uses_yaml.py").write_text("def f():\n    import yaml\n", encoding="utf-8")
            on = "on:\n  pull_request:\n    paths:\n      - scripts/uses_yaml.py\n      - 'scripts/uses_yaml.py'  # 本体\n"
            wf = root / ".github" / "workflows"
            (wf / "only_paths.yml").write_text(on + "steps:\n  - run: python -m unittest scripts/tests/test_x.py\n", encoding="utf-8")
            (wf / "runs.yml").write_text(on + "steps:\n  - run: python scripts/uses_yaml.py\n", encoding="utf-8")
            (wf / "runs_block.yml").write_text(on + "steps:\n  - run: |\n      python scripts/uses_yaml.py --x\n", encoding="utf-8")
            with mock.patch.object(wr, "REPO", root):
                self.assertEqual(wr.collect_workflow_deps(), ["runs.yml: pyyaml", "runs_block.yml: pyyaml"])


class WorkflowDepsReachTest(unittest.TestCase):
    """値だけを借りる scripts の関数の中の import は数えない（red-streaks の誤検知・2027-01-02 アイテム589）。"""

    def _deps(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            (root / ".github" / "workflows").mkdir(parents=True)
            for name, body in files.items():
                (root / "scripts" / name).write_text(body, encoding="utf-8")
            (root / ".github" / "workflows" / "w.yml").write_text(
                "steps:\n  - run: python scripts/entry.py\n", encoding="utf-8")
            with mock.patch.object(wr, "REPO", root):
                return wr.collect_workflow_deps()

    LIB = "import helper\nTEXT = '復旧'\n\ndef run():\n    import deep\n    return deep.go()\n"
    DEEP = "def go():\n    import yaml\n    return yaml\n"

    def test_constants_only_do_not_follow_lazy_imports(self):
        entry = "def f():\n    from lib import TEXT\n    return TEXT\n"
        got = self._deps({"entry.py": entry, "lib.py": self.LIB, "helper.py": "X = 1\n", "deep.py": self.DEEP})
        self.assertEqual(got, [])

    def test_borrowed_function_follows_lazy_imports(self):
        entry = "from lib import run\nrun()\n"
        got = self._deps({"entry.py": entry, "lib.py": self.LIB, "helper.py": "X = 1\n", "deep.py": self.DEEP})
        self.assertEqual(got, ["w.yml: pyyaml"])

    def test_constants_still_count_module_level_imports(self):
        entry = "from lib import TEXT\n"
        got = self._deps({"entry.py": entry, "lib.py": self.LIB, "helper.py": "import requests\n", "deep.py": self.DEEP})
        self.assertEqual(got, ["w.yml: requests"])

    def test_plain_module_import_follows_everything(self):
        entry = "import lib\nprint(lib.TEXT)\n"
        got = self._deps({"entry.py": entry, "lib.py": self.LIB, "helper.py": "X = 1\n", "deep.py": self.DEEP})
        self.assertEqual(got, ["w.yml: pyyaml"])

    def test_optional_import_after_try_is_not_counted(self):
        entry = "def f():\n    try:\n        import yaml\n    except ImportError:\n        return None\n"
        self.assertEqual(self._deps({"entry.py": entry}), [])

    def test_real_repo_red_streaks_is_not_missing_pyyaml(self):
        self.assertNotIn("red-streaks.yml: pyyaml", wr.collect_workflow_deps())


if __name__ == "__main__":
    unittest.main()
