#!/usr/bin/env python3
"""Numbers アプリを開かずに .numbers を読む（numbers-parser を使う。ファイルには書かない）。

numbers-parser は protobuf などの版を上げるので、ふだんの venv には入れず、専用の venv で子プロセスとして動かす。

準備（Mac で1回だけ）:
  uv venv --python 3.11 ~/.venvs/numbers-parser
  uv pip install --python ~/.venvs/numbers-parser/bin/python numbers-parser==4.23.2

Python の選び方: 環境変数 KURASHIFT_NUMBERS_PYTHON → ~/.venvs/numbers-parser/bin/python
読めないもの: 古い形式（2018年ごろの版）。UnreadableNumbers で知らせる。

返す文字は、Numbers アプリを AppleScript で読んだ時とそろえる:
  - 結合したセルは、どのセルも左上の値になる
  - 日付は「2026年1月1日 木曜日 0:00:00」
  - 数は桁を省かずに出す（AppleScript は 1.2E+4 の形。数としては同じ）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_PYTHON = "~/.venvs/numbers-parser/bin/python"
# 4.16 は今の Numbers が保存したファイルの結合セルを読めない（見出しが空になる）
MIN_VERSION = (4, 23)
SETUP_HINT = (
    "Numbers を開かずに読む部品（numbers-parser 4.23 以上）がありません。次を1回だけ実行してください:\n"
    "  uv venv --python 3.11 ~/.venvs/numbers-parser\n"
    "  uv pip install --python ~/.venvs/numbers-parser/bin/python numbers-parser==4.23.2\n"
    "別の場所の Python を使う時は KURASHIFT_NUMBERS_PYTHON。Numbers の画面を開いて読む時は --reader app"
)
WEEKDAYS = "月火水木金土日"
DATE_KEY = "date"


class UnreadableNumbers(RuntimeError):
    """このファイルは読めない（古い形式・壊れている）。"""


# ----- 子プロセス側（numbers-parser がある Python で動く） -----


def _plain(value: Any) -> Any:
    """JSON にできる形へ。日付だけ印を付ける。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return {DATE_KEY: value.isoformat()}
    return str(value)


def _range_bounds(ref: str) -> tuple[int, int, int, int]:
    """「B2:C4」→ (1, 1, 3, 2)。行・列とも 0 始まり。"""
    def one(cell: str) -> tuple[int, int]:
        letters = cell.rstrip("0123456789")
        col = 0
        for ch in letters:
            col = col * 26 + ord(ch) - 64
        return int(cell[len(letters):]) - 1, col - 1

    first, _, last = ref.replace("$", "").partition(":")
    return (*one(first), *one(last or first))


def table_to_plain(table: Any) -> dict:
    cells = [[_plain(table.cell(r, c).value) for c in range(table.num_cols)] for r in range(table.num_rows)]
    for ref in table.merge_ranges:
        r0, c0, r1, c1 = _range_bounds(ref)
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                cells[r][c] = cells[r0][c0]
    return {"name": table.name, "cells": cells}


def document_to_plain(doc: Any) -> dict:
    return {"sheets": [{"name": s.name, "tables": [table_to_plain(t) for t in s.tables]} for s in doc.sheets]}


def child_main(path: str) -> int:
    import warnings

    warnings.filterwarnings("ignore")
    from numbers_parser import Document

    try:
        doc = document_to_plain(Document(path))
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 4
    json.dump(doc, sys.stdout, ensure_ascii=False)
    return 0


# ----- 呼ぶ側 -----


def reader_python() -> Path:
    return Path((os.environ.get("KURASHIFT_NUMBERS_PYTHON") or "").strip() or DEFAULT_PYTHON).expanduser()


def version_ok(text: str) -> bool:
    parts = text.strip().split(".")[:2]
    return len(parts) == 2 and all(p.isdigit() for p in parts) and tuple(map(int, parts)) >= MIN_VERSION


