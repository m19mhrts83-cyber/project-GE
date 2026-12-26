"""SQLite repository: immutable snapshots, transactional intake and as-of queries."""
from __future__ import annotations

import json
import sqlite3
import shutil
from datetime import date, timedelta
from pathlib import Path

from .model import decimal, digest, now, private_path, stamp, write_private

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS companies(company_id TEXT PRIMARY KEY, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS company_identifiers(company_id TEXT REFERENCES companies, value TEXT,
 valid_from TEXT, valid_to TEXT, PRIMARY KEY(company_id,value,valid_from));
CREATE TABLE IF NOT EXISTS universe_memberships(version TEXT, company_id TEXT REFERENCES companies,
 metadata TEXT NOT NULL, PRIMARY KEY(version,company_id));
CREATE TABLE IF NOT EXISTS source_policies(source TEXT PRIMARY KEY, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS filings(id TEXT PRIMARY KEY, company_id TEXT REFERENCES companies,
 source TEXT NOT NULL, document_id TEXT NOT NULL, version TEXT NOT NULL, source_url TEXT NOT NULL,
 announced_at TEXT, retrieved_at TEXT NOT NULL, available_at TEXT NOT NULL, period_end TEXT NOT NULL,
 raw_hash TEXT NOT NULL, raw_path TEXT NOT NULL, metadata TEXT NOT NULL,
 UNIQUE(source,document_id,version));
CREATE TABLE IF NOT EXISTS financials(id TEXT PRIMARY KEY, filing_id TEXT REFERENCES filings,
 metric TEXT NOT NULL, tag TEXT NOT NULL, context TEXT NOT NULL, value TEXT, unit TEXT NOT NULL,
 currency TEXT, period_start TEXT NOT NULL, period_end TEXT NOT NULL, basis TEXT NOT NULL,
 kind TEXT NOT NULL, scope TEXT NOT NULL, accounting TEXT NOT NULL, one_off TEXT NOT NULL,
 page TEXT NOT NULL, status TEXT NOT NULL, available_at TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS financial_asof ON financials(metric,period_end,available_at);
CREATE TABLE IF NOT EXISTS prices(id TEXT PRIMARY KEY, company_id TEXT REFERENCES companies,
 session TEXT NOT NULL, available_at TEXT NOT NULL, version TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corporate_actions(id TEXT PRIMARY KEY, company_id TEXT REFERENCES companies,
 effective_at TEXT NOT NULL, known_at TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS valuations(id TEXT PRIMARY KEY, company_id TEXT REFERENCES companies,
 observed_at TEXT NOT NULL, available_at TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scorecards(id TEXT PRIMARY KEY, filing_id TEXT REFERENCES filings,
 scored_at TEXT NOT NULL, input_json TEXT NOT NULL, result_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY, scorecard_id TEXT REFERENCES scorecards,
 metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS backtest_runs(id TEXT PRIMARY KEY, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS backtest_trades(run_id TEXT REFERENCES backtest_runs, id TEXT,
 metadata TEXT NOT NULL, PRIMARY KEY(run_id,id));
CREATE TABLE IF NOT EXISTS backtest_metrics(run_id TEXT REFERENCES backtest_runs, id TEXT,
 metadata TEXT NOT NULL, PRIMARY KEY(run_id,id));
CREATE TABLE IF NOT EXISTS backtest_equity(run_id TEXT REFERENCES backtest_runs, id TEXT,
 metadata TEXT NOT NULL, PRIMARY KEY(run_id,id));
CREATE TABLE IF NOT EXISTS intake_runs(id TEXT PRIMARY KEY, company_id TEXT, started_at TEXT,
 finished_at TEXT, status TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS ai_jobs(id TEXT PRIMARY KEY, metadata TEXT NOT NULL);
PRAGMA user_version=1;
"""

# Canonical metrics never silently accept a thousand/million multiplier or a
# per-share value as a total. Custom IR metrics need their own explicit mapping.
MONEY_METRICS = {"sales", "operating_income", "net_income", "equity", "assets", "cash",
                 "debt_current", "debt_noncurrent", "cfo", "cfi", "capex"}


class Repository:
    def __init__(self, root, universe):
        self.root = private_path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        self.path = self.root / "earnings.db"
        self.universe = universe
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.db.close()
            raise ValueError("Unsupported schema version")
        self.db.executescript(SCHEMA)
        self.path.chmod(0o600)
        with self.db:
            for cid, c in universe.companies.items():
                self.db.execute("INSERT OR REPLACE INTO companies VALUES (?,?)", (cid, json.dumps(c, ensure_ascii=False)))
                self.db.execute("INSERT OR IGNORE INTO universe_memberships VALUES (?,?,?)",
                                (universe.version, cid, json.dumps(c, ensure_ascii=False)))
                for i in c.get("identifiers", []):
                    self.db.execute("INSERT OR IGNORE INTO company_identifiers VALUES (?,?,?,?)",
                                    (cid, i["value"], i.get("valid_from", ""), i.get("valid_to")))

    def close(self):
        self.db.close()

    def policy(self, source, metadata):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO source_policies VALUES (?,?)", (source, json.dumps(metadata)))

    def ingest(self, identity, filing, facts, raw):
        c = self.universe.resolve(identity)  # deny before saving even the raw file
        raw = raw if isinstance(raw, bytes) else json.dumps(raw, ensure_ascii=False).encode()
        raw_hash = digest(raw)
        f = dict(filing)
        f["retrieved_at"] = stamp(f["retrieved_at"])
        f["available_at"] = stamp(f["available_at"])
        if f.get("announced_at"):
            f["announced_at"] = stamp(f["announced_at"])
            if f["available_at"] < f["announced_at"]:
                raise ValueError("Availability precedes publication")
        else:
            if f["available_at"] < f["retrieved_at"]:
                raise ValueError("Unknown publication time cannot be backdated")
        date.fromisoformat(f["period_end"])
        if not f["source_url"].startswith("https://") or not f["version"]:
            raise ValueError("Source URL and version required")
        policy = self.db.execute("SELECT metadata FROM source_policies WHERE source=?", (f["source"],)).fetchone()
        if not policy:
            raise ValueError("Source policy required")
        p = json.loads(policy[0])
        if not p.get("enabled") or (p.get("expires_at") and stamp(p["expires_at"]) <= now()):
            raise ValueError("Source policy disabled or expired")
        floor = f.get("source_available_at")
        if floor and f["available_at"] < stamp(floor):
            raise ValueError("Source delay ignored")
        if p.get("minimum_delay_days", 0) and f.get("announced_at"):
            from datetime import datetime
            minimum = datetime.fromisoformat(f["announced_at"]) + timedelta(days=p["minimum_delay_days"])
            if f["available_at"] < stamp(minimum.isoformat()):
                raise ValueError("Source delay ignored")
        fid = digest([f["source"], f["document_id"], f["version"]])
        existing = self.db.execute("SELECT raw_hash,company_id,metadata FROM filings WHERE id=?", (fid,)).fetchone()
        if existing:
            if existing["raw_hash"] != raw_hash or existing["company_id"] != c["company_id"]:
                raise ValueError("Immutable filing version changed")
            return fid
        rows = []
        for original in facts:
            v = dict(original)
            for key in ("metric", "tag", "context", "unit", "period_end", "basis", "kind", "scope", "accounting", "page", "status"):
                if not v.get(key):
                    raise ValueError("Missing fact provenance: " + key)
            if v["basis"] not in ("単四半期", "累計", "通期", "時点") or v["kind"] not in ("実績", "会社予想"):
                raise ValueError("Invalid period basis or kind")
            if v["scope"] not in ("consolidated", "standalone"):
                raise ValueError("Unknown consolidation scope")
            expected = v.get("currency")
            if v["metric"] in MONEY_METRICS and (expected not in ("JPY", "USD") or v["unit"] != expected):
                raise ValueError("Canonical money metric must use unscaled currency units")
            if v["metric"] in ("eps_diluted", "dividend_per_share") and v["unit"] != str(expected) + "/shares":
                raise ValueError("Per-share unit mismatch")
            if v["metric"] == "shares" and v["unit"] != "shares":
                raise ValueError("Share count unit mismatch")
            date.fromisoformat(v["period_end"])
            start = v.get("period_start", "")
            if start and date.fromisoformat(start) > date.fromisoformat(v["period_end"]):
                raise ValueError("Reversed period")
            if (v["basis"] == "時点") != (not start):
                raise ValueError("Instant/duration period mismatch")
            value = decimal(v["value"]) if v.get("value") is not None else None
            if v["status"] not in ("extracted", "verified", "missing", "not_applicable"):
                raise ValueError("Invalid status")
            if (value is None) != (v["status"] in ("missing", "not_applicable")):
                raise ValueError("Missing value/status mismatch")
            available = stamp(v.get("available_at", f["available_at"]))
            if available < f["available_at"]:
                raise ValueError("Fact precedes filing availability")
            key = digest([fid, v["metric"], v["tag"], v["context"], v["unit"], start, v["period_end"], v["kind"], v["scope"]])
            rows.append((key, fid, v["metric"], v["tag"], v["context"], value, v["unit"], v.get("currency"),
                         start, v["period_end"], v["basis"], v["kind"], v["scope"], v["accounting"],
                         v.get("one_off", ""), v["page"], v["status"], available, json.dumps(v, ensure_ascii=False)))
        if len({r[0] for r in rows}) != len(rows):
            raise ValueError("Duplicate fact context in filing")
        raw_path = self.root / "raw" / digest(f["source"])[:12] / (raw_hash + ".json")
        write_private(raw_path, raw.decode("utf-8"))
        # All validation precedes the transaction; raw orphans after a crash are harmless.
        with self.db:
            self.db.execute("INSERT INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                fid, c["company_id"], f["source"], f["document_id"], f["version"], f["source_url"],
                f.get("announced_at"), f["retrieved_at"], f["available_at"], f["period_end"], raw_hash,
                str(raw_path.relative_to(self.root)), json.dumps(f, ensure_ascii=False)))
            self.db.executemany("INSERT INTO financials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        return fid

    def facts_asof(self, identity, asof, *, period_end=None, verified_only=False):
        c = self.universe.resolve(identity)
        at = stamp(asof)
        sql = """SELECT n.*, f.company_id, f.source, f.source_url, f.announced_at, f.retrieved_at,
                 f.version, f.raw_hash, f.raw_path FROM financials n JOIN filings f ON f.id=n.filing_id
                 WHERE f.company_id=? AND n.available_at<=? AND f.available_at<=?"""
        args = [c["company_id"], at, at]
        if period_end:
            sql += " AND n.period_end=?"
            args.append(period_end)
        sql += " ORDER BY n.available_at DESC, f.retrieved_at DESC, n.id"
        found = {}
        policies = {r[0]: json.loads(r[1]) for r in self.db.execute("SELECT * FROM source_policies")}
        for row in self.db.execute(sql, args):
            policy = policies.get(row["source"], {})
            if not policy.get("enabled") or (policy.get("expires_at") and stamp(policy["expires_at"]) <= now()):
                continue
            key = tuple(row[k] for k in ("metric", "tag", "context", "unit", "period_start", "period_end", "kind", "scope", "accounting"))
            found.setdefault(key, dict(row))
        result = list(found.values())
        # Select the version first. A new unreviewed correction must hold the item,
        # not silently revive an older reviewed value.
        return [r for r in result if r["status"] == "verified"] if verified_only else result

    def backup(self, destination):
        destination = private_path(destination)
        if destination.exists():
            raise ValueError("Backup destination must be new")
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination.mkdir(mode=0o700)
        with sqlite3.connect(destination / "earnings.db") as target:
            self.db.backup(target)
        (destination / "earnings.db").chmod(0o600)
        for name in ("raw", "daily_raw"):
            if (self.root / name).exists():
                shutil.copytree(self.root / name, destination / name)
        write_private(destination / "universe.private.json", self.universe.manifest)
        return destination

    @staticmethod
    def restore(backup, root, universe):
        root = private_path(root)
        if root.exists():
            raise ValueError("Restore into a new directory only")
        root.mkdir(parents=True, mode=0o700)
        backup = Path(backup).resolve()
        if digest(json.loads((backup / "universe.private.json").read_text())) != universe.hash:
            raise ValueError("Restore universe differs from backup")
        with sqlite3.connect(f"file:{backup / 'earnings.db'}?mode=ro", uri=True) as source:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Corrupt backup")
            with sqlite3.connect(root / "earnings.db") as target:
                source.backup(target)
        for name in ("raw", "daily_raw"):
            if (backup / name).exists():
                shutil.copytree(backup / name, root / name)
        repo = Repository(root, universe)
        if repo.audit_raw():
            repo.close()
            raise ValueError("Raw backup missing or corrupt")
        return repo

    def audit_raw(self):
        return [r["id"] for r in self.db.execute("SELECT id,raw_path,raw_hash FROM filings")
                if not (self.root / r["raw_path"]).exists() or digest((self.root / r["raw_path"]).read_bytes()) != r["raw_hash"]]
