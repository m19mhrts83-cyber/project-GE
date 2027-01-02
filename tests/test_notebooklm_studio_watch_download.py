"""_watch_new_download が書き込み中のファイルを拾わないことの確認（架空のファイルだけ使う）。"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import jarvis_notebooklm_studio_run as m  # noqa: E402


def test_zero_byte_file_is_not_picked(tmp_path: Path) -> None:
    (tmp_path / "a.png").write_bytes(b"")
    assert m._watch_new_download([tmp_path], set(), timeout_sec=2) is None


def test_stable_file_is_picked(tmp_path: Path) -> None:
    f = tmp_path / "a.png"
    f.write_bytes(b"x" * 100)
    assert m._watch_new_download([tmp_path], set(), timeout_sec=10) == f


def test_growing_file_waits_until_complete(tmp_path: Path) -> None:
    f = tmp_path / "a.png"
    f.write_bytes(b"")

    def writer() -> None:
        with f.open("ab") as fh:
            for _ in range(4):
                time.sleep(0.6)
                fh.write(b"y" * 50)
                fh.flush()

    t = threading.Thread(target=writer)
    t.start()
    got = m._watch_new_download([tmp_path], set(), timeout_sec=15)
    t.join()
    assert got == f
    assert f.stat().st_size == 200


def test_crdownload_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "a.png.crdownload").write_bytes(b"z" * 10)
    assert m._watch_new_download([tmp_path], set(), timeout_sec=2) is None
