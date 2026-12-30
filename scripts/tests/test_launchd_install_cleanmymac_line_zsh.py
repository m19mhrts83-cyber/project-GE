#!/usr/bin/env python3
"""zsh の launchd 登録スクリプトの CleanMyMac の確認の行が、実際に走るかを確かめる。

zsh には BASH_SOURCE が無く、set -u では登録の直後に止まっていた。
登録そのものは動かさない（git・launchctl・worktree を触らない）。各スクリプトから
「置き場を求める行」と「確認の行」だけを抜き出し、仮のリポの同じ場所に置いて実行する。
sh で呼ぶ案内があるスクリプトもあるので、zsh と Mac の sh（bash の posix モード。Ubuntu の dash ではない）で走らせる。
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHECK = "launchd_cleanmymac_check.sh"
DIR_DEF = re.compile(r"^(SCRIPT_DIR|REPO_DIR)=")


def zsh_installers():
    for p in sorted([*REPO.glob("launchd/install_*.sh"), *REPO.glob("scripts/install_*.sh")]):
        text = p.read_text(encoding="utf-8")
        if "zsh" in text.partition("\n")[0] and CHECK in text:
            yield p, text.splitlines()


@unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
class CleanMyMacLineTest(unittest.TestCase):
    def test_check_line_runs(self):
        found = list(zsh_installers())
        self.assertGreater(len(found), 60)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve() / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "launchd").mkdir()
            shutil.copy(REPO / "scripts" / CHECK, repo / "scripts" / CHECK)
            (repo / "launchd" / "cleanmymac_excluded.txt").write_text("", encoding="utf-8")
            for path, lines in found:
                defs = [line for line in lines if DIR_DEF.match(line)]
                calls = [line.strip() for line in lines if CHECK in line and line.strip().startswith("bash ")]
                script = repo / path.relative_to(REPO)
                script.write_text("\n".join(
                    ["set -euo pipefail", "LABEL=com.example.test", "RETRY_LABEL=com.example.retry", *defs, *calls]
                ) + "\n", encoding="utf-8")
                for shell in (["zsh", "-f"], ["bash", "--posix"]):  # bash --posix は Mac の sh と同じ
                    with self.subTest(script=path.name, shell=shell[0]):
                        r = subprocess.run([*shell, str(script)], capture_output=True, text=True, timeout=30,
                                           cwd=tmp, env={"HOME": tmp, "PATH": os.environ["PATH"]})
                        self.assertEqual((r.returncode, r.stderr), (0, ""))
                        self.assertEqual(r.stdout.count("CleanMyMac の除外に未登録"), len(calls))
                        self.assertGreater(len(calls), 0)


if __name__ == "__main__":
    unittest.main()
