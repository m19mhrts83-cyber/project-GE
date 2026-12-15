"""Frozen two-exit comparison on explicitly supplied, audited raw market data.

No price download or prediction. Missing actions/FX/price evidence holds a case.
Current survivors only; fixed entry delay is a machine-rule assumption, never an
invented owner approval. Research statistics remain hidden below sample minima.
"""
from __future__ import annotations

import calendar
import json
import math
import statistics
from datetime import date, datetime
from pathlib import Path

from ..costs import eshiten_kobetsu
from ..paper_ledger import MARKETS, first_fill_session
from .model import decimal, digest, finite, now, stamp

RULE_VERSION = "earnings-two-exits-v1"
RULES = {"entry": "explicit fixed entry known_at with observed PER below own prior median; no parameter search",
         "exits": ["hold", "per_recovered"], "per_history_min": 8,
    "threshold": "median of positive own-company PER observations strictly before entry",
         "signal": "observed close PER >= frozen threshold; next joint tradable raw open",
         "horizons_months": [3, 6, 12, 24], "cash": "no reinvestment or interest",
         "sample_min": {"companies": 5, "years": 3, "cases": 30},
         "scope": "current approved universe only; survivor bias; no generalization"}


def _evidence(record):
    if not record.get("source_url", "").startswith("https://") or not record.get("version") or not record.get("raw_hash"):
        raise ValueError("Market source/version/hash evidence required")


def import_market(repo, identity, bundle):
    c = repo.universe.resolve(identity)
    if not bundle.get("terms_confirmed") or not bundle.get("actions_complete_from") or not bundle.get("actions_complete_to"):
        raise ValueError("Market terms and corporate action coverage required")
    price_rows, actions, vals = [], [], []
    for original in bundle.get("prices", []):
        r = dict(original)
        _evidence(r)
        session = stamp(r["session"])
        available = stamp(r["available_at"])
        local_open = datetime.fromisoformat(session).astimezone(MARKETS[c["market"]]["tz"])
        if local_open.time() != MARKETS[c["market"]]["open"]:
            raise ValueError("Session must be the market's actual opening time")
        if session > available or r["currency"] != c["currency"]:
            raise ValueError("Invalid price time/currency")
        if r.get("adjusted") is not False:
            raise ValueError("Raw prices required for fills")
        for k in ("open", "close", "volume"):
            r[k] = float(decimal(r[k])) if r.get(k) is not None else None
        if r["open"] is not None and r["open"] <= 0 or r["close"] is not None and r["close"] <= 0:
            raise ValueError("Nonpositive price")
        key = digest([c["company_id"], session, r["version"], r["raw_hash"]])
        r.update(bundle_policy={k: bundle[k] for k in ("terms_confirmed", "actions_complete_from", "actions_complete_to")})
        price_rows.append((key, c["company_id"], session, available, r["version"], json.dumps(r)))
    for r in bundle.get("actions", []):
        _evidence(r)
        effective, known = stamp(r["effective_at"]), stamp(r["known_at"])
        if known > effective or r["kind"] not in ("split", "dividend") or not finite(r["value"]) or r["value"] <= 0:
            raise ValueError("Unsupported or late corporate action")
        actions.append((digest([c["company_id"], r]), c["company_id"], effective, known, json.dumps(r)))
    for r in bundle.get("valuations", []):
        _evidence(r)
        observed, available = stamp(r["observed_at"]), stamp(r["available_at"])
        if observed > available or not finite(r["per"]) or r["per"] <= 0 or not r.get("price_id") or not r.get("financial_ids"):
            raise ValueError("Valuation requires positive PER and input IDs")
        price = repo.db.execute("SELECT company_id,session FROM prices WHERE id=?", (r["price_id"],)).fetchone()
        if price is None:
            price = next((dict(company_id=v[1], session=v[2]) for v in price_rows if v[0] == r["price_id"]), None)
        if not price or price["company_id"] != c["company_id"] or price["session"] > observed:
            raise ValueError("Valuation price mismatch")
        for fid in r["financial_ids"]:
            fact = repo.db.execute("SELECT f.company_id,n.available_at,n.kind FROM financials n JOIN filings f ON n.filing_id=f.id WHERE n.id=?", (fid,)).fetchone()
            if not fact or fact["company_id"] != c["company_id"] or fact["available_at"] > observed or fact["kind"] != "実績":
                raise ValueError("Valuation uses unavailable financials")
        vals.append((digest([c["company_id"], r]), c["company_id"], observed, available, json.dumps(r)))
    with repo.db:
        repo.db.executemany("INSERT OR IGNORE INTO prices VALUES (?,?,?,?,?,?)", price_rows)
        repo.db.executemany("INSERT OR IGNORE INTO corporate_actions VALUES (?,?,?,?,?)", actions)
        repo.db.executemany("INSERT OR IGNORE INTO valuations VALUES (?,?,?,?,?)", vals)


