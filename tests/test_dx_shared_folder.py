"""互助会の共有フォルダーが、新旧どちらの置き場でも見つかる事を確かめる。"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEWS = ROOT / "dx_kyouyuu/03_outputs/ai_news_save"
sys.path.insert(0, str(NEWS))

from dx_shared_folder import find_in_shared_folder, folder_names  # noqa: E402

NEW, OLD = "互助会", "東海DX互助会 メンバー共有/DX互助会_共有フォルダ"
SUB = "05_knowledge/いけともAIニュース"


def make(home, name, drive="共有ドライブ"):
    p = home / "Library/CloudStorage/GoogleDrive-test" / drive / name / SUB
    p.mkdir(parents=True)
    return p


def test_names_new_first():
    assert folder_names() == [NEW, OLD]


@pytest.mark.parametrize("present,expected", [([OLD], OLD), ([NEW], NEW), ([OLD, NEW], NEW)])
def test_found_by_either_name(tmp_path, present, expected):
    made = {n: make(tmp_path, n) for n in present}
    assert find_in_shared_folder(SUB, home=tmp_path) == made[expected]


def test_new_name_without_contents_falls_back(tmp_path):
    old = make(tmp_path, OLD)
    (tmp_path / "Library/CloudStorage/GoogleDrive-test/共有ドライブ" / NEW).mkdir()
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
