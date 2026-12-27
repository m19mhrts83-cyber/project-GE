"""jarvis_karate_advisor_sync.py のテスト（Grok Bot・ネット・Drive なし）。

CDP の接続と subprocess.run は必ず差し替え、vault と状態は一時フォルダに置く。本文はすべて架空。
"""
from __future__ import annotations

import asyncio
import base64
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_personal_config  # noqa: E402

NAME = "jarvis_karate_advisor_sync"
ENV_KEYS = (
    "JARVIS_OBSIDIAN_VAULT",
    "JARVIS_KARATE_FOLDER",
    "JARVIS_KARATE_BOT_NAME",
    "JARVIS_STATE_DIR",
    "JARVIS_PYTHON_MAC",
)
DRAFT = """前置きの文。
## Obsidian追記案
```markdown
# 見本の動き（テスト用）
調査日: 2026/01/02
カテゴリ: 骨と筋肉

本文です。
```
"""


def from_env_only(key: str) -> str:
    """本物の .env.jarvis_private を読まない代わり。"""
    return os.environ.get(key, "")


def load_module(env: dict[str, str]):
    """設定は import 時に決まるので、環境変数を差し替えて読み直す。"""
    clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True), mock.patch.object(
        jarvis_personal_config, "personal_value", from_env_only
    ):
        sys.modules.pop(NAME, None)
        mod = importlib.import_module(NAME)
    sys.modules.pop(NAME, None)
    return mod


