"""jarvis_raimo_pamphlet_fill.py のテスト（playwright・ネット・ログインなし）。

画面は偽の page に差し替える。原稿は config/raimo_pamphlet_example の架空の見本だけを使う。
実際のライモの画面で欄やボタンが見つかるかは、ここでは確かめられない。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_raimo_pamphlet_fill as m  # noqa: E402

EXAMPLE = SCRIPTS.parent / "config/raimo_pamphlet_example"


class FakePage:
    """evaluate に渡った値を記録する。missing に入れた文字のボタン・欄は「見つからない」にする。"""

    url = "https://example.invalid/workflow"

    def __init__(self, missing=(), paste="ok:1"):
        self.missing, self.paste = set(missing), paste
        self.clicks, self.pastes, self.shots, self.filled = [], [], [], None

    def wait_for_timeout(self, ms):
        pass

    def screenshot(self, path, full_page):
        self.shots.append(Path(path).name)

    def evaluate(self, js, arg):
        if js.startswith("(mapping)"):
            self.filled = arg
            return {k: "not-found" if k in self.missing else f"ok:{len(v)}" for k, v in arg.items()}
        if js.startswith("(text)"):
            self.pastes.append(arg)
            return self.paste
        self.clicks.append(arg)
        return "not-found" if arg in self.missing else "clicked"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def copy_example(self) -> Path:
        return Path(shutil.copytree(EXAMPLE, self.tmp / "content"))


class ContentTests(Base):
    def test_example_is_complete(self):
        fields, answers = m.load_content(EXAMPLE)
        self.assertEqual(tuple(fields), m.STEP1_LABELS)
        self.assertEqual(len(answers), 4)

    def test_missing_empty_and_broken_files_stop(self):
        def rewrite(name, text):
            return lambda d: (d / name).write_text(text, encoding="utf-8")

        cases = {
            "Step3_回答.md": lambda d: (d / "Step3_回答.md").unlink(),
            "Step2_回答.md": rewrite("Step2_回答.md", " \n"),
            "JSON": rewrite(m.FIELDS_FILE, "{"),
            "形": rewrite(m.FIELDS_FILE, "[]"),
            "ページ数": rewrite(m.FIELDS_FILE, json.dumps({"ページ数": 1})),
        }
        for expected, break_it in cases.items():
            with self.subTest(expected):
                d = self.copy_example()
                break_it(d)
                with self.assertRaisesRegex(m.ConfigError, expected):
                    m.load_content(d)
                shutil.rmtree(d)

    def test_unknown_label_stops(self):
        d = self.copy_example()
        fields = json.loads((d / m.FIELDS_FILE).read_text(encoding="utf-8"))
        (d / m.FIELDS_FILE).write_text(json.dumps({**fields, "知らない欄": "x"}), encoding="utf-8")
        with self.assertRaisesRegex(m.ConfigError, "知らない欄"):
            m.load_content(d)

    def test_folder_priority(self):
        with mock.patch.object(m, "personal_value", return_value=""):
            with mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": ""}):
                self.assertEqual(m.content_dir(), m.REPO_ROOT / ".jarvis_state/raimo_pamphlet")
            with mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": "/s"}):
                self.assertEqual(m.content_dir(), Path("/s/raimo_pamphlet"))
        with mock.patch.object(m, "personal_value", return_value="/env"):
            self.assertEqual(m.content_dir(), Path("/env"))
            self.assertEqual(m.content_dir("/arg"), Path("/arg"))


class StepTests(Base):
    def run_steps(self, page, complete=False):
        fields, answers = m.load_content(EXAMPLE)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = m.run_steps(page, fields, answers, self.tmp, complete)
        return code, buf.getvalue(), fields, answers

    def test_fills_in_order_and_stops_before_complete(self):
        page = FakePage()
        code, out, fields, answers = self.run_steps(page)
        self.assertEqual(code, 0)
        self.assertEqual(page.filled, fields)
        self.assertEqual(page.pastes, answers)
        nxt = "次のステップへ"
        self.assertEqual(
            page.clicks, ["基本情報", nxt, "参考資料", nxt, "ページ構成", nxt, "レイアウト作成"]
        )
        self.assertEqual(
            page.shots,
            ["10_open.png", "11_step1_filled.png", "12_step2.png",
             "13_step2_filled.png", "14_step3_filled.png", "15_step4_filled.png"],
        )
        self.assertIn("STOPPED_BEFORE_COMPLETE", out)
        self.assertNotIn("サンプルハイツ", out)

    def test_complete_clicks_only_when_asked(self):
        page = FakePage()
        code, out, *_ = self.run_steps(page, complete=True)
        self.assertEqual((code, page.clicks[-1]), (0, "ワークフローを完了"))
        self.assertIn("\nCOMPLETED", out)

    def test_any_failure_blocks_complete(self):
        for page in (
            FakePage(missing=["参考情報"]),
            FakePage(missing=["次のステップへ"]),
            FakePage(paste="no-textarea"),
        ):
            with self.subTest(missing=page.missing, paste=page.paste):
                code, out, *_ = self.run_steps(page, complete=True)
                self.assertEqual(code, 1)
                self.assertNotIn("ワークフローを完了", page.clicks)
                self.assertIn("STOPPED_WITH_PROBLEMS", out)

    def test_missing_complete_button_is_not_success(self):
        code, out, *_ = self.run_steps(FakePage(missing=["ワークフローを完了"]), complete=True)
        self.assertEqual(code, 1)
        self.assertNotIn("\nCOMPLETED", out)


class MainTests(Base):
    def call(self, *argv, values=None, playwright=None):
        out, err = io.StringIO(), io.StringIO()
        # playwright=None の時は import すると ImportError になる＝画面を開いていない証拠
        mods = {"playwright": playwright and types.ModuleType("playwright"), "playwright.sync_api": playwright}
        with mock.patch.object(m, "personal_value", lambda k: (values or {}).get(k, "")), mock.patch.dict(
            sys.modules, mods
        ), redirect_stdout(out), redirect_stderr(err):
            code = m.main([*argv, "--out", str(self.tmp / "out")])
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_needs_no_login_or_browser(self):
        code, out, _ = self.call("--dry-run", "--content-dir", str(EXAMPLE))
        self.assertEqual(code, 0)
        self.assertNotIn("サンプルハイツ", out)
        self.assertFalse((self.tmp / "out").exists())

    def test_missing_content_or_login_is_code_2(self):
        self.assertEqual(self.call("--content-dir", str(self.tmp / "none"))[0], 2)
        code, _, err = self.call("--content-dir", str(EXAMPLE))
        self.assertEqual(code, 2)
        self.assertIn("RAIMO_PORTAL_EMAIL", err)

    def test_main_passes_login_and_hides_it(self):
        fake = types.ModuleType("playwright.sync_api")
        fake.sync_playwright = mock.MagicMock()
        page = FakePage()
        login = {"RAIMO_PORTAL_EMAIL": "dummy-user", "RAIMO_PORTAL_PASSWORD": "dummy-secret"}
        with mock.patch.object(m, "login") as do_login, mock.patch.object(
            m, "open_studio_workflow", return_value=page
        ):
            code, out, err = self.call("--content-dir", str(EXAMPLE), values=login, playwright=fake)
        self.assertEqual(code, 0)
        self.assertEqual(do_login.call_args.args[1:], ("dummy-user", "dummy-secret"))
        self.assertNotIn("dummy-", out + err)
        self.assertNotIn("ワークフローを完了", page.clicks)


if __name__ == "__main__":
    unittest.main()
