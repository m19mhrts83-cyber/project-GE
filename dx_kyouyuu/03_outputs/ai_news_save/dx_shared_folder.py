"""互助会の共有フォルダー（共有ドライブの中）の場所を探す。

フォルダーの名前は config/dx_shared_folder_names.txt に上から順に書いてある。
新しい名前で見つからなければ、古い名前で探す。
"""

from __future__ import annotations

from pathlib import Path

NAMES_FILE = Path(__file__).resolve().parents[3] / "config/dx_shared_folder_names.txt"
# 個人のマイドライブに同名の古いフォルダがあるため、共有ドライブの中だけを探す
SHARED_DRIVE = "共有ドライブ/東海DX互助会 メンバー共有"


def folder_names(names_file: Path = NAMES_FILE) -> list[str]:
    try:
        lines = names_file.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:  # このフォルダだけを写して使う時（保存先は環境変数・引数で渡す）
        return []
    return [s for s in (line.strip() for line in lines) if s and not s.startswith("#")]


def find_in_shared_folder(sub: str, home: Path | None = None, names_file: Path = NAMES_FILE) -> Path:
    """共有フォルダーの中の sub の場所。見つからない時は、存在しないパスを返す（呼ぶ側が止める）。"""
    cloud = (home or Path.home()) / "Library/CloudStorage"
    names = folder_names(names_file)
    for name in names:
        for hit in sorted(cloud.glob(f"GoogleDrive-*/{SHARED_DRIVE}/{name}/{sub}")):
            if hit.is_dir():
                return hit
    return cloud / SHARED_DRIVE / (names[0] if names else "名前の設定なし") / sub