class SettingTests(unittest.TestCase):
    def test_defaults_are_unchanged(self):
        m = load_module({})
        vault = Path.home() / "Documents/500_Obsidian_r1"
        self.assertEqual(m.KARATE_DIR, vault / "01_Journaling/☆Karate")
        self.assertEqual(m.INDEX_FILE, vault / "01_Journaling/☆Karate/00_このフォルダ.md")
        self.assertEqual(m.STATE_FILE, SCRIPTS.parent / ".jarvis_state/karate_advisor_sync.json")
        self.assertEqual(m.BOT_NAME, "空手アドバイザー")

    def test_env_overrides_and_tilde(self):
        m = load_module(
            {
                "JARVIS_OBSIDIAN_VAULT": "~/fake_vault",
                "JARVIS_KARATE_FOLDER": "Notes/Karate/",
                "JARVIS_KARATE_BOT_NAME": "サンプルBot",
                "JARVIS_STATE_DIR": "/fake/state",
            }
        )
        self.assertEqual(m.ASSETS_DIR, Path.home() / "fake_vault/Notes/Karate/assets")
        self.assertEqual(m.KARATE_REL, "Notes/Karate")
        self.assertEqual(m.STATE_FILE, Path("/fake/state/karate_advisor_sync.json"))
        self.assertEqual(m.BOT_NAME, "サンプルBot")

    def test_folder_outside_vault_is_refused(self):
        for bad in ("/abs/path", "../outside", "."):
            with self.subTest(bad), self.assertRaises(SystemExit):
                load_module({"JARVIS_KARATE_FOLDER": bad})

    def test_retag_python(self):
        m = load_module({})
        with mock.patch.object(m, "_setting", return_value=sys.executable):
            self.assertEqual(m.retag_python(), sys.executable)
        with mock.patch.object(m, "_setting", return_value="/no/such/python"):
            self.assertEqual(m.retag_python(), sys.executable)
        with mock.patch.object(m, "_setting", return_value=""), mock.patch.object(
            Path, "is_file", return_value=True
        ):
            self.assertEqual(m.retag_python(), str(Path.home() / "selenium_env/venv/bin/python"))

    def test_no_home_absolute_path_in_source(self):
        src = (SCRIPTS / f"{NAME}.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"/(?:Users|home)/\w")


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module({})

    def test_fenced_draft(self):
        got = self.m.parse_obsidian_draft(DRAFT)
        self.assertEqual(got["title"], "見本の動き（テスト用）")
        self.assertEqual(got["date"], "2026-01-02")
        self.assertEqual(got["category"], "骨と筋肉")
        self.assertEqual(got["filename"], "見本の動き_20260102.md")
        self.assertTrue(got["md_text"].endswith("本文です。"))

    def test_category_from_line_or_title(self):
        by_line = self.m.parse_obsidian_draft("# 見本\nカテゴリ: 型の研究\n")
        by_title = self.m.parse_obsidian_draft("# ピンアン見本\n本文\n")
        self.assertEqual((by_line["category"], by_title["category"]), ("和道流", "和道流"))

    def test_filename_has_no_path_separator(self):
        got = self.m.parse_obsidian_draft("# a/b: c?\n調査日: 2026-01-02\n")
        self.assertEqual(got["filename"], "a_b_c_20260102.md")

    def test_plain_chat_is_ignored(self):
        self.assertIsNone(self.m.parse_obsidian_draft("見出しのない、ただの返事です。"))


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.m = load_module(
            {"JARVIS_OBSIDIAN_VAULT": str(self.vault), "JARVIS_STATE_DIR": str(self.root / "state")}
        )
        self.items = [
            {
                "text": DRAFT,
                "imgs": [
                    {"alt": "図", "src": "data:image/png;base64," + base64.b64encode(b"fake").decode()}
                ],
            }
        ]
        self.opened: list[str] = []

    def sync(self, connect_error: Exception | None = None, **kwargs):
        test = self

        class Page:
            async def open_bot(self, name):
                test.opened.append(name)

            async def ev(self, _expr):
                return test.items

        class Socket:
            async def close(self):
                pass

        async def connect():
            if connect_error:
                raise connect_error
            return Socket(), Page()

        async def no_sleep(_seconds):
            return None

        fake = types.ModuleType("jarvis_grok_bot_cdp")
        fake.connect = connect
        done = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        out = io.StringIO()
        with mock.patch.dict(sys.modules, {"jarvis_grok_bot_cdp": fake}), mock.patch.object(
            self.m.asyncio, "sleep", no_sleep
        ), mock.patch.object(self.m.subprocess, "run", return_value=done) as run, redirect_stdout(out):
            count = asyncio.run(self.m.sync_karate_advisor(**kwargs))
        return count, run, out.getvalue()

    def test_dry_run_writes_nothing(self):
        count, run, out = self.sync(dry_run=True)
        self.assertEqual(count, 0)
        self.assertIn("Would save", out)
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertFalse(self.m.STATE_FILE.exists())
        run.assert_not_called()

    def test_saves_note_image_index_and_state(self):
        self.m.KARATE_DIR.mkdir(parents=True)
        self.m.INDEX_FILE.write_text("# 目次\n\n### 骨と筋肉\n- [[前のノート]]\n\n### 他\n", encoding="utf-8")
        with mock.patch.object(self.m, "DEFAULT_VAULT", self.vault):
            count, run, _ = self.sync()
        self.assertEqual((count, self.opened), (1, ["空手アドバイザー"]))
        rel = "01_Journaling/☆Karate/骨と筋肉/見本の動き_20260102.md"
        img = "01_Journaling/☆Karate/assets/見本の動き_20260102_図.png"
        self.assertIn("../assets/見本の動き_20260102_図.png", (self.vault / rel).read_text(encoding="utf-8"))
        self.assertEqual((self.vault / img).read_bytes(), b"fake")
        index = self.m.INDEX_FILE.read_text(encoding="utf-8")
        self.assertLess(index.index("[[見本の動き_20260102]]"), index.index("### 他"))
        cmd = run.call_args.args[0]
        self.assertTrue(cmd[1].endswith("scripts/jarvis_obsidian_ogd_retag.py"))
        self.assertEqual(cmd[2:], [img, rel, "01_Journaling/☆Karate/00_このフォルダ.md"])
        state = json.loads(self.m.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual((state["saved_notes"], state["saved_images"]), ([rel], [img]))

        # 2回目は保存済みなので書き直さない（手で直した分を守る）
        (self.vault / rel).write_text("手で直した", encoding="utf-8")
        count, run, _ = self.sync()
        self.assertEqual((count, (self.vault / rel).read_text(encoding="utf-8")), (0, "手で直した"))
        run.assert_not_called()
        self.assertEqual(self.sync(force=True)[0], 1)

    def test_other_vault_skips_drive_upload(self):
        count, run, out = self.sync()
        self.assertEqual(count, 1)
        run.assert_not_called()
        self.assertIn("OGD Retag skipped", out)

    def test_connection_failure_is_a_quiet_skip(self):
        count, run, out = self.sync(connect_error=OSError("refused"))
        self.assertEqual(count, 0)
        self.assertIn("Cannot connect", out)
        self.assertFalse(self.m.STATE_FILE.exists())
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
