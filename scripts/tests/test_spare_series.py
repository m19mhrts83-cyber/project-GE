"""余り枠④⑤。架空の入力・通信とCLIはモック、更新・送信は行わない。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spare_series as ss
import spare_window as sw


class SeriesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.root = Path(self.tmp.name) / "state"
        self.root.mkdir()
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "launchd").mkdir()
        (self.repo / "scripts/a.py").write_text("# " + "/Users/" + "sample/run\nheadless=False\nload_dotenv()\n")
        (self.repo / "launchd/b.sh").write_text("#!/bin/sh\necho hello\n")
        self.files = ["scripts/a.py", "launchd/b.sh"]

    def test_handover_scoring_and_no_source_leak(self):
        items = ss.handover_items(self.repo, self.files)
        self.assertEqual(items[0]["id"], "scripts/a.py")
        self.assertGreater(items[0]["score"], items[1]["score"])
        self.assertNotIn("sample/run", json.dumps(items))
        self.assertIn("画面・ロック解除への依存", items[0]["reasons"])

    def test_tests_and_usage_reduce_score_and_symlinks_excluded(self):
        (self.repo / "scripts/README.md").write_text("usage")
        (self.repo / "scripts/out.py").symlink_to(self.repo / "scripts/a.py")
        files = self.files + ["scripts/README.md", "scripts/tests/test_a.py", "scripts/out.py"]
        items = ss.handover_items(self.repo, files)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["score"], 13)

    def test_closed_window_does_not_claim_then_resume_and_mark(self):
        with patch.object(ss, "tracked", return_value=self.files):
            r = ss.inspect("handover", self.repo, self.root, claim=True, window={"open": False})
            self.assertFalse(r["open"])
            self.assertIsNotNone(r["next"])
            self.assertFalse((self.root / "handover.json").exists())
            r = ss.inspect("handover", self.repo, self.root, claim=True, window={"open": True})
            first = r["next"]["id"]
            self.assertTrue(r["open"])
            (self.repo / first).write_text("# fixed\n")
            self.assertEqual(ss.inspect("handover", self.repo, self.root)["next"]["id"], first)
            with self.assertRaises(ValueError):
                ss.mark("handover", self.root, "wrong", "tested")
            ss.mark("handover", self.root, first, "PR and test evidence")
            self.assertNotEqual(ss.inspect("handover", self.repo, self.root)["next"]["id"], first)
            self.assertIn(first, sw.read_json(self.root / "handover.json", {})["completed"])

    def test_requirements_and_version_comparison(self):
        req = self.repo / "requirements.txt"
        req.write_text("requests>=2\n# ignored\nPyYAML\n-r other.txt\npackage[extra]>=1\n")
        names = ss.requirement_names(self.repo, ["requirements.txt"])
        self.assertIn("pyyaml", names)
        self.assertIn("package", names)
        self.assertNotIn("ignored", names)
        self.assertEqual(ss.version("v1.4.316\n"), "1.4.316")
        self.assertGreater(ss.version_key("1.10.0"), ss.version_key("1.9.99"))
        self.assertEqual(ss.version_key("3.14"), ss.version_key("3.14.0"))

    def test_read_only_tool_probe_with_release_links_and_failures(self):
        spec = {"name": "gh", "command": ["gh", "--version"], "kind": "github",
                "source": "https://api.github.com/repos/cli/cli/releases/latest",
                "release_notes": "https://github.com/cli/cli/releases"}
        with patch.object(ss.shutil, "which", return_value="/bin/tool"), \
             patch.object(ss, "run", return_value="gh version 1.9.0") as run, \
             patch.object(ss, "fetch", return_value='{"tag_name":"v1.10.0"}'):
            r = ss.inspect_tool(spec)
            self.assertEqual(r["status"], "newer_available")
            self.assertEqual(r["latest"], "1.10.0")
            run.assert_called_once_with(["gh", "--version"])
        with patch.object(ss.shutil, "which", return_value=None), patch.object(ss, "fetch") as fetch:
            self.assertEqual(ss.inspect_tool(spec)["status"], "not_installed")
            fetch.assert_not_called()
        with patch.object(ss.shutil, "which", return_value="/bin/tool"), \
             patch.object(ss, "run", side_effect=ValueError("sensitive stderr")):
            r = ss.inspect_tool(spec)
            self.assertEqual(r["status"], "unavailable")
            self.assertNotIn("sensitive", json.dumps(r))

    def test_other_tool_sources_and_prerelease_fail_closed(self):
        fixtures = [("python", "Python 3.14.1", "3.14.1"),
                    ("node", '[{"version":"v25.0.0-alpha.1"},{"version":"v24.1.0"}]', "24.1.0"),
                    ("npm", '{"version":"2.0.1"}', "2.0.1"),
                    ("pypi", '{"info":{"version":"2.0.1"}}', "2.0.1")]
        for kind, raw, latest in fixtures:
            spec = {"name": "test", "command": ["test", "--version"], "package": "test", "kind": kind,
                    "source": "https://example.invalid", "release_notes": "https://example.invalid"}
            with patch.object(ss.shutil, "which", return_value="/bin/test"), \
                 patch.object(ss, "run", return_value="1.0.0"), \
                 patch.object(ss.importlib.metadata, "version", return_value="1.0.0"), \
                 patch.object(ss, "fetch", return_value=raw):
                self.assertEqual(ss.inspect_tool(spec)["latest"], latest)
        with patch.object(ss.importlib.metadata, "version", return_value="1.0.0"), \
             patch.object(ss, "fetch", return_value='{"info":{"version":"2.0.0rc1"}}'):
            self.assertEqual(ss.inspect_tool(spec)["status"], "unavailable")

    def test_python_allows_requires_python(self):
        cases = [(">=3.10", (3, 9, 6), False), (">=3.10", (3, 14, 5), True), (">=3.9", (3, 9, 6), True),
                 (">=3.7,!=3.8.*", (3, 8, 1), False), (">=3.7,!=3.8.*", (3, 9, 0), True),
                 ("<3.10", (3, 9, 6), True), ("<3.10", (3, 10, 0), False), ("~=3.9", (3, 12, 0), True),
                 ("~=3.9.1", (3, 10, 0), False), ("==3.*", (3, 11, 0), True), (None, (3, 9, 6), True),
                 ("", (3, 9, 6), True), (">=3.9; extra", (3, 9, 6), True)]
        for spec, py, ok in cases:
            self.assertEqual(ss.python_allows(spec, py), ok, (spec, py))

    def test_pypi_latest_for_running_python(self):
        # pip 26.1+ は Python 3.10+。3.9 では 26.0.1 までしか入らない（2026-12 の precheck 'pip:pip:21.2.4->26.3.1'）
        raw = json.dumps({"info": {"version": "26.3.1"}, "releases": {
            "26.0.1": [{"requires_python": ">=3.9", "yanked": False}],
            "26.1": [{"requires_python": ">=3.10", "yanked": False}],
            "26.3.1": [{"requires_python": ">=3.10", "yanked": False}],
            "26.2b1": [{"requires_python": ">=3.9", "yanked": False}],
            "26.0.2": [{"requires_python": ">=3.9", "yanked": True}]}})
        spec = {"name": "pip:pip", "package": "pip", "kind": "pypi",
                "source": "https://example.invalid", "release_notes": "https://example.invalid"}
        for py, expected in [((3, 9, 6), "26.0.1"), ((3, 14, 5), None)]:
            with patch.object(ss.importlib.metadata, "version", return_value="21.2.4"), \
                 patch.object(ss, "fetch", return_value=raw), \
                 patch.object(ss.sys, "version_info", py):
                r = ss.inspect_tool(spec)
            self.assertEqual(r["id"], "pip:pip:21.2.4->26.3.1")
            self.assertEqual(r.get("latest_for_this_python"), expected)

    def test_done_tool_version_skipped_but_new_release_eligible(self):
        old = {"id": "gh:1.0.0->2.0.0"}
        new = {"id": "gh:1.0.0->2.0.1"}
        state = {"completed": {old["id"]: {"evidence": "read"}}}
        self.assertEqual(ss.select([old, new], state), new)
        self.assertIsNone(ss.select([old], state))

    def test_selection_lock_is_nonblocking(self):
        with ss.locked(self.root):
            with self.assertRaises(BlockingIOError):
                with ss.locked(self.root):
                    self.fail("second selector acquired lock")

    def test_corrupt_state_never_forgets_completed_work(self):
        path = self.root / "handover.json"
        for text in ("{broken", "[]", '{"completed":[]}'):
            path.write_text(text)
            with self.assertRaises(ValueError):
                ss.inspect("handover", self.repo, self.root)


if __name__ == "__main__":
    unittest.main()
