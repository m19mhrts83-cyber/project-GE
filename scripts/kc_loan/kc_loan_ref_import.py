"""手本の月次の表（rows.json）を kc_loan_items に source_type=ref_list で入れる。中身は表示しない。

使い方:
  python scripts/kc_loan/kc_loan_ref_import.py 2026-11 [--dry-run]
入力: <PRIVATE_DIR>/ref_src/<YYYY-MM>.rows.json（非公開の取得手順 → kc_loan_ref_parse.py が作る）
出力: 件数だけ。正規化した行は <PRIVATE_DIR>/ref_norm/<YYYY-MM>.json に保存（非公開）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kc_loan_lib as L  # noqa: E402


def normalize(month: str, rows: list[dict], run_id: str) -> list[dict]:
    out = []
    for i, r in enumerate(rows, 1):
        lender_raw = r.get("lender", "")
        key, branch, guar = L.split_lender(lender_raw)
        amin, amax, areason = L.parse_amount(r.get("amount", ""))
        rmin, rmax, rreason = L.parse_rate(r.get("rate", ""))
        tmin, tmax, treason = L.parse_term(r.get("term", ""))
        note = L.scrub(r.get("note"))
        unknown = {k: v for k, v in {"loan_amount_jpy": areason, "rate_pct": rreason, "term_months": treason}.items() if v}
        row = {
            "schema_version": L.SCHEMA_VERSION, "source_type": "ref_list", "source_ref": f"ref:{month}#r{i}", "item_no": i,
            "video_sec": L.hms_to_sec(r.get("time")), "info_month": f"{month}-01", "cycle_month": f"{month}-01",
            "category": L.nfkc(r.get("kubun")).replace("区分", "") or key, "lender_type": L.lender_type_of(key or lender_raw),
            "lender_key": key or None, "lender_branch": branch, "guarantor": guar,
            "loan_amount_jpy_min": amin, "loan_amount_jpy_max": amax, "rate_pct_min": rmin, "rate_pct_max": rmax,
            "term_months_min": tmin, "term_months_max": tmax, "loan_purpose": L.purpose_of(r.get("purpose", "")),
            "info_kind": L.info_kind_of(note or "", amin, amax, r.get("section")),
            "pref_code": L.pref_of(note or ""), "note": note,
            "field_sources": {"video_sec": "ref_list の時刻（動画の時刻。資料によってはページ）", "raw": {
                "amount": L.nfkc(r.get("amount")), "rate": L.nfkc(r.get("rate")), "term": L.nfkc(r.get("term")),
                "purpose": L.nfkc(r.get("purpose")), "lender": L.nfkc(lender_raw), "time": L.nfkc(r.get("time"))}},
            "unknown_reasons": unknown, "extract_run_id": run_id, "is_test": False,
        }
        row["addr_precision"] = "pref" if row["pref_code"] else None
        row["content_hash"] = L.content_hash(row)
        out.append(row)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("month")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    src = L.PRIVATE_DIR / "ref_src" / f"{a.month}.rows.json"
    rows = json.loads(src.read_text())
    run_id = f"loan-ref_list-{a.month}-{datetime.now(timezone.utc):%Y%m%dT%H%M}"
    items = normalize(a.month, rows, run_id)
    bad = [(it["item_no"], L.validate(it)) for it in items if L.validate(it)]
    L.write_private(L.PRIVATE_DIR / "ref_norm" / f"{a.month}.json", items)
    print(f"{a.month}: rows={len(items)} invalid={len(bad)}", [b[1] for b in bad][:5])
    if a.dry_run or bad:
        return 1 if bad else 0
    sb = L.jarvis_client()
    sb.rpc("kc_loan_add_run", {"p": {"run_id": run_id, "source_type": "ref_list", "cycle_month": f"{a.month}-01",
                                     "prompt_version": L.RULES_VERSION, "model": "program:ref_parse",
                                     "targets": len(rows), "extracted": len(items)}}).execute()
    n = sb.rpc("kc_loan_add_items", {"rows": items}).execute().data
    print(f"{a.month}: inserted={n} run_id={run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
