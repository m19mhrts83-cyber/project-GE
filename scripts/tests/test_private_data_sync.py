# -*- coding: utf-8 -*-
"""非公開リポとの行き来（2026-11-14）: 上書きの有無と、main 追従で外してよいファイルの判定。"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
spec = importlib.util.spec_from_file_location("private_data_sync", REPO / "scripts" / "private_data_sync.py")
pds = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(pds)


class CopyTest(unittest.TestCase):
    def test_push_overwrites_and_restore_keeps_local(self) -> None:
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            src, dst = Path(a), Path(b)
            (src / "x").mkdir()
            (src / "x/f.md").write_text("new", encoding="utf-8")
            (dst / "x").mkdir()
            (dst / "x/f.md").write_text("old", encoding="utf-8")
            self.assertEqual(pds.copy_newer(src, dst, ["x/f.md"], overwrite=True, dry=False), ["x/f.md"])
            self.assertEqual((dst / "x/f.md").read_text(encoding="utf-8"), "new")
            (dst / "x/f.md").write_text("private", encoding="utf-8")
            self.assertEqual(pds.copy_newer(dst, src, ["x/f.md"], overwrite=False, dry=False), [])
            self.assertEqual((src / "x/f.md").read_text(encoding="utf-8"), "new")
            (dst / "x/g.md").write_text("only private", encoding="utf-8")
            self.assertEqual(pds.copy_newer(dst, src, ["x/g.md"], overwrite=False, dry=False), ["x/g.md"])

    def test_private_dir_env(self) -> None:
        with mock.patch.dict(os.environ, {"PRIVATE_DATA_REPO_DIR": "/tmp/pp"}):
            self.assertEqual(pds.private_dir(), Path("/tmp/pp"))

    def test_skip_without_clone(self) -> None:
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PRIVATE_DATA_REPO_DIR": d}), \
                mock.patch("builtins.print"):
            self.assertEqual(pds.main(["push"]), 0)


class ScopeTest(unittest.TestCase):
    """写す範囲: ブラウザのプロファイル等の実データは写さず、名前を出した記録だけ写す。"""

    def test_sync_list_skips_runtime_data(self) -> None:
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "config").mkdir()
            (root / "config/private_sync_paths.txt").write_text(
                (REPO / "config/private_sync_paths.txt").read_text(encoding="utf-8"), encoding="utf-8")
            files = {
                ".jarvis_state/car_loan.json": True,
                ".jarvis_state/nagoya_water_card/07_done.png": True,
                ".jarvis_state/mf_me_browser_profile/Default/Cookies": False,
                ".jarvis_state/cursor_usage_chrome/Cache/data_0": False,
                "215_kamiooya/C2_ルーティン作業/a.md": True,
                "scripts/x.py": False,
            }
            for rel in files:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("x", encoding="utf-8")
            big = root / "215_kamiooya/C2_ルーティン作業/big.bin"
            with big.open("wb") as f:
                f.truncate(pds.MAX_BYTES + 1)
            with mock.patch.object(pds, "REPO", root), \
                    mock.patch.object(pds, "PATTERNS", root / "config/private_sync_paths.txt"):
                got = set(pds.public_files())
            self.assertEqual(got, {k for k, v in files.items() if v})


def _run(cwd: Path, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


class PushDirectionTest(unittest.TestCase):
    """2026-12-06: 非公開側で PR マージした新しい版を、Mac の古い写しで戻さない。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        t = Path(self._tmp.name)
        self.remote, self.dst, self.other, self.pub = t / "remote.git", t / "private", t / "other", t / "pub"
        _run(t, "init", "-q", "--bare", "-b", "main", str(self.remote))
        _run(t, "clone", "-q", str(self.remote), str(self.dst))
        (self.dst / "README.md").write_text("r", encoding="utf-8")
        _run(self.dst, "add", "-A")
        _run(self.dst, "commit", "-q", "-m", "init")
        _run(self.dst, "push", "-q", "-u", "origin", "HEAD:main")
        _run(t, "clone", "-q", str(self.remote), str(self.other))
        self.pub.mkdir()
        _run(self.pub, "init", "-q")
        (self.pub / "config").mkdir()
        (self.pub / "config/private_sync_paths.txt").write_text("docs/x/\n", encoding="utf-8")
        (self.pub / "docs/x").mkdir(parents=True)
        self.posts: list[str] = []
        patches = [
            mock.patch.object(pds, "REPO", self.pub),
            mock.patch.object(pds, "PATTERNS", self.pub / "config/private_sync_paths.txt"),
            mock.patch.object(pds, "notify_hub", self.posts.append),
            mock.patch("builtins.print"),
            mock.patch.dict(os.environ, {"PRIVATE_DATA_REPO_DIR": str(self.dst),
                                         "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                                         "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}),
        ]
        for pt in patches:
            pt.start()
            self.addCleanup(pt.stop)
        self.addCleanup(self._tmp.cleanup)

    def mac(self, text: str | None = None, rel: str = "docs/x/f.md") -> str:
        if text is not None:
            (self.pub / rel).write_text(text, encoding="utf-8")
        return (self.pub / rel).read_text(encoding="utf-8")

    def pr_merge(self, text: str, rel: str = "docs/x/f.md") -> None:
        _run(self.other, "pull", "-q")
        (self.other / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.other / rel).write_text(text, encoding="utf-8")
        _run(self.other, "add", "-A")
        _run(self.other, "commit", "-q", "-m", "PR (#6)")
        _run(self.other, "push", "-q", "origin", "HEAD:main")

    def remote_text(self, rel: str = "docs/x/f.md") -> str:
        return _run(self.remote, "show", f"main:{rel}")

    def push(self) -> int:
        return pds.main(["push"])

    def test_mac_edit_goes_to_private(self) -> None:
        self.mac("v1")
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.remote_text(), "v1")
        self.mac("v2 mac")
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.remote_text(), "v2 mac")
        self.assertEqual(self.posts, [])

    def test_pr_update_is_not_reverted(self) -> None:
        self.mac("v1")
        self.push()
        self.pr_merge("v2 from PR")
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.mac(), "v2 from PR")  # Mac 側へ戻る
        self.assertEqual(self.remote_text(), "v2 from PR")
        self.assertEqual(self.push(), 0)  # 次の回も戻らない
        self.assertEqual(self.remote_text(), "v2 from PR")
        self.assertEqual(self.posts, [])

    def test_pr_update_without_base_uses_history(self) -> None:
        """基準の記録が無くても（直す前からの状態）、Mac 側が過去版なら非公開側を正とする（12/6 の事例）。"""
        self.pr_merge("v1 from PR #5")
        _run(self.dst, "pull", "-q")
        self.pr_merge("v2 from PR #6")
        self.mac("v1 from PR #5")
        pds.state_path(self.dst).unlink(missing_ok=True)
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.mac(), "v2 from PR #6")
        self.assertEqual(self.remote_text(), "v2 from PR #6")

    def test_both_changed_is_conflict_and_notified_once(self) -> None:
        self.mac("v1")
        self.push()
        self.pr_merge("v2 from PR")
        self.mac("v2 mac")
        head = _run(self.remote, "rev-parse", "main")
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.mac(), "v2 mac")  # どちらも残す
        self.assertEqual(self.remote_text(), "v2 from PR")
        self.assertEqual(_run(self.remote, "rev-parse", "main"), head)
        self.assertEqual(len(self.posts), 1)
        self.assertIn("docs/x/f.md", self.posts[0])
        self.push()
        self.assertEqual(len(self.posts), 1)  # 同じ衝突は1回だけ

    def test_unknown_without_base_is_conflict(self) -> None:
        self.pr_merge("from PR")
        self.mac("mac only")
        self.push()
        self.assertEqual(self.mac(), "mac only")
        self.assertEqual(self.remote_text(), "from PR")
        self.assertEqual(len(self.posts), 1)

    def test_mac_delete_keeps_private(self) -> None:
        self.mac("v1")
        self.push()
        (self.pub / "docs/x/f.md").unlink()
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.remote_text(), "v1")
        pds.main(["restore"])
        self.assertEqual(self.mac(), "v1")

    def test_pull_failure_copies_nothing(self) -> None:
        self.mac("v1")
        self.push()
        self.pr_merge("v2 from PR")
        (self.dst / "docs/x/f.md").write_text("local edit", encoding="utf-8")
        _run(self.dst, "commit", "-q", "-am", "local")  # 分岐させて ff できなくする
        self.mac("v3 mac")
        self.assertEqual(self.push(), 1)
        self.assertEqual(self.remote_text(), "v2 from PR")
        self.assertEqual(self.mac(), "v3 mac")
        self.assertEqual(len(self.posts), 1)


if __name__ == "__main__":
    unittest.main()
