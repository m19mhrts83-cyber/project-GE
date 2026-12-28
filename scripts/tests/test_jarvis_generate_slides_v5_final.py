# -*- coding: utf-8 -*-
"""スライド生成 v5 のテスト。ネット・Chrome・playwright・pymupdf の実物は使わない（値はすべて架空）。"""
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
import jarvis_generate_slides_v5_final as v5  # noqa: E402

EXAMPLE = REPO / "config" / "generate_slides_v5.example.yaml"
URL = "https://notebook.example.com/notebook/demo"
DL_URL = "https://download.example.com/demo.pdf"


class FakeStudio:
    """sync_playwright() の代わり。押した所・入れた文・開いた頁を calls に残す。"""

    def __init__(self, panel_texts=("生成しています", "完成"), dl_url=DL_URL, status=200, tile_ok=True):
        self.calls = []
        self.panel_texts = list(panel_texts)
        self.dl_url, self.status, self.tile_ok = dl_url, status, tile_ok
        self.now = 0.0

    # time.time() の代わり。待った分だけ進む
    def time(self):
        return self.now

    def sync_playwright(self):
        studio = self

        class Locator:
            def __init__(self, sel):
                self.sel = sel
                self.first = self

            def locator(self, sel):
                return Locator(f"{self.sel} {sel}")

            def get_by_text(self, text, exact=False):
                return Locator(f"{self.sel} text={text}")

            def count(self):
                return 1

            def is_visible(self):
                return True

            def fill(self, text):
                studio.calls.append(("fill", self.sel, text))

            def click(self, force=False):
                studio.calls.append(("click", self.sel))

            def inner_text(self):
                texts = studio.panel_texts
                return texts.pop(0) if len(texts) > 1 else texts[0]

        class Page:
            request = types.SimpleNamespace(get=lambda url: studio.fetch(url))

            def goto(self, url, **kw):
                studio.calls.append(("goto", url))

            def wait_for_timeout(self, ms):
                studio.now += ms / 1000

            def evaluate(self, js):
                studio.calls.append(("evaluate", "スライド資料" in js))
                return studio.tile_ok

            def locator(self, sel):
                return Locator(sel)

        @contextlib.contextmanager
        def expect_download(timeout):
            if not studio.dl_url:
                raise TimeoutError("no download")
            yield types.SimpleNamespace(value=types.SimpleNamespace(url=studio.dl_url))

        class Browser:
            pages = [Page()]

            @contextlib.contextmanager
            def expect_page(self, timeout):
                yield types.SimpleNamespace(value=types.SimpleNamespace(expect_download=expect_download))

            def close(self):
                studio.calls.append(("close",))

        def launch(**kw):
            studio.calls.append(("launch", kw["user_data_dir"], kw["headless"]))
            return Browser()

        pw = types.SimpleNamespace(
            chromium=types.SimpleNamespace(launch_persistent_context=launch),
            stop=lambda: studio.calls.append(("stop",)),
        )
        return types.SimpleNamespace(start=lambda: pw)

    def fetch(self, url):
        self.calls.append(("get", url))
        return types.SimpleNamespace(status=self.status, ok=self.status == 200, body=lambda: b"%PDF-demo")

    def modules(self, pages=2):
        class Pixmap:
            width, height = 10, 20

            def save(self, path):
                Path(path).write_bytes(b"png")

        def get_pixmap(dpi):
            self.calls.append(("dpi", dpi))
            return Pixmap()

        fitz = types.ModuleType("fitz")
        fitz.open = lambda path: [types.SimpleNamespace(get_pixmap=get_pixmap) for _ in range(pages)]
        package = types.ModuleType("playwright")
        api = types.ModuleType("playwright.sync_api")
        api.sync_playwright = self.sync_playwright
        package.sync_api = api
        return {"fitz": fitz, "playwright": package, "playwright.sync_api": api}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        # 手元の .env.jarvis_private の値がテストに混ざらないよう、環境変数だけを見る
        patcher = mock.patch.object(v5, "personal_value", lambda key: os.environ.get(key, ""))
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in (v5.CONFIG_ENV, v5.PROFILE_ENV):
            os.environ.pop(key, None)

    def write(self, **changes):
        import json

        data = {"notebook_url": URL, "output_dir": str(self.dir / "out"), "pdf_name": "見本.pdf",
                "profile_dir": str(self.dir / "profile"), "prompt": "1行目\n\n2行目"}
        data.update(changes)
        path = self.dir / "conf.yaml"
        # JSON は YAML としても読める
        path.write_text(json.dumps({k: v for k, v in data.items() if v is not None}, ensure_ascii=False),
                        encoding="utf-8")
        return path

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = v5.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class ConfigTest(Base):
    def test_example_loads(self):
        cfg = v5.load_config(EXAMPLE)
        self.assertEqual(cfg.output_dir, Path.home() / "Documents/slides_example")
        self.assertEqual(cfg.pdf_path, cfg.output_dir / "見本スライド.pdf")
        self.assertEqual(cfg.png_dir, cfg.output_dir / "slides_png_v5")
        self.assertEqual(cfg.profile_dir, Path(v5.DEFAULT_PROFILE).expanduser())
        self.assertEqual(cfg.timeout_sec, 420)
        self.assertIn("\n\n", cfg.prompt)
        self.assertFalse(cfg.prompt.endswith("\n"))

    def test_relative_output_is_from_repo(self):
        cfg = v5.load_config(self.write(output_dir="tmp/slides"))
        self.assertEqual(cfg.output_dir, REPO / "tmp/slides")

    def test_profile_env_wins(self):
        os.environ[v5.PROFILE_ENV] = "~/demo_profile"
        self.assertEqual(v5.load_config(self.write()).profile_dir, Path.home() / "demo_profile")

    def test_bad_values_stop(self):
        for changes in ({"notebook_url": None}, {"notebook_url": "http://example.com"}, {"output_dir": ""},
                        {"pdf_name": "../x.pdf"}, {"png_dir_name": ".."}, {"prompt": "  "}, {"prompt": 3},
                        {"timeout_sec": 0}, {"timeout_sec": "420"}, {"timeout_sec": True}):
            with self.subTest(changes), self.assertRaises(v5.ConfigError):
                v5.load_config(self.write(**changes))

    def test_broken_yaml_message_has_no_content(self):
        path = self.dir / "broken.yaml"
        path.write_text("prompt: [ひみつの名前", encoding="utf-8")
        with self.assertRaises(v5.ConfigError) as cm:
            v5.load_config(path)
        self.assertNotIn("ひみつ", str(cm.exception))

    def test_find_config_order(self):
        first, second = self.write(), self.dir / "second.yaml"
        second.write_text("x: 1", encoding="utf-8")
        os.environ[v5.CONFIG_ENV] = str(second)
        self.assertEqual(v5.find_config(str(first)), first)
        self.assertEqual(v5.find_config(), second)
        del os.environ[v5.CONFIG_ENV]
        with mock.patch.object(v5, "resolve", return_value=first) as resolve:
            self.assertEqual(v5.find_config(), first)
        resolve.assert_called_once_with(v5.CONFIG_REL, v5.REPO)

    def test_missing_config_exits_2(self):
        code, _, err = self.run_main("--config", str(self.dir / "none.yaml"))
        self.assertEqual(code, 2)
        self.assertIn("ERROR", err)
        with mock.patch.object(v5, "resolve", side_effect=v5.PrivateConfigError("ありません")):
            code, _, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("generate_slides_v5.example.yaml", err)

    def test_check_config_opens_nothing_and_hides_values(self):
        with mock.patch.object(v5, "_start_playwright", side_effect=AssertionError("開いてはいけない")):
            code, out, _ = self.run_main("--config", str(self.write()), "--check-config")
        self.assertEqual(code, 0)
        self.assertNotIn(URL, out)
        self.assertNotIn("1行目", out)
        self.assertFalse((self.dir / "out").exists())


