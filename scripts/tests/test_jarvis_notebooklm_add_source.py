"""NotebookLM の既存ノートへのソース追加: 引数・設定・ボタン選び・失敗時の扱い（ネット・画面・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import contextlib
import io
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_notebooklm_add_source as nlm  # noqa: E402

EXAMPLE = REPO / "config/jarvis_notebooklm_add_source.example.env"
SOURCE = REPO / "scripts/jarvis_notebooklm_add_source.py"
URL = "https://notebooklm.google.com/notebook/example"
LOGIN_URL = "https://accounts.google.com/v3/signin/identifier?continue=https%3A%2F%2Fnotebooklm.google.com%2F&Email=you@example.com"
ADD = nlm.ADD_SRC_SELECTORS[0]
UPLOAD = nlm.UPLOAD_SELECTORS[0]


class FakeLocator:
    def __init__(self, page: "FakePage", sel: str) -> None:
        self.page, self.sel, self.first = page, sel, self

    def count(self) -> int:
        return int(self.sel in self.page.visible or self.sel in self.page.hidden)

    def is_visible(self) -> bool:
        return self.sel in self.page.visible

    def click(self, timeout: int = 0) -> None:
        if self.sel in self.page.broken:
            raise RuntimeError("click failed")
        self.page.clicked.append(self.sel)


class FakePage:
    """使う分だけの Playwright の Page。visible のセレクタだけが画面にある。"""

    def __init__(self, visible=(), hidden=(), broken=(), body="", url=URL, chooser=True, file_input=True, ingest=True):
        self.visible, self.hidden, self.broken = set(visible), set(hidden), set(broken)
        self.body, self.url = body, url
        self.chooser, self.file_input, self.ingest = chooser, file_input, ingest
        self.clicked: list[str] = []
        self.uploaded: list[tuple[str, str]] = []

    def goto(self, url: str, **_kw) -> None:
        self.opened = url

    def wait_for_timeout(self, _ms: int) -> None:
        pass

    def inner_text(self, _sel: str) -> str:
        return self.body

    def locator(self, sel: str) -> FakeLocator:
        return FakeLocator(self, sel)

    def _receive(self, how: str, path: str) -> None:
        self.uploaded.append((how, path))
        if self.ingest:
            self.body += Path(path).name

    @contextlib.contextmanager
    def expect_file_chooser(self, timeout: int = 0):
        yield types.SimpleNamespace(value=types.SimpleNamespace(set_files=lambda p: self._receive("chooser", p)))
        if not self.chooser:
            raise TimeoutError("no chooser")

    def set_input_files(self, _sel: str, path: str, timeout: int = 0) -> None:
        if not self.file_input:
            raise RuntimeError("no input")
        self._receive("input", path)

    def screenshot(self, **_kw) -> bytes:
        return b"png"

    def content(self) -> str:
        return "<html></html>"

    def eval_on_selector_all(self, _sel: str, _js: str) -> list[str]:
        return ["ボタン :: 例"]


class FakePlaywright:
    """sync_playwright の代わり。起動の引数と、閉じたかを残す。"""

    def __init__(self, page: FakePage) -> None:
        self.page, self.launch, self.closed = page, None, False
        self.pages = [page]
        self.chromium = types.SimpleNamespace(launch_persistent_context=self._open)

    def _open(self, **kw):
        self.launch = kw
        return self

    def close(self) -> None:
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_a) -> None:
        pass

    def modules(self) -> dict:
        api = types.ModuleType("playwright.sync_api")
        api.sync_playwright = lambda: self
        pkg = types.ModuleType("playwright")
        pkg.sync_api = api
        return {"playwright": pkg, "playwright.sync_api": api}


class Base(unittest.TestCase):
    """実物の .env.jarvis_private・環境変数・yaml を読ませない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg: dict = {}
        env = {k: v for k, v in os.environ.items() if not k.startswith("NOTEBOOKLM_")}
        self.start(mock.patch.dict(os.environ, env, clear=True))
        self.start(mock.patch.object(nlm, "personal_value", lambda key: os.environ.get(key, "")))
        self.start(mock.patch.object(nlm, "load_cfg", lambda: self.cfg))
        self.src = self.tmp / "07_例.md"
        self.src.write_text("x", encoding="utf-8")
        self.profile = self.tmp / "profile"
        self.profile.mkdir()
        self.debug = self.tmp / "debug"

    def start(self, patcher) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, page: FakePage | None, *extra: str, file: str | None = None, profile: str | None = None):
        """page が None なら、ブラウザを開こうとした時点で ImportError になる。"""
        self.pw = FakePlaywright(page) if page else None
        modules = self.pw.modules() if self.pw else {"playwright": None, "playwright.sync_api": None}
        out, err = io.StringIO(), io.StringIO()
        argv = ["--notebook-url", URL, "--file", file or str(self.src),
                "--profile-dir", profile or str(self.profile), "--debug-dir", str(self.debug), *extra]
        with mock.patch.dict(sys.modules, modules), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nlm.main(argv)
        return code, out.getvalue(), err.getvalue()


