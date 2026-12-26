"""jarvis_todoist_sb_propose.py のテスト（子プロセス・ネットワーク・画面なし）。

子スクリプト（Genspark・Todoist）は差し替え、状態ファイルは一時フォルダに置く。会議・名前はすべて架空。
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
import jarvis_meeting_minutes_curate as curate  # noqa: E402
import jarvis_todoist_sb_propose as m  # noqa: E402

SETTINGS = {m.FAMILY_TERMS_ENV: "子A|子B"}
LABELS = {"property_labels": {"SampleHouseII": {}, "物件B": {}}, "pm_labels": {"ExamplePM": {}}}
SIGNALS_YAML = """version: 1
self_signals:
  - pattern: タスクにして
    level: L1a
partner_signals:
  - pattern: 折り返し
    level: L3
weak_keywords:
  # 弱いヒント
  - 見積
meeting:
  action_section_headers:
    - 宿題
  mine_name_patterns:
    - 本人A
    - "Owner"
status_signals:
  partner_done:
    - 完了しました
"""
SUMMARY = """## 要点
- 来週の資料づくりをタスクにして
- 先方から折り返しの連絡が来る予定
- 見積の内容を確認する
- 天気の話をした

## Action Items
- **相手B**: 図面を送る — (期限: 金曜) [未着手]
- **OWNER さん**: ダッシュボードの表示を直す
- 担当なしの用件を片づける

