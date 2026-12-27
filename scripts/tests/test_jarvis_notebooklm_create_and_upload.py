"""NotebookLM のノート作成＋一括アップロード: 設定・引数・ファイル集め・秘密の扱い（ネット・画面・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_notebooklm_create_and_upload as nlm  # noqa: E402

EXAMPLE = REPO / "config/jarvis_notebooklm_create_and_upload.example.env"
SOURCE = REPO / "scripts/jarvis_notebooklm_create_and_upload.py"


class Base(unittest.TestCase):
    """実物の .env.jarvis_private・環境変数・yaml を読ませない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg: dict = {}
        env = {k: v for k, v in os.environ.items() if not k.startswith("NOTEBOOKLM_") and k != "COMPANY_EMAIL"}
        self.start(mock.patch.dict(os.environ, env, clear=True))
        self.start(mock.patch.object(nlm, "personal_value", lambda key: os.environ.get(key, "")))
        self.start(mock.patch.object(nlm, "load_cfg", lambda: self.cfg))

    def start(self, patcher) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_folder(self, *names: str) -> Path:
        folder = self.tmp / "root" / "01_例"
        folder.mkdir(parents=True)
        for name in names:
            (folder / name).write_text("x", encoding="utf-8")
        return folder

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nlm.main()
        return code, out.getvalue(), err.getvalue()


class Settings(Base):
    def test_drive_root_order(self) -> None:
        self.cfg = {"drive_root": "~/from_yaml"}
        self.assertEqual(nlm.drive_root(), Path.home() / "from_yaml")
        os.environ["NOTEBOOKLM_DRIVE_ROOT"] = "~/from_env"
        self.assertEqual(nlm.drive_root(), Path.home() / "from_env")
        self.assertEqual(nlm.drive_root("/from/arg"), Path("/from/arg"))

    def test_drive_root_missing_is_explained(self) -> None:
        with self.assertRaisesRegex(nlm.SettingsError, "NOTEBOOKLM_DRIVE_ROOT"):
            nlm.drive_root()

    def test_profile_order(self) -> None:
        self.assertEqual(nlm.profile_dir(), nlm.PROFILE_STUDIO)
        self.cfg = {"profile_dir": "~/yaml_profile"}
        self.assertEqual(nlm.profile_dir(), Path.home() / "yaml_profile")
        os.environ["NOTEBOOKLM_STUDIO_PROFILE"] = "~/env_profile"
        self.assertEqual(nlm.profile_dir(), Path.home() / "env_profile")

    def test_missing_yaml_falls_back(self) -> None:
        with mock.patch.object(nlm, "load_cfg", side_effect=FileNotFoundError):
            self.assertEqual(nlm.profile_dir(), nlm.PROFILE_STUDIO)

    def test_debug_dir(self) -> None:
        self.assertEqual(nlm.debug_dir(), Path("/tmp/notebooklm_create_fail"))
        os.environ["NOTEBOOKLM_CREATE_DEBUG_DIR"] = "~/dbg"
        self.assertEqual(nlm.debug_dir(), Path.home() / "dbg")

    def test_creds(self) -> None:
        self.assertEqual(nlm.creds(), ("", ""))
        os.environ.update({"COMPANY_EMAIL": "company@example.com", "NOTEBOOKLM_PASSWORD": "dummy"})
        self.assertEqual(nlm.creds(), ("company@example.com", "dummy"))
        os.environ["NOTEBOOKLM_EMAIL"] = "you@example.com"
        self.assertEqual(nlm.creds()[0], "you@example.com")

    def test_example_lists_the_names_the_script_reads(self) -> None:
        used = set(re.findall(r'(?:setting|personal_value)\("([A-Z_]+)"', SOURCE.read_text(encoding="utf-8")))
        listed = set(re.findall(r"^# ([A-Z_]+)=", EXAMPLE.read_text(encoding="utf-8"), re.M))
        self.assertEqual(listed, used)

    def test_no_personal_values_in_source(self) -> None:
        text = SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text), [])


