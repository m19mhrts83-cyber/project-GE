"""Evidence-bound conversion to the unchanged scorecard v2 and ledger preview."""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from .. import paper_ledger, scorecard
from .model import digest, stamp


def standalone(current, previous):
    """Cumulative difference only within identical year, unit and accounting scope."""
    for key in ("period_start", "unit", "currency", "scope", "accounting", "kind", "metric"):
        if current[key] != previous[key]:
            raise ValueError("Incomparable cumulative facts")
    if current["basis"] not in ("累計", "通期") or previous["basis"] != "累計":
        raise ValueError("Cumulative periods required")
    days = (date.fromisoformat(current["period_end"]) - date.fromisoformat(previous["period_end"])).days
    if not 65 <= days <= 110:
        raise ValueError("Irregular or non-quarterly period")
    return {**current, "value": str(Decimal(current["value"]) - Decimal(previous["value"])),
            "basis": "単四半期", "period_start": (date.fromisoformat(previous["period_end"]) + timedelta(days=1)).isoformat(),
            "available_at": max(current["available_at"], previous["available_at"]),
            "input_ids": [current["id"], previous["id"]]}


def score_input(repo, identity, period_end, asof):
    c = repo.universe.resolve(identity)
    rows = repo.facts_asof(identity, asof)
    rows = [r for r in rows if r["scope"] == "consolidated" and r["kind"] == "実績"]
    inp = {"symbol": c["symbol"], "period": period_end, "company_type": c["company_type"],
           "provenance": {}, "valuation": {}}

    def select(metric, end, basis=None):
        choices = [r for r in rows if r["metric"] == metric and r["period_end"] == end and (basis is None or r["basis"] == basis)]
        if not choices:
            return None
        latest = max(r["available_at"] for r in choices)
        choices = [r for r in choices if r["available_at"] == latest]
        if any(r["status"] != "verified" for r in choices):
            return None
        if len(set((r["value"], r["unit"], r["period_start"], r["accounting"], r["basis"]) for r in choices)) != 1:
            return None  # conflicting tags or contexts require review
        return choices[0]

    def metric(key, value, evidence, **extra):
        inp[key] = {"value": float(value), "basis": evidence[0]["basis"], "kind": "実績",
                    "one_off": " / ".join(r["one_off"] for r in evidence if r["one_off"]),
                    "page": " | ".join(r["source_url"] + "#" + r["page"] for r in evidence), **extra}
        inp["provenance"][key] = [{k: r[k] for k in ("id", "filing_id", "tag", "page", "unit", "period_start", "period_end", "available_at", "retrieved_at", "raw_hash")} for r in evidence]

    ni, cfo, cfi = [select(m, period_end, "通期") for m in ("net_income", "cfo", "cfi")]
    # Annual FCF avoids mixing interim net income with annual cash flow.
    def comparable(values):
        return all(values) and len(set(tuple(v[k] for k in ("unit", "currency", "period_start", "period_end", "scope", "accounting")) for v in values)) == 1

    if comparable([ni, cfo, cfi]):
        metric("fcf", Decimal(cfo["value"]) + Decimal(cfi["value"]), [ni, cfo, cfi], net_income=float(ni["value"]))
    # ROE requires an annual numerator and beginning/end equity of the same scope.
    if ni:
        eq_end = select("equity", period_end, "時点")
        eq_start = select("equity", (date.fromisoformat(ni["period_start"]) - timedelta(days=1)).isoformat(), "時点")
        if eq_end and eq_start and all(e["unit"] == ni["unit"] and e["accounting"] == ni["accounting"] for e in (eq_end, eq_start)):
            denominator = (Decimal(eq_end["value"]) + Decimal(eq_start["value"])) / 2
            if denominator > 0:
                metric("roe", Decimal(ni["value"]) / denominator * 100, [ni, eq_end, eq_start])
    # Direct, reviewed derived facts are useful for company-specific IR mappings.
    for key in ("roe", "sales_yoy_pct", "margin_change_pt"):
        direct = select(key, period_end)
        if direct:
            metric(key, direct["value"], [direct])
    # Textual guidance and dividend policy cannot be inferred from a missing tag.
    # A reviewed mapping can carry v2 fields in metadata, with evidence preserved.
    for key in ("guidance", "dividend"):
        direct = select(key, period_end)
        if direct:
            data = json.loads(direct["metadata"]).get("score_fields")
            if data:
                inp[key] = {**data, "basis": direct["basis"], "kind": direct["kind"], "one_off": direct["one_off"], "page": direct["source_url"] + "#" + direct["page"]}
                inp["provenance"][key] = [direct["id"]]
    return inp