class Settings(Base):
    def test_profile_order(self) -> None:
        self.assertEqual(nlm.profile_dir(), nlm.PROFILE_STUDIO)
        self.cfg = {"profile_dir": "~/yaml_profile"}
        self.assertEqual(nlm.profile_dir(), Path.home() / "yaml_profile")
        os.environ["NOTEBOOKLM_STUDIO_PROFILE"] = "~/env_profile"
        self.assertEqual(nlm.profile_dir(), Path.home() / "env_profile")
        self.assertEqual(nlm.profile_dir("~/arg_profile"), Path.home() / "arg_profile")

    def test_blank_and_missing_yaml_fall_back(self) -> None:
        os.environ["NOTEBOOKLM_STUDIO_PROFILE"] = "  "
        with mock.patch.object(nlm, "load_cfg", side_effect=FileNotFoundError):
            self.assertEqual(nlm.profile_dir(" "), nlm.PROFILE_STUDIO)

    def test_debug_dir_order(self) -> None:
        self.assertEqual(nlm.debug_dir(), Path("/tmp/notebooklm_add_source"))
        os.environ["NOTEBOOKLM_ADD_SOURCE_DEBUG_DIR"] = "~/dbg"
        self.assertEqual(nlm.debug_dir(), Path.home() / "dbg")
        self.assertEqual(nlm.debug_dir("/from/arg"), Path("/from/arg"))

    def test_example_lists_the_names_the_script_reads(self) -> None:
        used = set(re.findall(r'setting\("([A-Z_]+)"', SOURCE.read_text(encoding="utf-8")))
        listed = set(re.findall(r"^# ([A-Z_]+)=", EXAMPLE.read_text(encoding="utf-8"), re.M))
        self.assertEqual(listed, used | {"NOTEBOOKLM_BROWSER_DISPLAY"})

    def test_no_personal_values_in_source(self) -> None:
        text = SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text), [])


class DefaultsInRepo(unittest.TestCase):
    def test_yaml_profile_is_the_old_hardcoded_path(self) -> None:
        old = Path.home() / "Library/Application Support/notebooklm-studio/chrome_profile"
        self.assertEqual(nlm.PROFILE_STUDIO, old)
        self.assertEqual(Path(nlm.load_cfg()["profile_dir"]).expanduser(), old)


class Arguments(Base):
    def test_required(self) -> None:
        for argv in ([], ["--notebook-url", URL], ["--file", "a.md"]):
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
                nlm.main(argv)
            self.assertEqual(cm.exception.code, 2)

    def test_old_call_still_parses(self) -> None:
        # friday_family_meeting_weekly.py の呼び方
        args = nlm.build_parser().parse_args(["--notebook-url", URL, "--file", "a.md"])
        self.assertEqual((args.dry_run, args.profile_dir, args.debug_dir), (False, None, None))
        self.assertEqual(nlm.resolve_display(args), "headless")

    def test_missing_file_or_profile_returns_2_without_browser(self) -> None:
        code, _, err = self.run_main(None, file=str(self.tmp / "none.md"))
        self.assertEqual(code, 2)
        self.assertIn("file not found", err)
        code, _, err = self.run_main(None, profile=str(self.tmp / "none"))
        self.assertEqual(code, 2)
        self.assertIn("studio profile なし", err)
        self.assertFalse((self.tmp / "none").exists())


