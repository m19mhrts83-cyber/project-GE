"""Mechanical round-trip checks against saved SEC JSON (not human IR review)."""
import json

from .model import decimal, digest


def audit_sec(repo):
    cache, checked, errors, samples = {}, 0, [], {}
    rows = repo.db.execute("""SELECT n.*,f.company_id,f.document_id,f.raw_path,f.raw_hash,f.source_url
                              FROM financials n JOIN filings f ON n.filing_id=f.id WHERE f.source='sec'
                              ORDER BY n.period_end DESC,n.available_at DESC,n.id""")
    for r in rows:
        try:
            path = r["raw_path"]
            if path not in cache:
                raw = (repo.root/path).read_bytes()
                if digest(raw) != r["raw_hash"]:
                    raise ValueError("raw_hash")
                cache[path] = json.loads(raw)
            raw = cache[path]
            node = raw
            parts = r["page"].strip("/").split("/")
            # Unit USD/shares is one JSON key; slash escaping is required for pointers.
            for part in parts:
                part = part.replace("~1", "/").replace("~0", "~")
                node = node[int(part)] if isinstance(node, list) else node[part]
            if decimal(node["val"]) != r["value"] or node["end"] != r["period_end"] or node.get("start", "") != r["period_start"] or node["accn"] != r["document_id"]:
                raise ValueError("value_period_accession")
            if raw["cik"] != int(repo.universe.resolve(r["company_id"])["cik"]):
                raise ValueError("identity")
            checked += 1
            sample = samples.setdefault(r["company_id"], {"period_end": r["period_end"], "source_url": r["source_url"], "facts": []})
            if r["period_end"] == sample["period_end"]:
                sample["facts"].append({k: r[k] for k in ("id", "metric", "tag", "page", "value", "unit", "period_start", "period_end", "raw_hash")})
        except (ValueError, KeyError, IndexError, OSError, TypeError):
            errors.append(r["id"])
    return dict(checked=checked, errors=errors, company_samples=samples,
                note="mechanical raw JSON check only; economic definitions, one-offs and IR review remain unverified")