class RunTest(Base):
    def run_with(self, studio, **changes):
        with mock.patch.dict(sys.modules, studio.modules()), mock.patch.object(v5.time, "time", studio.time):
            return self.run_main("--config", str(self.write(**changes)))

    def test_whole_run(self):
        studio = FakeStudio()
        code, _, _ = self.run_with(studio)
        self.assertEqual(code, 0)
        profile = str(self.dir / "profile")
        self.assertEqual(studio.calls, [
            ("launch", profile, True), ("goto", URL), ("evaluate", True),
            ("fill", 'textarea[aria-label="指示"]', "1行目\n\n2行目"),
            ("click", 'button:has-text("生成")'),
            ("click", 'section.studio-panel .artifact-library-container > * button:has-text("more_vert")'),
            ("click", '[role="menuitem"]:has-text("PDF")'), ("close",), ("stop",),
            ("launch", profile, True), ("goto", URL), ("get", DL_URL), ("close",), ("stop",),
            ("dpi", 150), ("dpi", 150),
        ])
        out = self.dir / "out"
        self.assertEqual((out / "見本.pdf").read_bytes(), b"%PDF-demo")
        self.assertEqual(sorted(p.name for p in (out / "slides_png_v5").iterdir()), ["slide_1.png", "slide_2.png"])

    def test_tile_fallback(self):
        studio = FakeStudio(tile_ok=False)
        self.assertEqual(self.run_with(studio)[0], 0)
        self.assertIn(("click", "section.studio-panel text=スライド資料"), studio.calls)

    def test_wait_stops_at_timeout(self):
        studio = FakeStudio(panel_texts=("生成しています",))
        self.run_with(studio, timeout_sec=60)
        self.assertLess(studio.now, 90)

    def test_no_download_url_exits_1(self):
        studio = FakeStudio(dl_url=None)
        self.assertEqual(self.run_with(studio)[0], 1)
        self.assertNotIn("get", [c[0] for c in studio.calls])

    def test_fetch_error_exits_1_without_pdf(self):
        self.assertEqual(self.run_with(FakeStudio(status=403))[0], 1)
        self.assertFalse((self.dir / "out/見本.pdf").exists())

    def test_missing_module_stops_before_browser(self):
        studio = FakeStudio()
        with mock.patch.dict(sys.modules, {**studio.modules(), "fitz": None}):
            code, _, err = self.run_main("--config", str(self.write()))
        self.assertEqual((code, studio.calls), (2, []))
        self.assertIn("fitz", err)


class PublicSafetyTest(unittest.TestCase):
    def test_no_personal_paths_or_notebook_id_in_source(self):
        source = Path(v5.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"/Users/|GoogleDrive-")
        self.assertIsNone(re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", source))

    def test_real_config_is_listed_as_private(self):
        for rel in (".gitignore", "config/private_paths.txt", "config/private_sync_paths.txt"):
            self.assertIn(v5.CONFIG_REL, (REPO / rel).read_text(encoding="utf-8").splitlines(), rel)


if __name__ == "__main__":
    unittest.main()