class ClickFirst(unittest.TestCase):
    def test_takes_first_visible_and_skips_hidden_and_broken(self) -> None:
        page = FakePage(visible={"b", "c", "d"}, hidden={"a"}, broken={"b"})
        self.assertTrue(nlm.click_first(page, ("none", "a", "b", "c", "d")))
        self.assertEqual(page.clicked, ["c"])

    def test_nothing_visible(self) -> None:
        self.assertFalse(nlm.click_first(FakePage(hidden={"a"}), ("a",)))

    def test_japanese_and_english_labels_are_covered(self) -> None:
        for sels, words in ((nlm.ADD_SRC_SELECTORS, ("ソースを追加", "Add source")),
                            (nlm.UPLOAD_SELECTORS, ("ファイルをアップロード", "Upload files"))):
            for word in words:
                for form in (f"button:has-text('{word}')", f"[aria-label*='{word}']"):
                    self.assertIn(form, sels)


class NeedsLogin(unittest.TestCase):
    def test_looks_at_host_only(self) -> None:
        self.assertTrue(nlm.needs_login(LOGIN_URL))
        self.assertFalse(nlm.needs_login(URL))
        self.assertFalse(nlm.needs_login(URL + "?from=accounts.google.com"))


class Flow(Base):
    def test_upload_by_chooser(self) -> None:
        page = FakePage(visible={ADD, UPLOAD})
        code, out, _ = self.run_main(page)
        self.assertEqual(code, 0)
        self.assertEqual((page.opened, page.clicked), (URL, [ADD, UPLOAD]))
        self.assertEqual(page.uploaded, [("chooser", str(self.src))])
        self.assertIn("登録確認OK", out)
        self.assertTrue(self.pw.closed)
        self.assertEqual((self.pw.launch["user_data_dir"], self.pw.launch["headless"], self.pw.launch["channel"]),
                         (str(self.profile), True, "chrome"))

    def test_headed_only_when_asked(self) -> None:
        self.run_main(FakePage(visible={ADD, UPLOAD}), "--headed")
        self.assertFalse(self.pw.launch["headless"])

    def test_already_registered_does_nothing(self) -> None:
        page = FakePage(visible={ADD, UPLOAD}, body=f"ソース {self.src.name}")
        self.assertEqual(self.run_main(page)[0], 0)
        self.assertEqual((page.clicked, page.uploaded), ([], []))

    def test_dry_run_does_not_upload(self) -> None:
        page = FakePage(visible={ADD, UPLOAD})
        self.assertEqual(self.run_main(page, "--dry-run")[0], 0)
        self.assertEqual((page.clicked, page.uploaded), ([ADD], []))
        self.assertTrue((self.debug / "dry_run_modal.png").is_file())

    def test_falls_back_to_file_input(self) -> None:
        for page in (FakePage(visible={ADD}), FakePage(visible={ADD, UPLOAD}, chooser=False)):
            self.assertEqual(self.run_main(page)[0], 0)
            self.assertEqual(page.uploaded, [("input", str(self.src))])

    def test_failures_return_1_and_leave_a_dump(self) -> None:
        cases = {
            "no_add_source_button": FakePage(),
            "no_file_input": FakePage(visible={ADD}, file_input=False),
            "ingest_timeout": FakePage(visible={ADD, UPLOAD}, ingest=False),
        }
        for tag, page in cases.items():
            with self.subTest(tag):
                self.assertEqual(self.run_main(page)[0], 1)
                for ext in ("png", "html", "buttons.txt"):
                    self.assertTrue((self.debug / f"{tag}.{ext}").is_file())
                self.assertTrue(self.pw.closed)

    def test_expired_login_is_explained_without_url_or_dump(self) -> None:
        code, out, err = self.run_main(FakePage(url=LOGIN_URL))
        self.assertEqual(code, 1)
        self.assertIn("--profile studio --headed", err)
        self.assertNotIn("you@example.com", out + err)
        self.assertFalse(self.debug.exists())

    def test_browser_is_closed_on_exception(self) -> None:
        page = FakePage()
        page.goto = mock.Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.run_main(page)
        self.assertTrue(self.pw.closed)

    def test_dump_failure_does_not_hide_the_result(self) -> None:
        page = FakePage()
        page.screenshot = page.content = page.eval_on_selector_all = mock.Mock(side_effect=RuntimeError)
        self.assertEqual(self.run_main(page)[0], 1)


if __name__ == "__main__":
    unittest.main()
