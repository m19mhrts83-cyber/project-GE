"""SEC companyfacts only; serialized cached GETs, 1 request/sec, bounded retries.

EDINET is provided by the separate optional edinet module; J-Quants is unconnected. Every fact keeps its JSON pointer and
filing accession. companyfacts is extracted source data, not a verified score.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .model import digest, now, stamp, write_private
from .credentials import read_sec_contact,sec_user_agent,SECRedirect

POLICY = {
    "enabled": True, "checked_at": "2026-12-14", "key_required": False,
    "source_url": "https://www.sec.gov/search-filings/edgar-application-programming-interfaces",
    "access_url": "https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data",
    "use": "local personal research; no redistribution of source snapshots",
    "rate_requests_per_second": 1,
}

# Ordered mapping; absence is missing, never zero. Nonstandard tags stay pending.
# NetCashProvidedByUsedInInvestingActivities already carries the signed net flow.
# PaymentsToAcquirePropertyPlantAndEquipment is a positive payment, a separate metric.
TAGS = {
    "sales": ("RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "operating_income": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "equity": ("StockholdersEquity",),
    "assets": ("Assets",),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "debt_current": ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
    "debt_noncurrent": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "shares": ("CommonStockSharesOutstanding",),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities",),
    "cfi": ("NetCashProvidedByUsedInInvestingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment",),
    "dividend_per_share": ("CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"),
}


class SECClient:
    def __init__(self, root, sec_contact=None):
        self.root = root
        self.sec_contact=sec_contact if sec_contact is not None else read_sec_contact()
        self.last_request = 0.0

    def get(self, route, *, refresh=False):
        if not (route.startswith("api/xbrl/companyfacts/CIK") or route.startswith("submissions/CIK")) or ".." in route or "/" in route.split("/")[-1]:
            raise ValueError("Unsupported SEC route")
        cache = self.root / "http" / (digest(route) + ".json")
        if cache.exists() and not refresh:
            value = json.loads(cache.read_text())
            return value["data"], value["retrieved_at"]
        url = "https://data.sec.gov/" + route
        for attempt in range(3):
            time.sleep(max(0, 1 - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            request = urllib.request.Request(url, headers={"User-Agent": sec_user_agent(self.sec_contact), "Accept": "application/json"})
            try:
                with urllib.request.build_opener(SECRedirect()).open(request, timeout=40) as response:
                    body = response.read(40_000_001)
                if len(body) > 40_000_000:
                    raise ValueError("SEC response too large")
                if self.sec_contact and self.sec_contact.encode() in body:
                    raise ValueError('SEC contact in response rejected')
                data = json.loads(body)
                retrieved = now()
                write_private(cache, {"data": data, "retrieved_at": retrieved, "url": url})
                return data, retrieved
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise
                # No attempts to bypass SEC access controls, including a 403.
                delay = min(30, max(2 ** (attempt + 1), int(exc.headers.get("Retry-After", "0")) if exc.headers.get("Retry-After", "0").isdigit() else 0))
                time.sleep(delay)
        raise RuntimeError("SEC retry budget exhausted")


def _basis(item):
    if not item.get("start"):
        return "時点"
    days = (date.fromisoformat(item["end"]) - date.fromisoformat(item["start"])).days + 1
    if 330 <= days <= 385:
        return "通期"
    if 65 <= days <= 110:
        return "単四半期"
    return "累計"


def import_company(repo, identity, client, *, refresh=False):
    c = repo.universe.resolve(identity)
    cik = str(int(c["cik"]))
    run = digest([c["company_id"], now()])
    with repo.db:
        repo.db.execute("INSERT INTO intake_runs VALUES (?,?,?,NULL,'running',NULL)", (run, c["company_id"], now()))
    try:
        company, retrieved = client.get(f"api/xbrl/companyfacts/CIK{int(cik):010d}.json", refresh=refresh)
        if str(int(company["cik"])) != cik:
            raise ValueError("CIK mismatch")
        submissions, _ = client.get(f"submissions/CIK{int(cik):010d}.json", refresh=refresh)
        if str(int(submissions["cik"])) != cik or c["symbol"] not in submissions.get("tickers", []):
            raise ValueError("SEC identity/ticker mismatch")
        recent = submissions["filings"]["recent"]
        accepted = dict(zip(recent.get("accessionNumber", []), recent.get("acceptanceDateTime", [])))
        documents = dict(zip(recent.get("accessionNumber", []), recent.get("primaryDocument", [])))
        gaap = company.get("facts", {}).get("us-gaap", {})
        grouped = {}
        for metric, tags in TAGS.items():
            for priority, tag in enumerate(tags):
                for unit, items in gaap.get(tag, {}).get("units", {}).items():
                    expected = "shares" if metric == "shares" else "USD/shares" if metric in ("eps_diluted", "dividend_per_share") else "USD"
                    if unit != expected:
                        continue  # incompatible currencies and units are not converted implicitly
                    for index, item in enumerate(items):
                        if item.get("form") not in ("10-K", "10-Q", "10-K/A", "10-Q/A") or not item.get("accn") or not item.get("filed"):
                            continue
                        accn = item["accn"]
                        when = accepted.get(accn)
                        # filed is date-only. Without acceptance evidence, historical use is held
                        # until actual retrieval; never assume it was known at that day's open.
                        if when:
                            available = stamp((datetime.fromisoformat(stamp(when)) + timedelta(minutes=5)).isoformat())
                        else:
                            available = retrieved
                        escaped_unit = unit.replace("~", "~0").replace("/", "~1")
                        pointer = f"/facts/us-gaap/{tag}/units/{escaped_unit}/{index}"
                        fact = dict(metric=metric, tag="us-gaap:" + tag,
                                    context=digest([item.get("start", ""), item["end"]]), value=item["val"], unit=unit,
                                    currency="USD" if unit.startswith("USD") else None,
                                    period_start=item.get("start", ""), period_end=item["end"],
                                    basis=_basis(item), kind="実績", scope="consolidated",
                                    accounting="US-GAAP", one_off="", page=pointer,
                                    status="extracted", available_at=available, priority=priority,
                                    extraction_version="sec-companyfacts-v1", original=item,
                                    time_precision="second" if when else "date_only_historical_hold")
                        grouped.setdefault(accn, []).append(fact)
        repo.policy("sec", POLICY)
        raw = json.dumps(company, ensure_ascii=False).encode()
        version = digest([digest(raw), "sec-companyfacts-v1"])
        count = 0
        for accn, facts in grouped.items():
            # Identical SEC rows sometimes repeat; remove only truly identical contexts.
            unique = {}
            for fact in facts:
                key = digest([fact["tag"], fact["context"], fact["unit"]])
                if key in unique and unique[key]["value"] != fact["value"]:
                    raise ValueError("Conflicting values in one SEC accession/context")
                unique[key] = fact
            facts = list(unique.values())
            old = repo.db.execute("SELECT id,raw_hash FROM filings WHERE company_id=? AND source='sec' AND document_id=? ORDER BY retrieved_at DESC LIMIT 1", (c["company_id"], accn)).fetchone()
            changed_original = False
            if old and old["raw_hash"] != digest(raw):
                def signature(values):
                    return sorted((v["metric"], v["tag"], v["context"], v["unit"], str(v["value"])) for v in values)
                previous = [dict(v) for v in repo.db.execute("SELECT * FROM financials WHERE filing_id=?", (old["id"],))]
                from .model import decimal
                current = [{**v, "value": decimal(v["value"])} for v in facts]
                changed_original = signature(previous) != signature(current)
                if changed_original:
                    # Source changed an old accession without a new acceptance timestamp.
                    # Append its correction at discovery, never rewrite historical knowledge.
                    for v in facts:
                        v["available_at"] = max(v["available_at"], retrieved)
            document = documents.get(accn, "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/" + (document or (accn + "-index.html"))
            f = dict(source="sec", document_id=accn, version=version, source_url=url,
                     announced_at=accepted.get(accn) or None, retrieved_at=retrieved,
                     available_at=facts[0]["available_at"], period_end=max(x["period_end"] for x in facts),
                     time_precision="second" if accepted.get(accn) else "date_only_historical_hold",
                     historical_reconstruction=True, supersedes=None,
                     processing_delay_assumption="5 minutes after SEC acceptance; date-only held until actual retrieval",
                     companyfacts_url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json",
                     acceptance_evidence_hash=digest(submissions))
            if changed_original:
                f["supersedes"] = old["id"]
                f["available_at"] = max(f["available_at"], retrieved)
                f["correction_time"] = "source mutation discovered at retrieval"
            repo.ingest(c["company_id"], f, facts, raw)
            count += len(facts)
        with repo.db:
            repo.db.execute("UPDATE intake_runs SET finished_at=?,status='succeeded' WHERE id=?", (now(), run))
        return {"company_id": c["company_id"], "filings": len(grouped), "facts": count, "identity_verified": True}
    except Exception as exc:
        with repo.db:
            repo.db.execute("UPDATE intake_runs SET finished_at=?,status='failed',error=? WHERE id=?", (now(), type(exc).__name__, run))
        raise


def coverage(repo):
    out = []
    for c in repo.universe.companies.values():
        if c["role"] == "exclude":
            continue
        rows = list(repo.db.execute("""SELECT n.*,f.announced_at FROM financials n JOIN filings f ON f.id=n.filing_id
                                      WHERE f.company_id=?""", (c["company_id"],)))
        by_year = {}
        for r in rows:
            by_year.setdefault(r["period_end"][:4], set()).add(r["metric"])
        out.append({"company_id": c["company_id"], "symbol": c["symbol"], "market": c["market"],
                    "company_type": c["company_type"], "role": c["role"], "owner_clearance": c["owner_clearance"],
                    "period_min": min((r["period_end"] for r in rows), default=None),
                    "period_max": max((r["period_end"] for r in rows), default=None),
                    "periods": len(set((r["period_start"], r["period_end"]) for r in rows)),
                    "facts": len(rows), "verified_facts": sum(r["status"] == "verified" for r in rows),
                    "retrieved_at_max": repo.db.execute("SELECT MAX(retrieved_at) FROM filings WHERE company_id=?", (c["company_id"],)).fetchone()[0],
                    "metric_presence_pct": round(100 * sum(any(r["metric"] == m for r in rows) for m in TAGS) / len(TAGS), 2),
                    "metric_presence_note": "any-period presence among canonical metrics; not full-period completeness or review accuracy",
                    "acceptance_time_facts": sum(bool(r["announced_at"]) for r in rows),
                    "metrics": {m: {"count": sum(r["metric"] == m for r in rows),
                                     "periods": len(set((r["period_start"], r["period_end"]) for r in rows if r["metric"] == m))} for m in TAGS},
                    "missing_metrics": [m for m in TAGS if not any(r["metric"] == m for r in rows)],
                    "year_metric_coverage": {y: {"metrics": sorted(ms), "canonical_presence_pct": round(100 * len(set(TAGS) & ms) / len(TAGS), 2)} for y, ms in sorted(by_year.items())},
                    "blockers": (["Japanese price source and source-specific evidence review still required"] if c["market"] == "JP" else [])
                                + ["official long/latest price, dividend, split, FX series absent", "guidance/one-offs need source review"]})
    return {"universe_version": repo.universe.version, "universe_hash": repo.universe.hash,
            "intake_status": "available_data_only", "investment_status": "pending",
            "price_rows": repo.db.execute("SELECT COUNT(*) FROM prices").fetchone()[0],
            "companies": out}