def _month_end(start, months):
    n = start.year * 12 + start.month - 1 + months
    year, month = n // 12, n % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def _series(repo, cid, data_asof):
    rows = {}
    for row in repo.db.execute("SELECT * FROM prices WHERE company_id=? AND available_at<=? ORDER BY available_at DESC", (cid, data_asof)):
        r = json.loads(row["metadata"])
        day = row["session"][:10]
        if day in rows:
            continue
        if r["volume"] and r["volume"] > 0 and r["open"] and r["close"]:
            rows[day] = {**r, "id": row["id"], "session": row["session"]}
    return rows


def _fee(model, amount, market):
    if model["course"] == "conditional_zero":
        return 0.0
    if model["course"] == "eshiten_kobetsu" and market == "JP":
        return eshiten_kobetsu(amount)
    raise ValueError("Unverified fee model; use explicit supported scenario")


def compare_case(repo, case, cost_model):
    c = repo.universe.resolve(case["company_id"], trading=True)
    bench = repo.universe.resolve(case["benchmark_id"])
    if bench["symbol"] != MARKETS[c["market"]]["bench"] or bench["market"] != c["market"]:
        raise ValueError("Benchmark must match market")
    for k in ("broker", "course", "account_type", "effective_date", "source_url", "checked_at", "slippage", "spread", "fx_spread"):
        if k not in cost_model:
            raise ValueError("Cost model metadata required")
    if not all(finite(cost_model[k]) and 0 <= cost_model[k] < 1 for k in ("slippage", "spread", "fx_spread")):
        raise ValueError("Invalid cost assumptions")
    if case["mode"] != "historical_reconstruction" or not case.get("entry_delay_assumption"):
        raise ValueError("Historical runs require explicit decision-delay assumption")
    at, data_asof = stamp(case["entry_known_at"]), stamp(case["data_asof"])
    if at > data_asof:
        raise ValueError("Entry after data freeze")
    if case.get("entry_filing_id"):
        filing = repo.db.execute("SELECT company_id,available_at FROM filings WHERE id=?", (case["entry_filing_id"],)).fetchone()
        if not filing or filing["company_id"] != c["company_id"] or filing["available_at"] > at:
            raise ValueError("Entry before filing availability")
    else:
        raise ValueError("Entry filing evidence required")
    series = [_series(repo, obj["company_id"], data_asof) for obj in (c, bench)]
    common = sorted(set(series[0]) & set(series[1]))
    dates = [d for d in common if series[0][d]["session"] > at and series[1][d]["session"] > at]
    pending = {"case_id": case["id"], "company_id": c["company_id"], "market": c["market"], "status": "pending", "reason": "prices/actions/FX insufficient"}
    if not dates:
        return pending
    entry = dates[0]
    target = _month_end(date.fromisoformat(entry), case["horizon_months"])
    ends = [d for d in dates if d >= target.isoformat()]
    if not ends:
        return pending
    end = ends[0]
    # Audit coverage includes the whole holding interval, not merely entry/exit bars.
    for s in series:
        for d in (entry, end):
            p = s[d]["bundle_policy"]
            if p["actions_complete_from"] > entry or p["actions_complete_to"] < end:
                return pending
    if c["market"] == "US":
        # Never invent yen performance when dated, evidenced FX is missing.
        if not case.get("fx"):
            return {**pending, "reason": "dated official FX evidence required"}
        for day in (entry, end):
            _evidence(case["fx"][day])
            if not finite(case["fx"][day]["value"]) or case["fx"][day]["value"] <= 0:
                raise ValueError("Invalid FX")
    vals = []
    for row in repo.db.execute("SELECT * FROM valuations WHERE company_id=? AND available_at<=? ORDER BY observed_at", (c["company_id"], data_asof)):
        vals.append({**json.loads(row["metadata"]), "observed_at": row["observed_at"], "available_at": row["available_at"]})
    prior = {v["observed_at"]: v for v in vals if v["available_at"] < series[0][entry]["session"] and v["observed_at"] < series[0][entry]["session"]}
    if len(prior) < RULES["per_history_min"]:
        return {**pending, "reason": "insufficient historical positive own-company PER"}
    threshold = statistics.median(v["per"] for v in prior.values())
    if max(prior.values(), key=lambda v: v["observed_at"])["per"] >= threshold:
        return {**pending, "reason": "entry PER is not below frozen own-company median"}
    signals = [v for v in vals if series[0][entry]["session"] < v["available_at"] < series[0][end]["session"] and v["per"] >= threshold]
    exit_day = end
    if signals:
        first_signal = min(v["available_at"] for v in signals)
        possible = [d for d in common if series[0][d]["session"] > first_signal and d <= end]
        if possible:
            exit_day = possible[0]
    capital = float(decimal(case["capital"]))
    lot = float(decimal(case["lot"]))
    if capital <= 0 or lot < 1 or lot != int(lot):
        raise ValueError("Positive capital and whole-share lot required")
    if c["market"] == "JP" and lot != 100:
        raise ValueError("Stage 1 JP stock model supports standard 100-share lots only; S-share timing is unimplemented")
    if case["horizon_months"] not in RULES["horizons_months"]:
        raise ValueError("Unregistered horizon")
    rows = []
    expected_sessions = case.get("trading_sessions")
    if not expected_sessions or any(d not in common for d in expected_sessions if entry <= d <= end):
        return {**pending, "reason": "trading calendar or joint session prices incomplete"}
    for rule, sell_day in (("hold", end), ("per_recovered", exit_day)):
        result = {"rule": rule, "threshold_per": threshold, "entry": entry, "exit": sell_day, "evaluation_end": end}
        for label, obj, s in (("stock", c, series[0]), ("benchmark", bench, series[1])):
            # The index is held to the common end in both exit scenarios.
            liquidation_day = sell_day if label == "stock" else end
            actions = [json.loads(r[0]) for r in repo.db.execute("SELECT metadata FROM corporate_actions WHERE company_id=? AND effective_at<=?", (obj["company_id"], data_asof))]
            def leg(fees):
                friction = cost_model["slippage"] + cost_model["spread"] / 2 if fees else 0
                buy = s[entry]["open"] * (1 + friction)
                purchase_lot = lot if label == "stock" else case.get("benchmark_lot", 1)
                if not finite(purchase_lot) or purchase_lot < 1 or int(purchase_lot) != purchase_lot:
                    raise ValueError("Invalid benchmark lot")
                qty = math.floor(capital / buy / purchase_lot) * purchase_lot
                while qty > 0 and qty * buy + (_fee(cost_model, qty * buy, c["market"]) if fees else 0) > capital:
                    qty -= purchase_lot
                fee_in = _fee(cost_model, qty * buy, c["market"]) if fees else 0
                cash, shares = capital - qty * buy - fee_in, qty
                dividends = 0.0
                relevant = sorted((a for a in actions if entry < a["effective_at"][:10] <= liquidation_day), key=lambda a: (a["effective_at"], a["kind"] != "split"))
                path = []
                cursor = 0
                for d in (d for d in common if entry <= d <= end):
                    while cursor < len(relevant) and relevant[cursor]["effective_at"][:10] <= d:
                        a = relevant[cursor]
                        if a["kind"] == "split":
                            shares *= a["value"]
                        else:
                            paid = shares * a["value"]
                            cash += paid
                            dividends += paid
                        cursor += 1
                    if d == liquidation_day:
                        sale = shares * s[d]["open"] * (1 - friction)
                        cash += sale - (_fee(cost_model, sale, c["market"]) if fees else 0)
                        shares = 0
                    path.append({"date": d, "equity": cash + shares * s[d]["close"]})
                peak, drawdown = capital, 0.0
                for p in path:
                    peak = max(peak, p["equity"])
                    drawdown = min(drawdown, p["equity"] / peak - 1)
                final = path[-1]["equity"]
                return dict(return_pct=(final / capital - 1) * 100, final=final, cash_secured=cash,
                            dividends=dividends, max_drawdown_pct=drawdown * 100, trades=2 if qty else 0,
                            holding_days=(date.fromisoformat(liquidation_day) - date.fromisoformat(entry)).days,
                            cash_wait_days=(date.fromisoformat(end)-date.fromisoformat(liquidation_day)).days,
                            daily_equity=path, initial_shares=qty)
            result[label] = {"gross": leg(False), "after_cost_before_tax": leg(True), "after_tax": None,
                             "tax_status": "pending: account-specific tax and dividend withholding not verified"}
            if c["market"] == "US":
                k = case["fx"][end]["value"] / case["fx"][entry]["value"]
                net = result[label]["after_cost_before_tax"]["final"] / capital
                result[label]["return_jpy_pct"] = (net * k * (1 - cost_model["fx_spread"]) ** 2 - 1) * 100
        result["excess_pct"] = result["stock"]["after_cost_before_tax"]["return_pct"] - result["benchmark"]["after_cost_before_tax"]["return_pct"]
        rows.append(result)
    rows[1]["missed_final_asset_vs_hold"] = rows[0]["stock"]["after_cost_before_tax"]["final"] - rows[1]["stock"]["after_cost_before_tax"]["final"]
    return {"case_id": case["id"], "company_id": c["company_id"], "sector": c.get("sector", "unknown"),
            "market": c["market"], "status": "simulated", "mode": case["mode"], "entry_year": entry[:4],
            "horizon_months": case["horizon_months"], "results": rows,
            "cash_note": "exit cash held to common evaluation end; no reinvestment", "rules": RULES}


