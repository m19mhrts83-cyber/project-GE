"""sync_to_git.sh が、timeout の道具の有る無しにかかわらず写せる事を確かめる。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLOUD = "Library/CloudStorage"
PAIRS = {
    f"{CLOUD}/OneDrive-個人用/215_神・大家さん倶楽部": "215_kamiooya",
    f"{CLOUD}/OneDrive-個人用/500_Obsidian": "500_obsidian",
    f"{CLOUD}/OneDrive-個人用/300_AIリスキリング講座(助成金活用）": "300_ai",
}
TOOLS = ["rsync", "date", "basename", "dirname", "cat", "sleep", "sh"]

pytestmark = pytest.mark.skipif(
    not (shutil.which("zsh") and shutil.which("rsync")), reason="zsh・rsync が無い"
)


@pytest.fixture
def home(tmp_path):
    for src, dst in PAIRS.items():
        (tmp_path / src).mkdir(parents=True)
        (tmp_path / src / "memo.md").write_text(dst)
        (tmp_path / "git-repos" / dst).mkdir(parents=True)
    return tmp_path


def run(home, *limiters, rsync=None, **env):
    """limiters だけが見える PATH で実行する。rsync に台本を渡すと、偽の rsync に差し替える。"""
    bin_dir = home / "bin"
    bin_dir.mkdir()
    for t in [*TOOLS, *limiters]:
        (bin_dir / t).symlink_to(shutil.which(t))
    if rsync:
        (bin_dir / "rsync").unlink()
        (bin_dir / "rsync").write_text(f"#!/bin/sh\n{rsync}\n")
        (bin_dir / "rsync").chmod(0o755)
    return subprocess.run(
        [shutil.which("zsh"), "-f", str(ROOT / "sync_to_git.sh")],
        env={"HOME": str(home), "PATH": str(bin_dir), "LANG": "C.UTF-8", **env},
        capture_output=True, text=True, timeout=30,
    )


LIMITERS = [(), pytest.param(("perl",), marks=pytest.mark.skipif(not shutil.which("perl"), reason="perl が無い")),
            pytest.param(("timeout",), marks=pytest.mark.skipif(not shutil.which("timeout"), reason="timeout が無い"))]


@pytest.mark.parametrize("limiters", LIMITERS)
def test_all_are_copied(home, limiters):
    out = run(home, *limiters)
    assert out.returncode == 0, out.stdout + out.stderr
    for dst in PAIRS.values():
        assert (home / "git-repos" / dst / "memo.md").read_text() == dst


@pytest.mark.parametrize("limiters", LIMITERS[1:])
def test_time_limit(home, limiters):
    out = run(home, *limiters, rsync="exec sleep 20", SYNC_TIMEOUT="1")
    assert out.returncode != 0
    assert out.stdout.count("1秒で打ち切り") == len(PAIRS)


def test_newer_git_file_is_kept(home):
    src = home / list(PAIRS)[0] / "memo.md"
    dst = home / "git-repos/215_kamiooya/memo.md"
    dst.write_text("git の新しい版")
    os.utime(src, (1_000_000_000, 1_000_000_000))
    run(home)
    assert dst.read_text() == "git の新しい版"


def test_failure_is_reported(home):
    out = run(home, rsync="echo 壊れています >&2; exit 12")
    assert out.returncode != 0
    assert out.stdout.count("同期できませんでした（終了コード 12）: 壊れています") == len(PAIRS)


def test_dx_shared_folder_is_not_copied(home):
    """互助会のメンバーの資料を、公開リポの作業フォルダーに入れない。"""
    src = home / CLOUD / "GoogleDrive-test/共有ドライブ/東海DX互助会 メンバー共有/DX互助会_共有フォルダ"
    src.mkdir(parents=True)
    (src / "member.md").write_text("x")
    (home / "git-repos/dx_kyouyuu").mkdir()
    out = run(home)
    assert out.returncode == 0 and "dx_kyouyuu" not in out.stdout
    assert not list((home / "git-repos/dx_kyouyuu").iterdir())
