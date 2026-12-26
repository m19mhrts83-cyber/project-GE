"""jarvis_todoist_genmail_propose.py のテスト（子プロセス・ネットワーク・画面なし）。

子スクリプト（Todoist）は差し替え、入口 MD と状態ファイルは一時フォルダに置く。題・名前はすべて架空。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_genmail_propose as m  # noqa: E402

SETTINGS = {m.FAMILY_TERMS_ENV: "子A|子B"}
LABELS = {"property_labels": {"SampleHouseII": {}, "物件B": {}}, "pm_labels": {"ExamplePM": {}}}
INBOX = """# 入口

## 例: 見本
summary: 読まない

## 見積の返事
lane: apps
summary: 金曜までに返す
account: sub

## 共用部の修繕の相談
本文の1行目
本文の2行目
"""


def _proc(rc=0, out="", err=""):
    return mock.Mock(returncode=rc, stdout=out, stderr=err)


class SettingTests(unittest.TestCase):
    def test_no_personal_path_in_code(self):
        self.assertNotIn("/Users/", Path(m.__file__).read_text(encoding="utf-8"))

    def test_python_setting_then_default_then_running(self):
        with tempfile.TemporaryDirectory() as t:
            py = Path(t) / "python"
            py.write_text("")
            with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": str(py)}):
                self.assertEqual(m._py(), str(py))
            with mock.patch.object(m, "_setting", return_value=""), mock.patch.object(m, "DEFAULT_PY", py):
                self.assertEqual(m._py(), str(py))
        with mock.patch.object(m, "_setting", return_value="/nonexistent/python"):
            self.assertEqual(m._py(), sys.executable)

    def test_python_label_hides_home(self):
        with mock.patch.object(m, "_py", return_value=str(Path.home() / "venv" / "python")):
            self.assertEqual(m._py_label(), "~/venv/python")
        with mock.patch.object(m, "_py", return_value="/opt/python"):
            self.assertEqual(m._py_label(), "/opt/python")

    def test_yaml_missing_falls_back(self):
        with mock.patch.object(m, "YAML_PATH", Path("/nonexistent.yaml")):
            self.assertEqual(m._inbox_path(), m.INBOX_DEFAULT)
            self.assertEqual(m._account(), "admin")

    def test_yaml_inbox_relative_and_absolute(self):
        for value, want in (("a/b.md", m.REPO / "a" / "b.md"), ("/x/b.md", Path("/x/b.md"))):
            with self.subTest(value=value), mock.patch.object(m, "_yaml_setting", return_value=value):
                self.assertEqual(m._inbox_path(), want)


class GuessLaneTests(unittest.TestCase):
    def _guess(self, title, settings, labels=None):
        with mock.patch.object(m, "_setting", side_effect=lambda k: settings.get(k, "")), \
                mock.patch.object(m, "_yaml_doc", return_value=labels or {}):
            return m._guess_lane(title, "")

    def test_common_words(self):
        for title, lane in (
            ("懇親会の出欠", "kanji"),
            ("家族の予定", "kazoku"),
            ("戸建の資料", "kodate"),
            ("空室の件", "properties"),
            ("グルコンの案内", "kamiooya"),
            ("ダッシュボードの直し", "apps"),
            ("カードの更新", "ai_raimo"),
            ("その他", "ai_raimo"),
        ):
            with self.subTest(title=title):
                self.assertEqual(self._guess(title, {}), lane)

    def test_names_come_from_settings(self):
        for title, lane in (("子Bの面談", "kazoku"), ("examplepm から連絡", "properties"), ("SampleHouse の件", "properties")):
            with self.subTest(title=title):
                self.assertEqual(self._guess(title, SETTINGS, LABELS), lane)
                self.assertEqual(self._guess(title, {}), "ai_raimo")

    def test_order_is_kept_with_names(self):
        self.assertEqual(self._guess("子Aと懇親会", SETTINGS, LABELS), "kanji")
        self.assertEqual(self._guess("物件Bのアプリ", SETTINGS, LABELS), "properties")

    def test_terms_are_literal(self):
        self.assertEqual(self._guess("abc", {m.FAMILY_TERMS_ENV: "a.c"}), "ai_raimo")


class CommandTests(unittest.TestCase):
    """子スクリプトの呼び出しはすべて self.calls に控える。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state = self.tmp / "state" / "genmail.json"
        self.inbox = self.tmp / "inbox.md"
        self.inbox.write_text(INBOX, encoding="utf-8")
        self.calls: list[list[str]] = []
        self.proc = _proc(out='log\n{"ok": true, "id": "t1"}\n')
        self.out, self.err = io.StringIO(), io.StringIO()

        def run(cmd, **_):
            self.assertEqual(cmd[0], "/fake/python")
            self.assertEqual(cmd[2], "create-task")
            self.calls.append(cmd[3:])
            return self.proc

        for p in (
            mock.patch.object(m, "STATE_PATH", self.state),
            mock.patch.object(m, "EXAMPLE_PATH", self.tmp / "example.md"),
            mock.patch.object(m, "_inbox_path", return_value=self.inbox),
            mock.patch.object(m, "_setting", return_value=""),
            mock.patch.object(m, "_py", return_value="/fake/python"),
            mock.patch.object(m.subprocess, "run", side_effect=run),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def _saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def _opt(self, call, name):
        return call[call.index(name) + 1]

    def test_propose_reads_blocks_and_writes_nothing_to_todoist(self):
        self.assertEqual(m.main([]), 0)
        got = [(c["n"], c["title"], c["lane"], c["summary"], c["account"]) for c in self._saved()["proposals"]]
        self.assertEqual(
            got,
            [
                (1, "見積の返事", "apps", "金曜までに返す", "sub"),
                (2, "共用部の修繕の相談", "properties", "本文の1行目 本文の2行目", "admin"),
            ],
        )
        self.assertIn("#1 [apps] 見積の返事", self.out.getvalue())
        self.assertEqual(self.calls, [])

    def test_json_is_the_only_stdout(self):
        self.assertEqual(m.main(["--json"]), 0)
        data = json.loads(self.out.getvalue())
        self.assertEqual(data["inbox"], str(self.inbox))
        self.assertEqual(len(data["proposals"]), 2)

    def test_missing_inbox_returns_1_and_leaves_example(self):
        self.assertEqual(m.main(["--inbox", str(self.tmp / "none.md")]), 1)
        self.assertTrue((self.tmp / "example.md").is_file())
        self.assertFalse(self.state.exists())

    def test_apply_creates_selected_only_and_hides_it_next_time(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "1"]), 0)
        (call,) = self.calls
        self.assertEqual((self._opt(call, "--lane"), self._opt(call, "--title")), ("apps", "見積の返事"))
        self.assertIn("created id=t1 lane=apps", self.out.getvalue())
        m.main([])
        self.assertEqual([c["title"] for c in self._saved()["proposals"]], ["共用部の修繕の相談"])

    def test_apply_all_moves_properties_to_ai_raimo(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "all"]), 0)
        self.assertEqual([self._opt(c, "--lane") for c in self.calls], ["apps", "ai_raimo"])

    def test_dry_run_does_not_create(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "all", "--dry-run"]), 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._saved()["created_fingerprints"], [])

    def test_failure_returns_1_and_stays_in_proposals(self):
        self.proc = _proc(2, err="boom")
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "1"]), 1)
        self.assertIn("FAIL: boom", self.err.getvalue())
        self.assertEqual(self._saved()["created_fingerprints"], [])

    def test_apply_without_proposal_or_valid_select_stops(self):
        with self.assertRaises(SystemExit):
            m.main(["--apply", "--select", "1"])
        m.main([])
        for argv in (["--apply"], ["--apply", "--select", "9"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                m.main(argv)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
