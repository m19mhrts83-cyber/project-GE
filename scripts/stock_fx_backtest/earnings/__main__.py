"""Explicit local commands. Outputs always go to private files, never stdout data."""
import argparse
import csv
import io
import json
from pathlib import Path

from .bridge import ledger_preview, save_score
from .audit import audit_sec
from .model import Universe, now, write_private
from .research import import_market, run_review
from .sec import SECClient, coverage, import_company
from .store import Repository


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path.home() / ".jarvis_state/earnings_db"))
    ap.add_argument("--universe", required=True, help="Private manifest, never a public repo file")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sec = sub.add_parser("sec-import")
    sec.add_argument("--company", action="append", default=[])
    sec.add_argument("--refresh", action="store_true")
    cov = sub.add_parser("coverage")
    cov.add_argument("--out", required=True)
    audit = sub.add_parser("audit")
    audit.add_argument("--out", required=True)
    imp = sub.add_parser("import-json")
    imp.add_argument("--file", required=True)
    market = sub.add_parser("import-market")
    market.add_argument("--company", required=True)
    market.add_argument("--file", required=True)
    sc = sub.add_parser("score")
    sc.add_argument("--company", required=True)
    sc.add_argument("--period", required=True)
    sc.add_argument("--asof", required=True)
    sc.add_argument("--out", required=True)
    led = sub.add_parser("ledger-preview")
    led.add_argument("--file", required=True, help="Explicit owner decision/stamps, scorecard ID")
    led.add_argument("--out", required=True)
    rev = sub.add_parser("review")
    rev.add_argument("--file", required=True, help="Frozen cases and cost_model JSON")
    rev.add_argument("--out", required=True)
    bak = sub.add_parser("backup")
    bak.add_argument("--out", required=True)
    restore = sub.add_parser("restore")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--destination", required=True)
    args = ap.parse_args()
    universe = Universe.load(args.universe)
    if args.command == "restore":
        repo = Repository.restore(args.backup, args.destination, universe)
        repo.close()
        print("Restored to new private directory; integrity and raw hashes checked")
        return 0
    repo = Repository(args.root, universe)
    try:
        if args.command == "sec-import":
            identities = args.company or [c["company_id"] for c in universe.companies.values() if c.get("cik") and c["role"] != "exclude"]
            client = SECClient(repo.root)
            result = []
            for identity in identities:
                try:
                    result.append(import_company(repo, identity, client, refresh=args.refresh))
                except Exception as exc:
                    result.append({"company_id": identity, "status": "failed", "error": type(exc).__name__})
                    # A failed company does not erase previous successes; retry is explicit.
            write_private(repo.root / "intake-latest.json", {"checked_at": now(), "results": result})
            if any(r.get("status") == "failed" for r in result):
                print("Some sources failed; inspect private intake-latest.json")
                return 1
        elif args.command == "coverage":
            write_private(args.out, coverage(repo))
        elif args.command == "audit":
            result = audit_sec(repo)
            write_private(args.out, result)
            if result["errors"]:
                print("Raw comparison failed; inspect private audit report")
                return 1
        elif args.command == "import-json":
            data = json.loads(Path(args.file).expanduser().read_text())
            repo.policy(data["filing"]["source"], data["policy"])
            repo.ingest(data["company_id"], data["filing"], data["facts"], data["raw"])
        elif args.command == "import-market":
            import_market(repo, args.company, json.loads(Path(args.file).expanduser().read_text()))
        elif args.command == "score":
            write_private(args.out, save_score(repo, args.company, args.period, args.asof))
        elif args.command == "ledger-preview":
            data = json.loads(Path(args.file).expanduser().read_text())
            row = ledger_preview(repo, **data)
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
            write_private(args.out, stream.getvalue())
        elif args.command == "review":
            data = json.loads(Path(args.file).expanduser().read_text())
            write_private(args.out, run_review(repo, data["cases"], data["cost_model"]))
        elif args.command == "backup":
            repo.backup(args.out)
        print("Completed local " + args.command)
        return 0
    finally:
        repo.close()


if __name__ == "__main__":
    raise SystemExit(main())
