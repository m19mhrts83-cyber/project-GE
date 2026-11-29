#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""オンライン専用（dataless）ファイルを読み書きできる状態にして、コマンドを起動する。

  macos_materialize_dataless.py <コマンドの絶対パス> [引数...]

Google ドライブ・OneDrive・Dropbox のオンライン専用ファイルを開くと、macOS は中身をダウンロードしてから渡す。
ただし launchd 配下のプロセスは既定でこの「実体化」が無効で、開いた瞬間に
`[Errno 11] Resource deadlock avoided` になる（ターミナルからは有効なので手では再現しない。2026-11-29）。
ここで自分のプロセスの方針を「有効」にして exec する。方針は exec 先と子プロセスに引き継がれる。
macOS 以外・設定できない場合も、コマンドはそのまま起動する。
"""

from __future__ import annotations

import ctypes
import os
import sys

# <sys/resource.h>
IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES = 3
IOPOL_SCOPE_PROCESS = 0
IOPOL_MATERIALIZE_DATALESS_FILES_ON = 2


def enable() -> bool:
    """このプロセス（と以後の子プロセス）で実体化を有効にする。できたら True。"""
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.setiopolicy_np(
            IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES,
            IOPOL_SCOPE_PROCESS,
            IOPOL_MATERIALIZE_DATALESS_FILES_ON,
        ) == 0
    except (OSError, AttributeError):
        return False


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: macos_materialize_dataless.py <command> [args...]", file=sys.stderr)
        return 64
    if not enable() and sys.platform == "darwin":
        print("# 注意: オンライン専用ファイルの実体化を有効にできなかった（そのまま続ける）", file=sys.stderr)
    os.execv(argv[0], argv)
    return 0  # execv は戻らない


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