## 次回
- 未定
"""
MEETING = {"id": "m1", "title": "架空の会議", "summary": SUMMARY, "project_url": "https://example.test/m1"}


def _proc(rc=0, out="", err=""):
    return mock.Mock(returncode=rc, stdout=out, stderr=err)


class Base(unittest.TestCase):
    def setUp(self):
        m._extra_terms.cache_clear()
        self.addCleanup(m._extra_terms.cache_clear)


class SettingTests(Base):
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

    def test_mine_names_yaml_then_owner_name(self):
        with mock.patch.object(m, "_setting", return_value="本人C"):
            self.assertEqual(m._mine_names({"meeting": {"mine_name_patterns": ["Owner"]}}), ["owner"])
            self.assertEqual(m._mine_names({}), ["本人c"])
        with mock.patch.object(m, "_setting", return_value=""):
            self.assertEqual(m._mine_names({}), [])

    def test_signals_without_pyyaml(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "signals.yaml"
            path.write_text(SIGNALS_YAML, encoding="utf-8")
            with mock.patch.object(m, "SIGNALS_PATH", path), mock.patch.dict(sys.modules, {"yaml": None}):
                got = m._load_yaml_signals()
        self.assertEqual([s["pattern"] for s in got["self_signals"]], ["タスクにして"])
        self.assertEqual([s["pattern"] for s in got["partner_signals"]], ["折り返し"])
        self.assertEqual(got["weak_keywords"], ["見積"])
        self.assertEqual(got["meeting"]["mine_name_patterns"], ["本人A", "Owner"])


class GuessLaneTests(Base):
    def _guess(self, text, settings, labels=None):
        m._extra_terms.cache_clear()
        with mock.patch.object(m, "_setting", side_effect=lambda k: settings.get(k, "")), \
                mock.patch.object(m, "_projects_doc", return_value=labels or {}):
            return m._guess_lane(text)

    def test_common_words(self):
        for text, lane in (
            ("懇親会の出欠", "kanji"),
            ("家族の予定", "kazoku"),
            ("戸建の資料", "kodate"),
            ("空室の件", "properties"),
            ("グルコンの案内", "kamiooya"),
            ("ダッシュボードの直し", "apps"),
            ("その他", "ai_raimo"),
        ):
            with self.subTest(text=text):
                self.assertEqual(self._guess(text, {}), lane)

    def test_names_come_from_settings(self):
        for text, lane in (("子Bの面談", "kazoku"), ("examplepm から連絡", "properties"), ("SampleHouse の件", "properties")):
            with self.subTest(text=text):
                self.assertEqual(self._guess(text, SETTINGS, LABELS), lane)
                self.assertEqual(self._guess(text, {}), "ai_raimo")

    def test_order_is_kept_and_terms_are_literal(self):
        self.assertEqual(self._guess("子Aと懇親会", SETTINGS, LABELS), "kanji")
        self.assertEqual(self._guess("物件Bのアプリ", SETTINGS, LABELS), "properties")
        self.assertEqual(self._guess("abc", {m.FAMILY_TERMS_ENV: "a.c"}), "ai_raimo")


class CommandTests(Base):
    """子スクリプトの呼び出しはすべて self.calls に控える。"""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state = self.tmp / "state" / "sb.json"
        signals = self.tmp / "signals.yaml"
        signals.write_text(SIGNALS_YAML, encoding="utf-8")
        self.calls: list[list[str]] = []
        self.replies = {
            "list": _proc(out=json.dumps({"notes": [{"id": "m1"}, {"id": "m2"}]})),
            "search": _proc(out=json.dumps({"notes": [{"id": "m1"}, {"id": "m2"}]})),
            "get": _proc(out=json.dumps(MEETING)),
            "create-task": _proc(out='log\n{"ok": true, "id": "t1"}\n'),
        }
        self.out, self.err = io.StringIO(), io.StringIO()

        def run(cmd, **_):
            self.assertEqual(cmd[0], "/fake/python")
            self.calls.append(cmd[2:])
            return self.replies[cmd[2]]

        for p in (
            mock.patch.object(m, "STATE_PATH", self.state),
            mock.patch.object(m, "SIGNALS_PATH", signals),
            mock.patch.object(m, "_projects_doc", return_value={}),
            mock.patch.object(m, "_setting", return_value=""),
            mock.patch.object(m, "_py", return_value="/fake/python"),
            mock.patch.object(m.subprocess, "run", side_effect=run),
            mock.patch.object(curate, "_prepared_path", side_effect=lambda mid: self.tmp / f"prepared-{mid}"),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def _saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def _created(self):
        return [c for c in self.calls if c[0] == "create-task"]

    def _opt(self, call, name):
        return call[call.index(name) + 1]

    def test_propose_puts_mine_first_and_creates_nothing(self):
        self.assertEqual(m.main([]), 0)
        got = [(c["n"], c["title"], c["level"], c["mine"]) for c in self._saved()["proposals"]]
        self.assertEqual(
            got,
            [
                (1, "- 来週の資料づくりをタスクにして", "L1a", True),
                (2, "ダッシュボードの表示を直す", "L2", True),
                (3, "図面を送る", "L2", False),
                (4, "担当なしの用件を片づける", "L2", False),
                (5, "- 先方から折り返しの連絡が来る予定", "L3", False),
                (6, "- 見積の内容を確認する", "L4", False),
            ],
        )
        self.assertIn("[2][apps][L2] ★自分 @OWNER さん ダッシュボードの表示を直す", self.out.getvalue())
        self.assertEqual([c[0] for c in self.calls], ["list", "get"])

    def test_keyword_searches_and_uses_first(self):
        self.assertEqual(m.main(["--keyword", "語"]), 0)
        self.assertEqual([c[0] for c in self.calls], ["search", "get"])
        self.assertEqual(self._opt(self.calls[1], "--task-id"), "m1")

    def test_mine_only_json_is_the_only_stdout(self):
        self.assertEqual(m.main(["--meeting-id", "m1", "--mine-only", "--json"]), 0)
        data = json.loads(self.out.getvalue())
        self.assertEqual(data["meeting"]["id"], "m1")
        self.assertEqual([(c["n"], c["mine"]) for c in data["candidates"]], [(1, True), (2, True)])

    def test_prepared_meeting_is_left_to_714(self):
        (self.tmp / "prepared-m1").write_text("{}")
        self.assertEqual(m.main(["--meeting-id", "m1", "--json"]), 0)
        self.assertEqual(json.loads(self.out.getvalue())["handoff"], "714_outbox")
        self.assertEqual(self.calls, [])
        self.assertFalse(self.state.exists())

    def test_fetch_failure_or_no_meeting_stops(self):
        self.replies["get"] = _proc(1, err="boom")
        with self.assertRaises(SystemExit):
            m.main(["--meeting-id", "m1"])
        self.replies["list"] = _proc(out='{"notes": []}')
        with self.assertRaises(SystemExit):
            m.main([])
        self.assertFalse(self.state.exists())

    def test_apply_creates_selected_only(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "2"]), 0)
        (call,) = self._created()
        self.assertEqual(self._opt(call, "--lane"), "apps")
        self.assertEqual(self._opt(call, "--title"), "[apps] ダッシュボードの表示を直す")
        self.assertEqual(self._opt(call, "--label"), "SecondBrain")
        self.assertEqual(self._saved()["created_ids"], ["t1"])

    def test_apply_all_mine_only(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "all", "--mine-only"]), 0)
        self.assertEqual(len(self._created()), 2)

    def test_dry_run_does_not_create(self):
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "all", "--dry-run"]), 0)
        self.assertEqual(self._created(), [])
        self.assertEqual(self._saved()["created_ids"], [])

    def test_create_failure_returns_1(self):
        self.replies["create-task"] = _proc(2, err="boom")
        m.main([])
        self.assertEqual(m.main(["--apply", "--select", "1"]), 1)
        self.assertIn("FAIL: boom", self.err.getvalue())
        self.assertEqual(self._saved()["created_ids"], [])

    def test_apply_without_proposal_or_valid_select_stops(self):
        with self.assertRaises(SystemExit):
            m.main(["--apply", "--select", "1"])
        m.main([])
        for argv in (["--apply"], ["--apply", "--select", "99"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                m.main(argv)
        self.assertEqual(self._created(), [])


if __name__ == "__main__":
    unittest.main()
