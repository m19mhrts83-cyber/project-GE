"""714 議事録整理（jarvis_meeting_minutes_curate.py）の設定・提案のテスト。

通信・ブラウザ・本物の state／非公開設定を使わない（子スクリプト・Notion は差し替え）。
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_meeting_minutes_curate as curate  # noqa: E402

SCRIPT = Path(curate.__file__)


class PythonPathTests(unittest.TestCase):
    def test_explicit_env_wins(self):
        env = {"MEETING_MINUTES_PYTHON": "/opt/py/bin/python", "JARVIS_PYTHON_MAC": "/x/python"}
        self.assertEqual(curate.default_python(env, Path("/nohome")), Path("/opt/py/bin/python"))

    def test_shared_mac_python_next(self):
        env = {"JARVIS_PYTHON_MAC": "/x/python"}
        self.assertEqual(curate.default_python(env, Path("/nohome")), Path("/x/python"))

    def test_legacy_selenium_env_when_present(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            py = home / "selenium_env" / "venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text("")
            self.assertEqual(curate.default_python({}, home), py)

    def test_falls_back_to_running_python(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(curate.default_python({}, Path(td)), Path(sys.executable))


class ObsidianPathTests(unittest.TestCase):
    def test_default_is_legacy_place_under_home(self):
        home = Path("/home/someone")
        self.assertEqual(
            curate.default_obsidian_index({}, home),
            home / "Documents" / "500_Obsidian_r1" / "03_Literature Note(まとめノート)" / "録音メモ",
        )

    def test_vault_env(self):
        self.assertEqual(
            curate.default_obsidian_index({"JARVIS_OBSIDIAN_VAULT": "/v"}, Path("/h")),
            Path("/v") / curate.INDEX_REL,
        )

    def test_explicit_index_env(self):
        env = {"MEETING_MINUTES_OBSIDIAN_INDEX": "/idx", "JARVIS_OBSIDIAN_VAULT": "/v"}
        self.assertEqual(curate.default_obsidian_index(env, Path("/h")), Path("/idx"))

    def test_notion_yaml_env(self):
        self.assertEqual(curate.default_notion_yaml({"MEETING_MINUTES_NOTION_YAML": "/c.yaml"}), Path("/c.yaml"))
        self.assertEqual(curate.default_notion_yaml({}), curate.REPO / "config" / "notion_phone_meeting.yaml")


class PatternTests(unittest.TestCase):
    def test_base_terms_only(self):
        fam = curate.build_pattern(curate.FAMILY_BASE, "X", {})
        self.assertTrue(fam.search("週末の家族会議"))
        self.assertTrue(fam.search("Family-Meeting notes"))
        self.assertFalse(fam.search("子A の話"))
        partner = curate.build_pattern(curate.PARTNER_BASE, "X", {})
        self.assertTrue(partner.search("融資の相談"))
        self.assertFalse(partner.search("管理会社A"))

    def test_extra_terms_are_literal(self):
        env = {"X": "子A|子B, 物件(仮)、a.b"}
        pat = curate.build_pattern(curate.FAMILY_BASE, "X", env)
        for s in ("子A", "子B", "物件(仮)", "a.b"):
            self.assertTrue(pat.search(s), s)
        self.assertFalse(pat.search("axb"))  # . は文字どおり
        self.assertTrue(curate.has_extra_terms("X", env))
        self.assertFalse(curate.has_extra_terms("X", {"X": " | "}))


class SourceHygieneTests(unittest.TestCase):
    def test_no_home_absolute_path_or_private_terms(self):
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertNotRegex(src, r"/Users/[A-Za-z0-9_]+")
        # 正規表現の定数は一般の語だけ（設定の語はコードに書かない）
        for base in (curate.FAMILY_BASE, curate.PARTNER_BASE):
            for term in base:
                self.assertRegex(term, r"^[\w\s\[\]\\?_-]+$")


def _note(mid, title):
    return {"id": mid, "title": title, "created_at": f"2026-12-0{mid[-1]}"}


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.state = Path(self.td.name) / "state.json"
        fam = curate.build_pattern(curate.FAMILY_BASE, "F", {"F": "子A"})
        partner = curate.build_pattern(curate.PARTNER_BASE, "P", {"P": "管理会社A"})
        self.patches = [
            patch.object(curate, "STATE_PATH", self.state),
            patch.object(curate, "FAMILY_RE", fam),
            patch.object(curate, "PARTNER_RE", partner),
            patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": ""}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.td.cleanup()

    def _scan(self, notes, summaries, has_terms=True):
        with patch.object(curate, "_list_meetings", return_value=notes), \
             patch.object(curate, "_get_summary", side_effect=lambda mid: summaries.get(mid, {})), \
             patch.object(curate, "has_extra_terms", return_value=has_terms):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = curate.cmd_scan(argparse.Namespace(page_size=5, mark_prompted=True))
        return rc, out.getvalue(), err.getvalue()

    def test_scores_excludes_and_sorts(self):
        notes = [_note("m1", "雑談"), _note("m2", "子A の進路"), _note("m3", "管理会社A 打合せ"), _note("m4", "短い")]
        summaries = {
            "m1": {"summary": "x" * 100},
            "m2": {"summary": "## Action Items\n" + "y" * 100},
            "m3": {"summary": "## Action Items\n修繕の宿題" + "z" * 100},
            "m4": {"summary": "ok"},
        }
        rc, out, _ = self._scan(notes, summaries)
        self.assertEqual(rc, 0)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        ids = [p["meeting_id"] for p in state["proposals"]]
        self.assertEqual(ids, ["m3", "m1"])  # 家族（設定の語）と短すぎは外れ、点数順
        self.assertEqual(state["proposals"][0]["score"], 6)
        self.assertTrue(state["last_prompted_at"])
        self.assertIn("[1] score=6", out)
        self.assertNotIn("子A", out)

    def test_saved_meeting_skipped(self):
        self.state.write_text(json.dumps({"proposals": [], "saved": {"m1": {}}}), encoding="utf-8")
        rc, out, _ = self._scan([_note("m1", "管理会社A")], {"m1": {"summary": "x" * 100}})
        self.assertEqual(rc, 0)
        self.assertIn("新規候補なし", out)

    def test_warns_when_family_terms_unset(self):
        _, _, err = self._scan([], {}, has_terms=False)
        self.assertIn("MEETING_MINUTES_FAMILY_TERMS 未設定", err)

    def test_disabled_env_stops(self):
        with patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": "1"}), \
             patch.object(curate, "_list_meetings") as lm:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(curate.cmd_scan(argparse.Namespace(page_size=5, mark_prompted=False)), 0)
            lm.assert_not_called()


class ListMeetingsTests(unittest.TestCase):
    def test_uses_configured_python_and_paginates(self):
        pages = [
            {"notes": [{"id": "a"}], "has_more": True, "continuation_token": "t1"},
            {"notes": [{"id": "b"}], "has_more": False},
        ]
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout=json.dumps(pages[len(calls) - 1]))

        with patch.object(curate, "PY", Path("/fake/python")), \
             patch.object(curate.subprocess, "run", side_effect=fake_run):
            notes = curate._list_meetings(page_size=3)
        self.assertEqual([n["id"] for n in notes], ["a", "b"])
        self.assertEqual(calls[0][0], "/fake/python")
        self.assertIn("--continuation-token", calls[1])


class SecretTests(unittest.TestCase):
    def test_missing_token_names_key_only(self):
        with patch.dict("os.environ", {"MY_TOKEN": "", "NOTION_API_TOKEN": ""}):
            with self.assertRaises(SystemExit) as cm:
                curate._notion_token({"token_env": "MY_TOKEN"})
        self.assertIn("MY_TOKEN", str(cm.exception))

    def test_token_value_not_in_error(self):
        secret = "secret-value-should-not-appear"

        class Boom(curate.urllib.error.HTTPError):
            def __init__(self):
                super().__init__("u", 401, "x", {}, io.BytesIO(b'{"message":"unauthorized"}'))

        with patch.object(curate.urllib.request, "urlopen", side_effect=Boom()):
            with self.assertRaises(SystemExit) as cm:
                curate._notion_req("GET", "/x", None, secret)
        self.assertNotIn(secret, str(cm.exception))


class ApplyDryRunTests(unittest.TestCase):
    def test_dry_run_writes_nothing_external(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            state_path.write_text(json.dumps({"proposals": [
                {"meeting_id": "m1", "title": "Synthetic", "created": "2026-12-01"}], "saved": {}}),
                encoding="utf-8")
            art = {"meeting_id": "m1", "body": "# t\nbody", "candidates": []}
            with patch.object(curate, "STATE_PATH", state_path), \
                 patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": ""}), \
                 patch.object(curate.mt, "load_json", return_value=art), \
                 patch.object(curate.mt, "prepared", return_value=art), \
                 patch.object(curate, "_create_notion_page") as create, \
                 patch.object(curate, "_append_obsidian_index") as idx, \
                 patch.object(curate.mt, "enqueue") as enq:
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = curate.cmd_apply(argparse.Namespace(
                        select="", ids=["m1"], dry_run=True, no_voice_fix=True, state_dir=Path(td),
                        places=Path(td) / "none.json", reader=lambda *a: {"results": []}))
            self.assertEqual(rc, 0)
            create.assert_not_called(); idx.assert_not_called(); enq.assert_not_called()
            self.assertIn("DRY-RUN would create: t\n", out.getvalue())


class ObsidianIndexTests(unittest.TestCase):
    def test_appends_under_configured_index(self):
        with tempfile.TemporaryDirectory() as td:
            idx = Path(td) / "idx"
            with patch.object(curate, "OBSIDIAN_INDEX", idx):
                path = curate._append_obsidian_index("line-1")
                curate._append_obsidian_index("line-2")
            text = path.read_text(encoding="utf-8")
            self.assertTrue(path.is_relative_to(idx))
            self.assertTrue(text.startswith("# 録音メモ索引追記"))
            self.assertEqual(len(re.findall(r"^- line-", text, re.M)), 2)


if __name__ == "__main__":
    unittest.main()