def require_available() -> None:
    """読む前に確かめる。無ければ準備のしかたを出して止まる。"""
    py = reader_python()
    if py.is_file():
        code = "import numbers_parser; from importlib.metadata import version; print(version('numbers-parser'))"
        proc = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=120)
        if proc.returncode == 0 and version_ok(proc.stdout):
            return
    raise SystemExit(SETUP_HINT)


@lru_cache(maxsize=None)
def _load(path: str, _mtime_ns: int, _size: int) -> dict:
    proc = subprocess.run(
        [str(reader_python()), str(Path(__file__).resolve()), path], capture_output=True, text=True, timeout=300
    )
    if proc.returncode != 0:
        lines = proc.stderr.strip().splitlines()
        raise UnreadableNumbers(lines[-1] if lines else f"rc={proc.returncode}")
    return json.loads(proc.stdout)


def load(path: Path) -> dict:
    st = path.stat()
    return _load(str(path), st.st_mtime_ns, st.st_size)


def list_sheets(path: Path) -> list[str]:
    return [s["name"] for s in load(path)["sheets"]]


def _tables(path: Path, sheet: str) -> list[dict]:
    for s in load(path)["sheets"]:
        if s["name"] == sheet:
            return s["tables"]
    raise RuntimeError(f"シートがありません: {sheet}")


def list_tables(path: Path, sheet: str) -> list[str]:
    return [t["name"] for t in _tables(path, sheet)]


def _cells(path: Path, sheet: str, table: str) -> list[list[Any]]:
    for t in _tables(path, sheet):
        if t["name"] == table:
            return t["cells"]
    raise RuntimeError(f"表がありません: {sheet} / {table}")


def _as_datetime(value: Any) -> datetime | None:
    return datetime.fromisoformat(value[DATE_KEY]) if isinstance(value, dict) else None


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(float(value))
    d = _as_datetime(value)
    if d:
        return f"{d.year}年{d.month}月{d.day}日 {WEEKDAYS[d.weekday()]}曜日 {d.hour}:{d:%M:%S}"
    return " ".join(str(value).splitlines())


def header_text(value: Any) -> str:
    """見出し。日付は plan_layout.detect_layout が読む「@M<月>」、文字は1行目だけ。"""
    d = _as_datetime(value)
    if d:
        return f"@M{d.month}"
    lines = value.splitlines() if isinstance(value, str) else [cell_text(value)]
    return lines[0] if lines else ""


def dump_table(path: Path, sheet: str, table: str, *, max_cols: int = 90, max_rows: int = 250) -> dict:
    """表の生の中身。applescript_dump_table と同じ形。"""
    cells = [row[:max_cols] for row in _cells(path, sheet, table)[:max_rows]]
    return {
        "row_count": len(cells),
        "col_count": len(cells[0]) if cells else 0,
        "grid": [{"r": i, "cells": [cell_text(v) for v in row]} for i, row in enumerate(cells, start=1)],
    }


def extract_plan(
    path: Path, sheet: str, table: str, years: list[int], exact: dict[str, str], skip_patterns: list[str]
) -> Any:
    """numbers_budget_extract.extract_plan と同じ結果を、Numbers を開かずに作る。"""
    from numbers_budget_extract import CATEGORY_COL, DATA_START_ROW, plan_from_rows
    from plan_layout import detect_layout

    cells = _cells(path, sheet, table)
    layout = detect_layout([header_text(v) for v in cells[0]])
    cols = [*layout.month_cols, *(layout.annual_cols[y] for y in sorted(layout.annual_cols))]
    label_col = _range_bounds(f"{CATEGORY_COL}1")[1]
    raw = [
        (i, cell_text(row[label_col]), [cell_text(row[c]) for c in cols])
        for i, row in enumerate(cells[DATA_START_ROW - 1:], start=DATA_START_ROW)
    ]
    return plan_from_rows(raw, layout, years, exact, skip_patterns)


if __name__ == "__main__":
    raise SystemExit(child_main(sys.argv[1]))
