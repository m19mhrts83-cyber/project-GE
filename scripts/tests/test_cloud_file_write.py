"""jarvis_cloud_file の「Drive へ写す」側のテスト（アイテム571・本物の Drive に触らない）。

Drive に「名前 2.md」（同名衝突で横へ寄せられた写し）が出ないように、
同じなら書かない・その場で書く・日時を古く戻さない・書き手は1つ・子ワークツリーから書かない、を確かめる。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_cloud_file as cf  # noqa: E402


class SyncFileCloudTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.src = self.d / "src.md"
        self.dst = self.d / "drive" / "sub" / "CLAUDE.md"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_new_file_is_written(self) -> None:
        self.src.write_text("あ", encoding="utf-8")
        self.assertEqual(cf.sync_file_cloud(self.src, self.dst), "written")
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "あ")

    def test_same_content_is_not_written(self) -> None:
        self.src.write_text("同じ", encoding="utf-8")
        self.dst.parent.mkdir(parents=True)
        self.dst.write_text("同じ", encoding="utf-8")
        os.utime(self.dst, (1_000_000_000, 1_000_000_000))
        self.assertEqual(cf.sync_file_cloud(self.src, self.dst), "same")
        self.assertEqual(self.dst.stat().st_mtime, 1_000_000_000)  # 触っていない

    def test_changed_content_is_written_in_place(self) -> None:
        self.src.write_text("新", encoding="utf-8")
        self.dst.parent.mkdir(parents=True)
        self.dst.write_text("旧", encoding="utf-8")
        ino = self.dst.stat().st_ino
        self.assertEqual(cf.sync_file_cloud(self.src, self.dst), "written")
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "新")
        self.assertEqual(self.dst.stat().st_ino, ino)  # 消して作り直していない

    def test_mtime_is_not_set_back_to_source(self) -> None:
        self.src.write_text("新", encoding="utf-8")
        os.utime(self.src, (1_000_000_000, 1_000_000_000))  # 古い日時の元
        cf.sync_file_cloud(self.src, self.dst)
        self.assertGreater(self.dst.stat().st_mtime, 1_000_000_000 + 1)

    def test_unreadable_destination_is_not_overwritten(self) -> None:
        self.src.write_text("新", encoding="utf-8")
        self.dst.parent.mkdir(parents=True)
        self.dst.write_text("旧", encoding="utf-8")
        real = Path.read_bytes

        def fake(p: Path) -> bytes:
            if p == self.dst:
                raise OSError(11, "Resource deadlock avoided")
            return real(p)

        with mock.patch.object(Path, "read_bytes", fake), mock.patch.object(cf.time, "sleep"):
            self.assertEqual(cf.sync_file_cloud(self.src, self.dst), "skipped")
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "旧")

    def test_write_text_cloud(self) -> None:
        self.assertEqual(cf.write_text_cloud(self.dst, "x\n"), "written")
        self.assertEqual(cf.write_text_cloud(self.dst, "x\n"), "same")


class WriterLockTests(unittest.TestCase):
    def test_second_writer_waits_then_gives_up(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            a = cf.CloudWriterLock("t", wait_sec=0, lock_dir=Path(d))
            b = cf.CloudWriterLock("t", wait_sec=0, lock_dir=Path(d))
            self.assertTrue(a.acquire())
            self.assertFalse(b.acquire())
            a.release()
            self.assertTrue(b.acquire())
            b.release()


class WorktreeTests(unittest.TestCase):
    def test_linked_worktree_has_git_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / ".git").mkdir()
            self.assertFalse(cf.is_linked_worktree(repo))
            (repo / ".git").rmdir()
            (repo / ".git").write_text("gitdir: /x/.git/worktrees/y\n", encoding="utf-8")
            self.assertTrue(cf.is_linked_worktree(repo))


class FindConflictsTests(unittest.TestCase):
    def test_parked_copies_are_not_counted(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "100_室" / "111_係" / "_競合退避").mkdir(parents=True)
            (root / "100_室" / "111_係" / "CLAUDE 2.md").write_text("a", encoding="utf-8")
            (root / "100_室" / "111_係" / "_競合退避" / "TASK 2.md").write_text("a", encoding="utf-8")
            (root / "100_室" / "111_係" / "flow.md").write_text("a", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGENT_HUB_DRIVE": str(root)}):
                sys.modules.pop("jarvis_agent_team_drive_sync", None)
                import jarvis_agent_team_drive_sync as ds

                got = [str(p.relative_to(root)) for p in ds.find_conflicts(root)]
            self.assertEqual(got, [str(Path("100_室/111_係/CLAUDE 2.md"))])


if __name__ == "__main__":
    unittest.main()
