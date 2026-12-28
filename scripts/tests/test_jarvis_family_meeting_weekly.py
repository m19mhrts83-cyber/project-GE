"""jarvis_family_meeting_weekly.py のテスト（ネット・Drive・鍵なし）。

gsk は必ず偽物に差し替え、.env も読まない。会議の題名・ID・本文はすべて架空。
"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_family_meeting_weekly as mod  # noqa: E402

PROJECT_ID = "00000000-1111-2222-3333-444444444444"
MEETING = {
    "id": "task-1",
    "title": "家族会議（見本）",
    "created_at": "2030-01-06T12:00:00Z",
    "duration_human": "30分",
    "project_id": PROJECT_ID,
    "summary": "見本の要約\n- 宿題A",
}
FILENAME = "20300106_家族会議_Genspark議事録.md"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "drive"
        self.root.mkdir()
        self.copy = self.tmp / "copy"
        self.copy.mkdir()
        self.env: dict[str, str] = {}
        self.studio = self.tmp / "studio.yaml"
        self.family = self.tmp / "family.yaml"
        self.write_studio(f'drive_root: "{self.root}"\n')
        self.calls: list[list[str]] = []
        self.notes: list[dict] = [MEETING]
        for target, value in (
            ("STUDIO_YAML", self.studio),
            ("FAMILY_YAML", self.family),
            ("personal_value", lambda key: self.env.get(key, "")),
        ):
            self.patch(mock.patch.object(mod, target, value))
        self.patch(mock.patch.object(mod.gsk, "run_gsk", side_effect=self.run_gsk))

    def patch(self, patcher) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_studio(self, text: str) -> None:
        self.studio.write_text(text, encoding="utf-8")

    def run_gsk(self, args: list[str]) -> dict:
        self.calls.append(args)
        if args[0] == "search":
            return {"data": {"notes": self.notes}}
        if "--task_id" in args:
            wanted = args[args.index("--task_id") + 1]
            return {"data": next((n for n in self.notes if n["id"] == wanted), MEETING)}
        return {"data": MEETING}

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mod.main([*argv, "--copy-dir", str(self.copy)])
        return code, out.getvalue(), err.getvalue()


class SettingsTest(Base):
    def test_env_root_wins_over_yaml(self) -> None:
        other = self.tmp / "other"
        other.mkdir()
        self.assertEqual(mod.minutes_drive_root(), self.root)
        self.env["NOTEBOOKLM_DRIVE_ROOT"] = str(other)
        self.assertEqual(mod.minutes_drive_root(), other)

    def test_drive_root_attribute_follows_studio_yaml_even_with_env(self) -> None:
        # Studio は yaml の根へ書くので、インフォを探す friday 側も yaml の根を見る
        self.env["NOTEBOOKLM_DRIVE_ROOT"] = "/somewhere/else"
        self.assertEqual(mod.DRIVE_ROOT, self.root)

    def test_home_is_expanded(self) -> None:
        self.write_studio('drive_root: "~/example-drive"\n')
        self.assertEqual(mod.DRIVE_ROOT, Path.home() / "example-drive")

    def test_unknown_attribute_is_still_an_error(self) -> None:
        with self.assertRaises(AttributeError):
            mod.NO_SUCH_NAME

    def test_folder_order(self) -> None:
        self.assertEqual(mod.drive_folder_name(), mod.DEFAULT_DRIVE_FOLDER)
        self.family.write_text("weekly_log_pattern:\n  drive_folder: from_family\n", encoding="utf-8")
        self.assertEqual(mod.drive_folder_name(), "from_family")
        self.write_studio("notebooks:\n  family_meeting_weekly:\n    drive_folder: from_studio\n")
        self.assertEqual(mod.drive_folder_name(), "from_studio")

    def test_missing_setting_is_explained(self) -> None:
        self.write_studio("version: 1\n")
        code, _, err = self.main("--attach-minutes", "--task-id", "task-1")
        self.assertEqual(code, 1)
        self.assertIn("NOTEBOOKLM_DRIVE_ROOT", err)

    def test_unmounted_root_stops_without_creating_or_showing_it(self) -> None:
        gone = self.tmp / "GoogleDrive-you@example.com"
        self.env["NOTEBOOKLM_DRIVE_ROOT"] = str(gone)
        code, _, err = self.main("--attach-minutes", "--task-id", "task-1")
        self.assertEqual(code, 1)
        self.assertFalse(gone.exists())
        self.assertNotIn("you@example.com", err)

    def test_repo_config_keeps_the_scheduled_location(self) -> None:
        repo = SCRIPTS.parent / "config"
        with mock.patch.object(mod, "STUDIO_YAML", repo / "notebooklm_studio.yaml"), \
             mock.patch.object(mod, "FAMILY_YAML", repo / "notion_family_coaching.yaml"):
            self.assertTrue(mod.DRIVE_ROOT.is_absolute())
            self.assertEqual(mod.DRIVE_ROOT.name, "200_NoteBookLM")
            self.assertEqual(mod.drive_folder_name(), "13_家族会議_週次")

    def test_no_personal_values_in_source(self) -> None:
        source = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"/Users/|GoogleDrive-|[\w.]+@[\w-]+\.\w+")


class AttachTest(Base):
    def dest(self) -> Path:
        return self.root / mod.DEFAULT_DRIVE_FOLDER / "議事録" / FILENAME

    def test_writes_minutes_and_copy(self) -> None:
        code, out, _ = self.main("--attach-minutes", "--task-id", "task-1")
        self.assertEqual(code, 0)
        text = self.dest().read_text(encoding="utf-8")
        self.assertIn("# 家族会議（見本）", text)
        self.assertIn("- Meeting ID: task-1", text)
        self.assertIn("- 宿題A", text)
        self.assertEqual((self.copy / FILENAME).read_text(encoding="utf-8"), text)
        self.assertIn("tmp_copy", out)

    def test_dry_run_writes_nothing(self) -> None:
        code, out, _ = self.main("--attach-minutes", "--task-id", "task-1", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(list(self.root.iterdir()) + list(self.copy.iterdir()), [])
        self.assertIn("2030-01-06T12:00:00Z", out)
        self.assertIn("なし（本番では新規）", out)

    def test_dry_run_tells_about_overwrite_and_keeps_the_file(self) -> None:
        self.dest().parent.mkdir(parents=True)
        self.dest().write_text("手で直した版", encoding="utf-8")
        _, out, _ = self.main("--attach-minutes", "--task-id", "task-1", "--dry-run")
        self.assertIn("あり（本番では上書き）", out)
        self.assertEqual(self.dest().read_text(encoding="utf-8"), "手で直した版")

    def test_search_prefers_family_title_and_passes_date(self) -> None:
        self.notes = [{**MEETING, "id": "task-0", "title": "別の打合せ"}, MEETING]
        self.main("--attach-minutes", "--date", "2030-01-06")
        self.assertEqual(self.calls[0][self.calls[0].index("--date_from") + 1], "2030-01-06")
        self.assertIn("task-1", self.calls[1])

    def test_no_meeting_stops_without_writing(self) -> None:
        self.notes = []
        with self.assertRaises(SystemExit) as caught:
            self.main("--attach-minutes", "--date", "2030-01-06")
        self.assertIn("ありません", str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_shared_url_is_read_as_project_id(self) -> None:
        self.main("--attach-minutes", "--dry-run", "--genspark-url",
                  f"https://www.genspark.ai/meetingnotes/SharedMeetingNotes?id={PROJECT_ID}")
        self.assertEqual(self.calls[0][:3], ["get", "--project_id", PROJECT_ID])

    def test_notion_hint(self) -> None:
        _, out, _ = self.main("--attach-minutes", "--task-id", "task-1", "--dry-run",
                              "--print-notion-hint", "--notion-page-id", "page-1")
        self.assertIn("page_id: page-1", out)

    def test_without_attach_minutes_only_shows_help(self) -> None:
        code, out, _ = self.main()
        self.assertEqual((code, self.calls), (2, []))
        self.assertIn("--dry-run", out)


class PureTest(unittest.TestCase):
    def test_extract_project_id(self) -> None:
        for value in (PROJECT_ID, f"https://example.com/agents?project_id={PROJECT_ID}",
                      f"https://example.com/x/{PROJECT_ID}/y"):
            self.assertEqual(mod.extract_project_id(value), PROJECT_ID)
        self.assertEqual(mod.extract_project_id("なし"), "")

    def test_date_stamp(self) -> None:
        self.assertEqual(mod.date_stamp_from_meeting(MEETING, "2030/02/03"), "20300203")
        self.assertEqual(mod.date_stamp_from_meeting(MEETING, None), "20300106")


if __name__ == "__main__":
    unittest.main()
