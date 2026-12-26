"""jarvis_repo_onedrive_mirror.sh の単体テスト（アイテム457）。仮の HOME の中だけで動かし、OneDrive には出ない。

cp は偽物で、名前に lock を含むファイルを「ロック」で失敗させる。zsh が無い環境では飛ばす。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "jarvis_repo_onedrive_mirror.sh"


class StaticTest(unittest.TestCase):
    def test_materialize_before_copy(self):
        body = SCRIPT.read_text(encoding="utf-8")
        self.assertLess(body.index('exec /usr/bin/python3 "$MATERIALIZE"'), body.index('"$CP" -pP'))


@unittest.skipUnless(shutil.which("zsh") and shutil.which("git"), "zsh か git が無い")
class RunTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.home = Path(self._td.name).resolve()
        self.repo = self.home / "git-repos"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        parent = self.home / "Library/CloudStorage/OneDrive-個人用/999_ドキュメント"
        parent.mkdir(parents=True)
        self.dest = parent / "git-repos_code_mirror"
        self.count = self.home / "count"
        self.cp = self.home / "fake_cp"

    def fake_cp(self, fail_times: int):
        """名前に lock を含む物は、1ファイルにつき fail_times 回だけロックで失敗する"""
        self.cp.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            case "$2" in
              *lock*)
                k="{self.count}_$(basename "$2")"
                n=$(cat "$k" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$k"
                if [ $n -le {fail_times} ]; then echo "cp: $3: Resource deadlock avoided" >&2; exit 1; fi;;
            esac
            exec /bin/cp "$@"
            """))
        self.cp.chmod(0o755)

    def run_mirror(self, locked: int, fail_times: int, **env):
        (self.repo / "a.txt").write_text("a")
        for i in range(locked):
            (self.repo / f"lock{i:02}.txt").write_text("x")
        self.fake_cp(fail_times)
        e = dict(os.environ, HOME=str(self.home), JARVIS_MIRROR_CP=str(self.cp), JARVIS_MIRROR_RETRY_WAIT="0", **env)
        if not shutil.which("stat") or os.uname().sysname != "Darwin":
            self.skipTest("macOS の stat が前提")
        return subprocess.run(["zsh", str(SCRIPT), "--apply"], env=e, capture_output=True, text=True, timeout=60)

    def test_retry_copies_all(self):
        r = self.run_mirror(12, 2)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(list(self.dest.glob("lock*.txt"))), 12)
        self.assertTrue((self.dest / ".jarvis_repo_mirror").exists())

    def test_many_locked_is_failure(self):
        r = self.run_mirror(12, 99)
        self.assertEqual(r.returncode, 1)
        self.assertIn("多すぎます: 12 件", r.stderr)
        self.assertTrue((self.dest / "a.txt").exists())
        self.assertFalse((self.dest / ".jarvis_repo_mirror").exists())

    def test_few_locked_is_ok(self):
        r = self.run_mirror(3, 99)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ロックで飛ばした: 3 件", r.stdout)

    def test_gives_up_when_failing_in_a_row(self):
        r = self.run_mirror(12, 99, JARVIS_MIRROR_GIVEUP_RUN="5")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(Path(f"{self.count}_lock11.txt").exists())  # 5件続けて失敗した後は試さない


if __name__ == "__main__":
    unittest.main()
