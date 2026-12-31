#!/usr/bin/env python3
"""Zaim の年度明細 CSV → ライフプラン用の年間サマリー CSV（費目別の収入・支出と αβγδ の印）。

税フォルダの各年度に置いてある zaim_lifeplan_summary.py と同じ集計（「集計に含めない」と
カテゴリが空・「-」の行を除く。重複は除かない）で、最後に「印」の列を足したもの。
もとの版は印を落とすので、画面が費目名から区分を推測していた。

使い方:
  python3 scripts/jarvis_zaim_lifeplan_summary.py <税フォルダ>/2026年度/Zaim.2026年度.csv
  python3 scripts/jarvis_zaim_lifeplan_summary.py <CSV> --dry-run   # 件数だけ。何も書かない

出力: 明細と同じフォルダの Zaim_ライフプラン_サマリー_<年度>.csv（--output で変えられる）。
金額は画面（標準出力）に出さない。

テスト: scripts/tests/test_jarvis_zaim_lifeplan_summary.py（架空の CSV だけ）
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_kurashift_abg import MARK_COLUMN, marks_from_zaim_csv, split_mark  # noqa: E402

HEADER = ["カテゴリ", "収入（円）", "支出（円）", "収支（収入－支出）（円）", MARK_COLUMN]
REQUIRED = ("カテゴリ", "収入", "支出", "集計の設定")


def natural_key(s: str) -> list[tuple[int, int, str]]:
    """「2C」が「10.1C」より前に来る並び。"""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", s) if t]


def amount(raw: str | None) -> float:
    try:
        return float((raw or "").strip().replace(",", "") or 0)
    except ValueError:
        return 0.0


def summarize(csv_path: Path) -> list[list[str]]:
    totals: dict[str, list[float]] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"CSVに必要な列がありません: {', '.join(missing)}")
        for row in reader:
            _mark, name = split_mark(row.get("カテゴリ"))
            if not name or name == "-" or (row.get("集計の設定") or "").strip() == "集計に含めない":
                continue
            t = totals.setdefault(name, [0.0, 0.0])
            t[0] += amount(row.get("収入"))
            t[1] += amount(row.get("支出"))
    if not totals:
        raise SystemExit("集計対象のデータがありません。")
    marks = marks_from_zaim_csv(csv_path)

    def line(name: str, inc: float, exp: float, mark: str) -> list[str]:
        return [name, str(round(inc)), str(round(exp)), str(round(inc - exp)), mark]

    rows = [line(n, *totals[n], marks.get(n, "")) for n in sorted(totals, key=natural_key)]
    grand = [sum(t[i] for t in totals.values()) for i in (0, 1)]
    return [*rows, [], line("合計", grand[0], grand[1], "")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Zaim 年度明細 → ライフプラン用サマリー（印つき）")
    ap.add_argument("csv", type=Path)
    ap.add_argument("--output", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true", help="件数だけ出して何も書かない")
    args = ap.parse_args(argv)
    if not args.csv.is_file():
        raise SystemExit(f"ファイルが見つかりません: {args.csv}")

    rows = summarize(args.csv)
    body = rows[:-2]
    label = args.csv.stem.removeprefix("Zaim.")
    out = args.output or args.csv.parent / f"Zaim_ライフプラン_サマリー_{label}.csv"
    marked = sum(1 for r in body if r[4])
    print(f"費目 {len(body)} 件（印あり {marked}・印なし {len(body) - marked}）")
    if args.dry_run:
        print("dry-run: 書いていません")
        return 0
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f"サマリーを保存しました: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