class DefaultsInRepo(unittest.TestCase):
    def test_yaml_still_has_the_defaults(self) -> None:
        # 設定を足さなくても今までの場所で動くための値
        cfg = nlm.load_cfg()
        self.assertTrue(cfg.get("drive_root"))
        self.assertEqual(Path(cfg["profile_dir"]).expanduser(), nlm.PROFILE_STUDIO)


class CollectFiles(Base):
    def test_default_is_sorted_md_only(self) -> None:
        self.make_folder("b.md", "a.md", "c.pdf")
        got = nlm.collect_files("01_例", root=str(self.tmp / "root"))
        self.assertEqual([Path(p).name for p in got], ["a.md", "b.md"])

    def test_named_files_keep_order(self) -> None:
        self.make_folder("a.md", "c.pdf")
        got = nlm.collect_files("01_例", ["c.pdf", "a.md"], str(self.tmp / "root"))
        self.assertEqual([Path(p).name for p in got], ["c.pdf", "a.md"])

    def test_missing_named_file_stops_before_browser(self) -> None:
        self.make_folder("a.md")
        with self.assertRaisesRegex(FileNotFoundError, "none.md"):
            nlm.collect_files("01_例", ["a.md", "none.md"], str(self.tmp / "root"))

    def test_missing_folder_does_not_print_root(self) -> None:
        with self.assertRaises(FileNotFoundError) as cm:
            nlm.collect_files("無い", root="/drive-you@example.com")
        self.assertNotIn("you@example.com", str(cm.exception))


class Main(Base):
    def test_dry_run_opens_no_browser_and_makes_no_profile(self) -> None:
        self.make_folder("a.md")
        os.environ["NOTEBOOKLM_STUDIO_PROFILE"] = str(self.tmp / "profile")
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            code, out, _ = self.run_main(
                "--folder", "01_例", "--title", "例", "--drive-root", str(self.tmp / "root"), "--dry-run")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"] and data["dry_run"])
        self.assertEqual((data["files"], data["title"], data["notebook_url"]), (["a.md"], "例", None))
        self.assertFalse((self.tmp / "profile").exists())

    def test_errors_return_1(self) -> None:
        code, out, err = self.run_main("--folder", "01_例", "--dry-run")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("NOTEBOOKLM_DRIVE_ROOT", err)
        self.make_folder()
        code, _, err = self.run_main("--folder", "01_例", "--drive-root", str(self.tmp / "root"), "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("*.md", err)

    def test_old_arguments_pass_through(self) -> None:
        with mock.patch.object(nlm, "create_and_upload", return_value={"ok": True}) as run:
            self.assertEqual(self.run_main("--folder", "F", "--title", "T", "--files", "a.md", "--headed")[0], 0)
        kw = run.call_args.kwargs
        self.assertEqual((kw["folder_name"], kw["title"], kw["files"], kw["display"], kw["dry_run"]),
                         ("F", "T", ["a.md"], "headed", False))

    def test_default_display_is_headless(self) -> None:
        with mock.patch.object(nlm, "create_and_upload", return_value={"ok": False}) as run:
            self.assertEqual(self.run_main("--folder", "F")[0], 1)
        self.assertEqual(run.call_args.kwargs["display"], "headless")


class Secrets(Base):
    def test_safe_url_drops_query(self) -> None:
        self.assertEqual(nlm.safe_url("https://a.example/x?Email=you@example.com#t"), "https://a.example/x")

    def test_fill_error_hides_value(self) -> None:
        loc = mock.Mock()
        loc.fill.side_effect = Exception('fill("dummy-secret")')
        try:
            nlm.fill_secret(loc, "dummy-secret", "パスワード")
        except RuntimeError:
            text = traceback.format_exc()
        else:
            self.fail("例外が出るはず")
        self.assertNotIn('fill("dummy', text)
        self.assertIn("パスワード欄", text)

    def test_expired_login_does_not_type_and_hides_query(self) -> None:
        page = mock.MagicMock()
        page.url = ("https://accounts.google.com/v3/signin/identifier"
                    "?continue=https%3A%2F%2Fnotebooklm.google.com%2F&Email=you@example.com")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            nlm.login_if_needed(page, "you@example.com", "dummy-secret")
        page.locator.assert_not_called()
        self.assertNotIn("you@example.com", err.getvalue())


if __name__ == "__main__":
    unittest.main()
