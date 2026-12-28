"""scripts/build_sesame_tenant_manual_pptx.py のテスト。

ネットワークと実ファイルに頼らない（ひな形と画像は一時フォルダに作る。名前・番号は架空）。
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
from pptx import Presentation
from pptx.util import Emu

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_sesame_tenant_manual_pptx as m  # noqa: E402

OWNER = "見本"
MOBILE = "000-0000-0000"


def _png(path: Path) -> None:
    # 1000 バイト以下は取り損ね扱いなので、圧縮の効かない画像にする
    Image.frombytes("RGB", (40, 40), os.urandom(4800)).save(path)


def _make_template(path: Path, picture: Path) -> None:
    """本物と同じ並び（23枚・差し替え対象の文字と写真）の小さなひな形。"""
    prs = Presentation()
    texts = {
        0: ["飾り", "題名", "注記"],
        1: ["２つのデバイス"],
        2: ["Nature Remo", "説明"],
        3: ["アレクサ", "説明"],
        4: ["スマートホームの仕組み", "声に反応", "アレクサ、テレビつけて", "wifi"],
        5: ["準備"],
        21: ["ためす"],
        22: ["たとえばこんなこと", "「アレクサ、1", "「アレクサ、2", "「アレクサ、3"],
    }
    pictures = {2: 2, 3: 1, 4: 2}
    for i in range(23):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        for n, text in enumerate(texts.get(i, [f"旧{i}"])):
            box = slide.shapes.add_textbox(Emu(n * 1000000), 0, Emu(900000), Emu(500000))
            box.text_frame.text = text
        for n in range(pictures.get(i, 0)):
            slide.shapes.add_picture(str(picture), Emu(n * 3000000), 0, Emu(2500000), Emu(2500000))
    prs.save(str(path))


def _slide_texts(path: Path) -> list[str]:
    return [
        "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
        for slide in Presentation(str(path)).slides
    ]


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.assets = self.base / m.ASSETS_NAME
        self.assets.mkdir()
        for name in m.ASSET_URLS:
            _png(self.assets / name)
        self.template = self.base / m.TEMPLATE_NAME
        _make_template(self.template, self.assets / "sesame5_main.png")
        self.out = self.base / m.OUT_NAME
        self.settings = {"OWNER_NAME": OWNER}
        for target, name, kw in (
            (m, "personal_value", {"side_effect": lambda k: self.settings.get(k, "")}),
            (m.private_config, "owner_mobile", {"return_value": MOBILE}),
            (m.urllib.request, "urlopen", {"side_effect": AssertionError("通信しない")}),
        ):
            p = mock.patch.object(target, name, **kw)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def run_main(self, *args: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = m.main(["--dir", str(self.base), *args])
        return code, buf.getvalue()

    def test_builds_manual_and_keeps_template(self):
        before = self.template.read_bytes()
        code, _ = self.run_main("--no-download")
        self.assertEqual(code, 0)
        self.assertEqual(self.template.read_bytes(), before)
        slides = _slide_texts(self.out)
        self.assertEqual(len(slides), 19)
        self.assertIn("スマートロックのつくりかた", slides[0])
        self.assertIn(OWNER, slides[-1])
        self.assertIn(MOBILE, slides[-1])
        everything = "\n".join(slides)
        for stale in ("アレクサ", "Nature", "旧"):
            self.assertNotIn(stale, everything)

    def test_existing_output_needs_overwrite(self):
        self.out.write_bytes(b"keep")
        with self.assertRaisesRegex(SystemExit, "--overwrite"):
            self.run_main()
        self.assertEqual(self.out.read_bytes(), b"keep")
        self.assertEqual(self.run_main("--overwrite")[0], 0)
        self.assertEqual(len(_slide_texts(self.out)), 19)

    def test_out_must_not_be_template(self):
        before = self.template.read_bytes()
        with self.assertRaisesRegex(SystemExit, "ひな形と同じ"):
            self.run_main("--out", str(self.template), "--overwrite")
        self.assertEqual(self.template.read_bytes(), before)

    def test_missing_settings_stop_before_writing(self):
        self.settings.clear()
        code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("OWNER_NAME", text)
        self.settings["OWNER_NAME"] = OWNER
        self.owner_mobile.side_effect = m.private_config.PrivateConfigError("mobile が空です")
        self.assertEqual(self.run_main()[0], 2)
        self.assertFalse(self.out.exists())

    def test_dry_run_writes_nothing_and_hides_contact(self):
        (self.assets / "sesame5_app.png").unlink()
        before = sorted(self.base.rglob("*"))
        code, text = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("sesame5_app.png", text)
        self.assertNotIn(MOBILE, text)
        self.assertEqual(sorted(self.base.rglob("*")), before)

    def test_no_download_stops_when_image_missing(self):
        (self.assets / "sesame5_app.png").unlink()
        with self.assertRaisesRegex(SystemExit, "sesame5_app.png"):
            self.run_main("--no-download")
        self.assertFalse(self.out.exists())

    def test_downloads_only_missing_images(self):
        target = self.assets / "sesame5_app.png"
        data = target.read_bytes()
        target.write_bytes(b"broken")
        self.urlopen.side_effect = None
        self.urlopen.return_value = io.BytesIO(data)
        self.assertEqual(self.run_main()[0], 0)
        self.urlopen.assert_called_once_with(m.ASSET_URLS["sesame5_app.png"], timeout=60)
        self.assertEqual(target.read_bytes(), data)

    def test_missing_template_stops(self):
        self.template.unlink()
        with self.assertRaisesRegex(SystemExit, "Template not found"):
            self.run_main()

    def test_directory_priority(self):
        self.settings[m.ONEDRIVE_ROOT_ENV] = "/root"
        self.assertEqual(m.manual_dir(), Path("/root") / m.DEFAULT_REL)
        self.settings[m.DIR_ENV] = "/setting"
        self.assertEqual(m.manual_dir(), Path("/setting"))
        self.assertEqual(m.manual_dir("/cli"), Path("/cli"))
        self.settings.clear()
        with mock.patch.object(m.Path, "home", return_value=Path("/home/x")):
            self.assertEqual(
                m.manual_dir(),
                Path("/home/x/Library/CloudStorage/OneDrive-個人用") / m.DEFAULT_REL,
            )


if __name__ == "__main__":
    unittest.main()
