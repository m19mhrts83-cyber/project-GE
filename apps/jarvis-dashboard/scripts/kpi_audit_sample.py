#!/usr/bin/env python3
"""監査の道具（PR #1727）の架空の13場面の出力を、画面の形（lib/kpiAuditSample.json）にする。本番の記録は読まない。

  python3 apps/jarvis-dashboard/scripts/kpi_audit_sample.py <PR #1727 の scripts/ の場所> <出力先>
"""
import json
import sys
from pathlib import Path

src = Path(sys.argv[1])
sys.path.insert(0, str(src))
import jarvis_audit_events as audit  # noqa: E402

# 架空の時刻。元の場面の時刻は未来の日付なので、画面には過去の固定の時刻を出す
SAMPLE_READ_AT = "2026-12-01T10:59:00+09:00"
findings, sources = [], {}
for f in sorted((src / "tests" / "fixtures" / "audit_events").glob("*.jsonl")):
    rows = audit.load(f)
    result = audit.judge(rows)
    findings += [{"id": x["id"], "verdict": x["verdict"], "rule": x["rule"],
                  "evidence": [{"key": k, "href": None} for k in x["evidence"]], "owner": None, "status": None}
                 for x in result["findings"]]
    unknown = {k for x in result["findings"] if x["verdict"] == audit.UNKNOWN for k in x["evidence"]}
    for r in rows:
        if r["record"] == "source":
            s = sources.setdefault(r["source"], {"source": r["source"], "ok": True, "judged": 0, "total": 0, "last_read_at": None})
            if r.get("ok"):
                s["last_read_at"] = SAMPLE_READ_AT
            else:
                s["ok"] = False
        elif r["record"] == "event" and r["source"] in sources:
            sources[r["source"]]["total"] += 1
            sources[r["source"]]["judged"] += r["event_key"] not in unknown

out = {"sample": True, "sources": sorted(sources.values(), key=lambda s: s["source"]), "findings": findings}
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print({v: sum(x["verdict"] == v for x in findings) for v in (audit.OK, audit.SUSPECT, audit.UNKNOWN)}, len(out["sources"]), "記録元")
