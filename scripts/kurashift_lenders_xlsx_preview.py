#!/usr/bin/env python3
"""Read the source workbook without saving it; print counts only.

uv run --with openpyxl python -I scripts/kurashift_lenders_xlsx_preview.py <xlsx>
No DB writes, exports, names or notes in output. Used to review the one-time bootstrap.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path


def read_rows(path: Path) -> list[dict]:
    import openpyxl

    book = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        sheet = book["Sheet1"]
        # Fail closed if the two-level heading or column positions changed.
        if sheet.cell(2, 2).value != "銀行名等" or sheet.cell(3, 4).value != "アプローチ検討":
            raise ValueError("unexpected workbook headings")
        category = "bank"
        rows = []
        for cells in sheet.iter_rows():
            a, name, store, mark, case, note = [c.value for c in cells[:6]]
            if a in ("銀行", "信用金庫", "信用組合", "全国"):
                category = {"銀行": "bank", "信用金庫": "shinkin", "信用組合": "shinkumi", "全国": "national"}[a]
                continue
            if not name or name == "銀行名等" or a in ("金融機関", "金融機関コード", "コード"):
                continue
            if mark not in (None, "", "○", "〇", "△", "×", "後回し"):
                raise ValueError("unexpected approach marker")
            name = str(name).strip()
            code = str(a).strip() if a is not None else None
            identity = re.sub(r"[^a-zA-Z0-9_-]", "", code.lower()) if code else "lender_" + hashlib.sha1(name.encode()).hexdigest()[:12]
            display = name + "信用金庫" if category == "shinkin" and "信用" not in name else name
            rows.append({
                "id": identity, "code": code, "name": name, "display_name": display,
                "category": category,
                "approach": {"○": "yes", "〇": "yes", "△": "maybe", "×": "no", "後回し": "deferred"}.get(mark, "watch"),
                "case_report": case in ("○", "〇"), "matsuno_notes": str(note) if note else None,
                "store_page_label": str(store) if store else None,
                "active": True,
            })
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError("duplicate identity; review before import")
        return rows
    finally:
        book.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xlsx", type=Path)
    args = parser.parse_args()
    try:
        rows = read_rows(args.xlsx)
        print(json.dumps({"rows": len(rows), "approach_counts": dict(Counter(r["approach"] for r in rows)), "category_counts": dict(Counter(r["category"] for r in rows)), "writes": 0}))
    except Exception:
        raise SystemExit("Workbook validation failed; no data was written.") from None


if __name__ == "__main__":
    main()