def distribution(cases):
    """Never pool countries or horizons; insufficient samples show no representative returns."""
    groups = {}
    for c in cases:
        if c["status"] != "simulated":
            continue
        for r in c["results"]:
            groups.setdefault((c["market"], c["horizon_months"], r["rule"]), []).append((c, r))
    out = []
    for (market, horizon, rule), rows in groups.items():
        ncompanies = len({c["company_id"] for c, _ in rows})
        years = len({c["entry_year"] for c, _ in rows})
        item = dict(market=market, horizon_months=horizon, rule=rule, n=len(rows), companies=ncompanies, years=years,
                    status="insufficient_sample", median_pct=None, p10_pct=None, p90_pct=None, loss_rate=None,
                    beat_index_rate=None, max_drawdown_pct=None, sector_counts={}, company_counts={}, year_counts={})
        for key, dest in (("sector", "sector_counts"), ("company_id", "company_counts"), ("entry_year", "year_counts")):
            for c, _ in rows:
                item[dest][c[key]] = item[dest].get(c[key], 0) + 1
        # Wider sample inference / clustered resampling is a later acceptance gate.
        # Until that gate exists, even sufficiently many cases remain descriptive.
        item["inference_status"] = "pending clustered uncertainty and leave-company/year-out checks"
        if ncompanies >= 5 and years >= 3 and len(rows) >= 30 and len(item["sector_counts"]) >= 3:
            values = sorted(r["stock"]["after_cost_before_tax"]["return_pct"] for _, r in rows)
            def quantile(p):
                x = (len(values) - 1) * p
                i = int(x)
                return values[i] + (values[min(i + 1, len(values)-1)] - values[i]) * (x-i)
            item.update(status="descriptive_only", median_pct=statistics.median(values), p10_pct=quantile(.1), p90_pct=quantile(.9),
                        loss_rate=sum(v < 0 for v in values)/len(values), beat_index_rate=sum(r["excess_pct"] > 0 for _, r in rows)/len(rows),
                        max_drawdown_pct=min(r["stock"]["after_cost_before_tax"]["max_drawdown_pct"] for _, r in rows))
        out.append(item)
    return out