def save_score(repo, identity, period_end, scored_at):
    c = repo.universe.resolve(identity)
    scored_at = stamp(scored_at)
    inp = score_input(repo, identity, period_end, scored_at)
    card = scorecard.score_card(inp)
    result = {**card.to_dict(), "cheap": "保留", "shelf": scorecard.shelf(card.band, None, "保留", card.dividend_cut)}
    fid = repo.db.execute("SELECT id FROM filings WHERE company_id=? AND period_end=? AND available_at<=? ORDER BY available_at DESC LIMIT 1", (c["company_id"], period_end, scored_at)).fetchone()
    if fid is None:
        return {"input": inp, "result": result, "scorecard_id": None}
    key = digest([inp, scored_at, "v2"])
    with repo.db:
        repo.db.execute("INSERT OR IGNORE INTO scorecards VALUES (?,?,?,?,?)", (key, fid[0], scored_at, json.dumps(inp, ensure_ascii=False), json.dumps(result, ensure_ascii=False)))
    return {"input": inp, "result": result, "scorecard_id": key}


def ledger_preview(repo, identity, score_id, decision, stamps, owner_reason=""):
    c = repo.universe.resolve(identity)
    if decision not in paper_ledger.DECISIONS:
        raise ValueError("Unknown decision")
    if c["role"] == "benchmark":
        decision = "採点だけ"
    elif c["owner_clearance"] != "cleared":
        decision = "採点だけ"
    row = repo.db.execute("SELECT * FROM scorecards WHERE id=?", (score_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown scorecard")
    inp, card = json.loads(row["input_json"]), json.loads(row["result_json"])
    if inp["symbol"] != c["symbol"]:
        raise ValueError("Score identity mismatch")
    clean = {k: stamp(stamps[k]) if stamps.get(k) else "" for k in paper_ledger.STAMPS}
    if clean["scored_at"] != row["scored_at"]:
        raise ValueError("Score timestamp mismatch")
    evidence = repo.db.execute("SELECT * FROM filings WHERE id=?", (row["filing_id"],)).fetchone()
    if clean["material_at"] and clean["material_at"] < evidence["retrieved_at"]:
        raise ValueError("Material timestamp precedes actual retrieval")
    for refs in inp.get("provenance", {}).values():
        for ref in refs:
            fid = ref["id"] if isinstance(ref, dict) else ref
            source = repo.db.execute("SELECT f.retrieved_at FROM financials n JOIN filings f ON n.filing_id=f.id WHERE n.id=?", (fid,)).fetchone()
            if not source or (clean["material_at"] and clean["material_at"] < source[0]):
                raise ValueError("Material timestamp precedes score input retrieval")
    if clean["announced_at"] and (not evidence["announced_at"] or clean["announced_at"] < evidence["announced_at"]):
        raise ValueError("Publication timestamp lacks evidence")
    if clean["scored_at"] < evidence["available_at"] or (clean["material_at"] and clean["scored_at"] < clean["material_at"]):
        raise ValueError("Score precedes material availability")
    if clean["approved_at"] and clean["approved_at"] < clean["scored_at"]:
        raise ValueError("Approval precedes fixed score")
    key = digest([score_id, decision])
    # Deterministic run_id; preview never appends to the live ledger or creates approval.
    return paper_ledger.new_row(run_id="earnings-" + key[:20], symbol=c["symbol"], market=c["market"],
        period=inp["period"], decision=decision, **clean, band=card["band"], total=card["total"],
        total_max=card["total_max"], shelf=card["shelf"], cheap=card["cheap"],
        pending_items=" / ".join(card["pending"]), owner_reason=owner_reason,
        note="preview only; strategy_id=earnings-v1; no live ledger write")
