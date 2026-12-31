"""Excel列番号 → 列記号。

どの列が何年の計画かは plan_layout.py が見出しから決める（年ごとに2列ずれるという数え方はやめた）。
"""

from __future__ import annotations


def num_to_col(num: int) -> str:
    """1 始まりの列番号を列記号へ。"""
    if num < 1:
        raise ValueError(f"column number must be >= 1: {num}")
    letters: list[str] = []
    while num:
        num, rem = divmod(num - 1, 26)
        letters.append(chr(rem + ord("A")))
    return "".join(reversed(letters))
