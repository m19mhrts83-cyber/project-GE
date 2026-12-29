"""パートナー社フォルダの P 付け移行。一時フォルダだけで動かす（名前はすべて架空）。"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_partner_folder_p_prefix_migrate as mig  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.base = self.root / "od" / mig.PARTNER_BASE_REL
        # 本物の .env.jarvis_private を読まない
        self.settings: dict[str, str] = {}
        patcher = mock.patch.object(mig, "personal_value", lambda key: self.settings.get(key, ""))
        patcher.start()
        self.addCleanup(patcher.stop)

        for name in ("000_共通", "101_見本管理", "102_見本", "A1_見本物件", "メモ"):
            (self.base / name).mkdir(parents=True)
        self.yaml = self.write(self.base / "000_共通" / "連絡先一覧.yaml",
                               "- folder: 101_見本管理\n- folder: 102_見本\n- folder: 000_共通\n")
        self.lanes = self.write(self.repo / "config" / "dashboard_lanes.yaml", "a: 26_x/101_見本管理/5.md\r\n")
        self.queue = self.write(self.repo / ".jarvis_state" / "night_triage" / "queue.json",
                                json.dumps({"items": [{"folder": "102_見本", "text": "102_見本"}]}, ensure_ascii=False))
        self.rule = self.write(self.base.parents[1] / ".cursor/rules/partner-folder-numbering.mdc", "例 102_見本\n")

    def write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mig.main(["--base", str(self.base), *args], repo=self.repo)
        return code, out.getvalue(), err.getvalue()

    def snapshot(self) -> dict[str, bytes | None]:
        return {str(p.relative_to(self.root)): p.read_bytes() if p.is_file() else None
                for p in sorted(self.root.rglob("*"))}

    def dirs(self) -> set[str]:
        return {unicodedata.normalize("NFC", p.name) for p in self.base.iterdir()}


class MigrateTest(Base):
    def test_default_is_dry_run_and_changes_nothing(self):
        before = self.snapshot()
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("DRY-RUN", out)
        self.assertIn("[dry] mv 101_見本管理 → P101_見本管理", out)
        self.assertIn("dirs: 2  text_hits: 5", out)

    def test_apply_renames_and_rewrites(self):
        code, out, _ = self.run_main("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(self.dirs(), {"000_共通", "P101_見本管理", "P102_見本", "A1_見本物件", "メモ"})
        self.assertEqual(self.yaml.read_text(encoding="utf-8"),
                         "- folder: P101_見本管理\n- folder: P102_見本\n- folder: 000_共通\n")
        self.assertEqual(self.lanes.read_bytes().decode("utf-8"), "a: 26_x/P101_見本管理/5.md\r\n")
        self.assertEqual(self.rule.read_text(encoding="utf-8"), "例 P102_見本\n")
        # queue は folder だけを直し、本文は触らない
        self.assertEqual(json.loads(self.queue.read_text(encoding="utf-8")),
                         {"items": [{"folder": "P102_見本", "text": "102_見本"}]})
        self.assertIn("dirs: 2  text_hits: 5", out)

    def test_second_run_does_not_double_the_prefix(self):
        self.run_main("--apply")
        before = self.snapshot()
        code, out, _ = self.run_main("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("text_hits: 0", out)

    def test_leftover_old_name_is_fixed_while_other_folders_still_move(self):
        (self.base / "101_見本管理").rename(self.base / "P101_見本管理")
        self.run_main("--apply")
        self.assertIn("folder: P101_見本管理\n- folder: P102_見本", self.yaml.read_text(encoding="utf-8"))

    def test_skip_flags(self):
        before = self.yaml.read_bytes()
        self.run_main("--apply", "--skip-text")
        self.assertIn("P102_見本", self.dirs())
        self.assertEqual(self.yaml.read_bytes(), before)

    def test_skip_fs_changes_text_only(self):
        self.run_main("--apply", "--skip-fs")
        self.assertIn("102_見本", self.dirs())
        self.assertIn("P102_見本", self.yaml.read_text(encoding="utf-8"))

    def test_existing_destination_is_left_alone(self):
        (self.base / "P102_見本").mkdir()
        code, _, err = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertIn("改名先が既にある", err)
        self.assertTrue({"102_見本", "P102_見本", "P101_見本管理"} <= self.dirs())
        self.assertIn("- folder: 102_見本\n", self.yaml.read_text(encoding="utf-8"))

    def test_failed_rename_keeps_old_name_in_settings(self):
        with mock.patch.object(Path, "rename", side_effect=PermissionError("x")):
            code, _, _ = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertIn("- folder: 101_見本管理\n", self.yaml.read_text(encoding="utf-8"))

    def test_broken_file_is_reported_and_others_continue(self):
        self.queue.write_text("{", encoding="utf-8")
        self.lanes.write_bytes(b"\xff\xfe")
        code, out, err = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertIn("errors: 2", out)
        self.assertIn("queue.json", err)
        self.assertEqual(self.lanes.read_bytes(), b"\xff\xfe")
        self.assertIn("P101_見本管理", self.yaml.read_text(encoding="utf-8"))

    def test_missing_base_exits_2(self):
        self.base = self.root / "none"
        code, _, err = self.run_main("--apply")
        self.assertEqual(code, 2)
        self.assertIn(mig.PARTNER_BASE_ENV, err)


class ReplaceTest(unittest.TestCase):
    def test_nfd_and_boundaries(self):
        nfd = unicodedata.normalize("NFD", "103_ガイド")
        mapping = mig.build_replace_map([(Path(nfd), Path("P" + nfd)), (Path("104_甲"), Path("P104_甲")),
                                         (Path("104_甲乙"), Path("P104_甲乙"))])
        text, n = mig.replace_names(f"{nfd} 103_ガイド P104_甲 1104_甲 /104_甲乙/", mapping)
        self.assertEqual((text, n), ("P103_ガイド P103_ガイド P104_甲 1104_甲 /P104_甲乙/", 3))

    def test_agent_team_docs_are_skipped(self):
        self.assertTrue(mig.should_skip_file(Path("/x/docs/AIエージェントチーム/a.md")))
        self.assertFalse(mig.should_skip_file(Path("/x/config/a.yaml")))


class SettingsTest(Base):
    def test_base_order(self):
        with mock.patch.object(Path, "home", return_value=Path("/h")):
            self.assertEqual(mig.partner_base(),
                             Path("/h/Library/CloudStorage/OneDrive-個人用") / mig.PARTNER_BASE_REL)
        self.settings[mig.ONEDRIVE_ROOT_ENV] = "/od"
        self.assertEqual(mig.partner_base(), Path("/od") / mig.PARTNER_BASE_REL)
        self.settings[mig.PARTNER_BASE_ENV] = "/partners"
        self.assertEqual(mig.partner_base(), Path("/partners"))

    def test_state_dir_setting(self):
        self.assertEqual(mig.state_dir(self.repo), self.repo / ".jarvis_state")
        self.settings[mig.STATE_DIR_ENV] = str(self.root / "state")
        self.assertIn(self.root / "state" / "line_export_reminder.json", mig.text_targets(self.base, self.repo))

    def test_other_base_never_targets_outside(self):
        base = self.root / "elsewhere"
        for path in mig.text_targets(base, self.repo):
            self.assertTrue(base in path.parents or self.repo in path.parents, path)

    def test_no_personal_home_in_source(self):
        source = Path(mig.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"/(?:Users|home)/", source))


if __name__ == "__main__":
    unittest.main()