def run_review(repo, cases, cost_model):
    package = Path(__file__).resolve().parent
    code_hash = digest([(p.name, digest(p.read_bytes())) for p in sorted(package.glob("*.py"))] +
                       [(name, digest((package.parent / name).read_bytes())) for name in ("scorecard.py", "paper_ledger.py", "costs.py")])
    config = {"rules": RULES, "rule_version": RULE_VERSION, "cost_model": cost_model,
              "cases": cases, "universe_hash": repo.universe.hash,
              "data_hash": digest([tuple(r) for table in ("filings", "financials", "prices", "corporate_actions", "valuations") for r in repo.db.execute("SELECT * FROM " + table + " ORDER BY id")]),
              "code_version": code_hash,
              "source_policies": {r[0]: json.loads(r[1]) for r in repo.db.execute("SELECT * FROM source_policies ORDER BY source")},
              "strategy_id": "earnings-v1", "tried_exit_rules": 2, "seed": 0,
              "trial_start": min((stamp(c["entry_known_at"]) for c in cases), default=None)}
    run_id = digest(config)
    results = [compare_case(repo, c, cost_model) for c in cases]
    report = {"run_id": run_id, "config": config, "cases": results, "distribution": distribution(results),
              "investment_status": "pending", "missing_cases": sum(c["status"] == "pending" for c in results),
              "created_at": now()}
    with repo.db:
        repo.db.execute("INSERT OR IGNORE INTO backtest_runs VALUES (?,?)", (run_id, json.dumps(report)))
        for c in results:
            repo.db.execute("INSERT OR IGNORE INTO backtest_trades VALUES (?,?,?)", (run_id, c["case_id"], json.dumps(c)))
            for r in c.get("results", []):
                for p in r["stock"]["after_cost_before_tax"]["daily_equity"]:
                    repo.db.execute("INSERT OR IGNORE INTO backtest_equity VALUES (?,?,?)", (run_id, digest([c["case_id"], r["rule"], p["date"]]), json.dumps(p)))
        for d in report["distribution"]:
            repo.db.execute("INSERT OR IGNORE INTO backtest_metrics VALUES (?,?,?)", (run_id, digest([d["market"], d["horizon_months"], d["rule"]]), json.dumps(d)))
    return report
