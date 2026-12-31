"""互助会の共有フォルダーが、新旧どちらの名前でも見つかる事を確かめる。"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEWS = ROOT / "dx_kyouyuu/03_outputs/ai_news_save"
sys.path.insert(0, str(NEWS))

from dx_shared_folder import find_in_shared_folder, folder_names  # noqa: E402

NEW, OLD = "資料ライブラリ", "DX互助会_共有フォルダ"
SUB = "05_knowledge/いけともAIニュース"


def make(home, name, drive="共有ドライブ/東海DX互助会 メンバー共有"):
    p = home / "Library/CloudStorage/GoogleDrive-test" / drive / name / SUB
    p.mkdir(parents=True)
    return p


def sync(home, *args):
    env = {**os.environ, "HOME": str(home)}
    return subprocess.run(["zsh", "-f", str(ROOT / "sync_to_git.sh"), *args], env=env, capture_output=True, text=True)


def test_names_new_first():
    assert folder_names() == [NEW, OLD]


@pytest.mark.parametrize("present,expected", [([OLD], OLD), ([NEW], NEW), ([OLD, NEW], NEW)])
def test_found_by_either_name(tmp_path, present, expected):
    made = {n: make(tmp_path, n) for n in present}
    assert find_in_shared_folder(SUB, home=tmp_path) == made[expected]


def test_new_name_without_contents_falls_back(tmp_path):
    old = make(tmp_path, OLD)
    (old.parents[2] / NEW).mkdir()
    assert find_in_shared_folder(SUB, home=tmp_path) == old


def test_my_drive_copy_is_not_used(tmp_path):
    make(tmp_path, OLD, drive="マイドライブ")
    assert not find_in_shared_folder(SUB, home=tmp_path).exists()


def test_missing_names_file_does_not_crash(tmp_path):
    assert not find_in_shared_folder(SUB, home=tmp_path, names_file=tmp_path / "none.txt").exists()


@pytest.mark.parametrize("name", [OLD, NEW])
def test_index_script_uses_it(tmp_path, name):
    made = make(tmp_path, name)
    code = "import build_image_index as b; print(b.DEFAULT_BASE)"
    out = subprocess.run([sys.executable, "-c", code], cwd=NEWS, capture_output=True, text=True,
                         env={**os.environ, "HOME": str(tmp_path), "PYTHONIOENCODING": "utf-8"})
    assert out.stdout.strip() == str(made), out.stderr


@pytest.mark.skipif(not shutil.which("zsh"), reason="zsh が無い")
@pytest.mark.parametrize("present,expected", [([OLD], OLD), ([NEW], NEW), ([OLD, NEW], NEW), ([], None)])
def test_sync_check(tmp_path, present, expected):
    for n in present:
        make(tmp_path, n)
    out = sync(tmp_path, "--check")
    assert out.returncode == 0, out.stderr
    found = [line for line in out.stdout.splitlines() if line.startswith("✓")]
    if expected:
        assert len(found) == 1 and found[0].endswith(f"/{expected}/")
    else:
        assert not found


@pytest.mark.skipif(not (shutil.which("zsh") and shutil.which("rsync")), reason="zsh・rsync が無い")
def test_sync_does_not_overwrite_programs(tmp_path):
    """Drive に残る古い写しで、git 側のプログラムを上書きしない。"""
    root = make(tmp_path, NEW).parents[1]
    (root / "03_outputs/ai_news_save").mkdir(parents=True)
    (root / "03_outputs/ai_news_save/x.py").write_text("old copy")
    (root / "03_outputs/note.md").write_text("note")
    dst = tmp_path / "git-repos/dx_kyouyuu"
    (dst / "03_outputs/ai_news_save").mkdir(parents=True)
    (dst / "03_outputs/ai_news_save/x.py").write_text("git")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gtimeout").write_text('#!/bin/sh\nshift\nexec "$@"\n')
    (fake / "gtimeout").chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{fake}:{os.environ['PATH']}"}
    subprocess.run(["zsh", "-f", str(ROOT / "sync_to_git.sh")], env=env, check=True, capture_output=True)
    assert (dst / "03_outputs/note.md").read_text() == "note"
    assert (dst / "03_outputs/ai_news_save/x.py").read_text() == "git"
