"""Claude Code が読んで書いた抜き出し（TSV・非公開フォルダ）を kc_loan_items に入れる。中身は表示しない。

TSV の列: sec  lender  amount  rate  term  purpose  note  evidence(comment_id をカンマ区切り)  area
  video は sec＝動画全体の秒。forum は sec を空にして evidence の1件目を comment_id にする。
使い方:
  python scripts/kc_loan/kc_loan_extract_import.py --month 2026-11 --source video --tsv <path> \
      --video-id <vimeo id> --ks-id <knowledge_sources.id> --rules kc-loan-rules/2 [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kc_loan_lib as L  # noqa: E402


def load_tsv(path: Path) -> list[dict]:
    cols = ["sec", "lender", "amount", "rate", "term", "purpose", "note", "evidence", "area"]
    out = []
    with path.open() as f:
        for rec in csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter="\t"):
            rec += [""] * (len(cols) - len(rec))
            out.append(dict(zip(cols, rec)))
    return out


def build(a, recs: list[dict], run_id: str) -> list[dict]:
    rows = []
    for i, r in enumerate(recs, 1):
        key, branch, guar = L.split_lender(r["lender"])
        amin, amax, ar = L.parse_amount(r["amount"])
        rmin, rmax, rr = L.parse_rate(r["rate"])
        tmin, tmax, tr = L.parse_term(r["term"])
        ev = [e.strip() for e in r["evidence"].split(",") if e.strip()]
        note = L.scrub(r["note"])
        sec = int(r["sec"]) if r["sec"].strip().isdigit() else None
        ref = f"vimeo:{a.video_id}@{sec}" if a.source == "video" else (ev[0] if ev else f"forum:{a.month}#{i}")
        row = {
            "schema_version": L.SCHEMA_VERSION, "source_type": a.source, "source_ref": ref, "item_no": i,
            "comment_id": ev[0] if a.source == "forum" and ev else None,
            "knowledge_source_id": a.ks_id if a.source == "video" else None, "video_sec": sec,
            "evidence_comment_ids": ev if a.source == "video" else [], "info_month": f"{a.month}-01", "cycle_month": f"{a.month}-01",
            "category": key, "lender_type": L.lender_type_of(key or r["lender"]), "lender_key": key or None,
            "lender_branch": branch, "guarantor": guar, "loan_amount_jpy_min": amin, "loan_amount_jpy_max": amax,
            "rate_pct_min": rmin, "rate_pct_max": rmax, "term_months_min": tmin, "term_months_max": tmax,
            "loan_purpose": L.purpose_of(r["purpose"]), "info_kind": L.info_kind_of(note or "", amin, amax, None),
            "pref_code": L.pref_of(r["area"] + " " + (note or "")), "note": note,
            "field_sources": {"raw": {k: L.nfkc(r[k]) for k in ["lender", "amount", "rate", "term", "purpose"]},
                              "values_from": "evidence_comment_ids" if ev else "transcript"},
            "unknown_reasons": {k: v for k, v in {"loan_amount_jpy": ar, "rate_pct": rr, "term_months": tr}.items() if v},
            "extract_run_id": run_id, "is_test": a.test,
        }
        row["addr_precision"] = "pref" if row["pref_code"] else None
        row["content_hash"] = L.content_hash(row)
        rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", required=True)
    ap.add_argument("--source", choices=["video", "forum"], required=True)
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--video-id", default="")
    ap.add_argument("--ks-id", type=int)
    ap.add_argument("--rules", default=L.RULES_VERSION)
    ap.add_argument("--model", default="claude-code")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    recs = load_tsv(Path(a.tsv).expanduser())
    tag = a.rules.split("/")[-1]
    run_id = f"loan-{a.source}-{a.month}-r{tag}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}"
    rows = build(a, recs, run_id)
    bad = [(r["item_no"], L.validate(r)) for r in rows if L.validate(r)]
    print(f"{a.month} {a.source}: rows={len(rows)} invalid={len(bad)}", [b[1] for b in bad][:5])
    if a.dry_run or bad:
        return 1 if bad else 0
    sb = L.jarvis_client()
    sb.rpc("kc_loan_add_run", {"p": {"run_id": run_id, "source_type": a.source, "cycle_month": f"{a.month}-01",
                                     "prompt_version": a.rules, "model": a.model, "targets": len(recs),
                                     "extracted": len(rows), "is_test": a.test}}).execute()
    n = sb.rpc("kc_loan_add_items", {"rows": rows}).execute().data
    print(f"inserted={n} run_id={run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
