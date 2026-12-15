"""Offline acceptance cases. All names, identifiers and amounts here are fictitious."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pandas as pd

from stock_fx_backtest import paper_ledger, scorecard
from stock_fx_backtest.earnings.ai_window import check_ai_window
from stock_fx_backtest.earnings.audit import audit_sec
from stock_fx_backtest.earnings.bridge import ledger_preview, save_score, score_input, standalone
from stock_fx_backtest.earnings.model import Universe, digest, private_path
from stock_fx_backtest.earnings.research import compare_case, distribution, import_market, run_review
from stock_fx_backtest.earnings.sec import SECClient, import_company
from stock_fx_backtest.earnings.store import Repository

T0 = "2020-02-01T12:00:00+00:00"
T1 = "2020-03-01T12:00:00+00:00"
T2 = "2020-04-01T12:00:00+00:00"


def universe():
    companies = []
    for i, (role, kind, symbol) in enumerate((("observe", "一般", "0000.T"), ("observe", "金融", "0001.T"),
                                            ("observe", "一般", "SYNTH"), ("benchmark", "受注型", "0002.T"),
                                            ("benchmark", "一般", "1306.T"), ("benchmark", "一般", "SPY"))):
        companies.append(dict(company_id="c"+str(i), name="Synthetic "+str(i), symbol=symbol,
                              role=role, company_type=kind, market="US" if symbol in ("SPY", "SYNTH") else "JP",
                              currency="USD" if symbol in ("SPY", "SYNTH") else "JPY", owner_clearance="cleared",
                              aliases=["Alias "+str(i)], sector="sector"+str(i)))
    for i in range(7):
        companies.append(dict(company_id="excluded"+str(i), name="Denied Synthetic "+str(i), symbol="DENY"+str(i),
                              role="exclude", company_type="一般", market="US", currency="USD", owner_clearance="pending",
                              aliases=["Old Synthetic "+str(i), "Successor Synthetic "+str(i)],
                              identifiers=[dict(value="CIK-SYNTH-"+str(i), valid_from="2000-01-01")]))
    return Universe(dict(version="synthetic-v1", decided_at="2020-01-01", companies=companies))


def fact(metric="sales", value=100, **kwargs):
    return dict(metric=metric, tag="fiction:"+metric, context="annual", value=value, unit="JPY", currency="JPY",
                period_start="2019-01-01", period_end="2019-12-31", basis="通期", kind="実績",
                scope="consolidated", accounting="fictional", one_off="", page="/annual/"+metric,
                status="verified", **kwargs)


def filing(version="v1", at=T0):
    return dict(source="fixture", document_id="fiction-annual", version=version, source_url="https://example.org/fiction/annual",
                announced_at=at, retrieved_at=at, available_at=at, period_end="2019-12-31")


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.u = universe()
        self.repo = Repository(Path(self.tmp.name)/"db", self.u)
        self.repo.policy("fixture", dict(enabled=True))

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def add(self, facts=None, f=None, cid="c0"):
        facts = facts or [fact()]
        f = dict(f or filing())
        f["document_id"] = cid + ":" + f["document_id"]
        return self.repo.ingest(cid, f, facts, {"facts": facts})

    def test_idempotency_revision_and_asof(self):
        fid = self.add()
        self.assertEqual(fid, self.add())
        self.assertEqual(self.repo.db.execute("SELECT COUNT(*) FROM financials").fetchone()[0], 1)
        self.assertEqual(self.repo.facts_asof("c0", "2020-01-31T00:00:00Z"), [])
        self.add([fact(value=70)], filing("correction", T1))
        self.assertEqual(self.repo.facts_asof("c0", T0)[0]["value"], "100")
        self.assertEqual(self.repo.facts_asof("c0", T1)[0]["value"], "70")
        with self.assertRaises(ValueError):
            self.add([fact(value=7)])

    def test_atomic_failure_resumable(self):
        bad = fact()
        bad["unit"] = ""
        with self.assertRaises(ValueError):
            self.add([fact(), bad])
        self.assertEqual(self.repo.db.execute("SELECT COUNT(*) FROM filings").fetchone()[0], 0)
        self.add()
        self.assertEqual(self.repo.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_backup_restore_includes_raw(self):
        self.add()
        backup = self.repo.backup(Path(self.tmp.name)/"backup")
        restored = Repository.restore(backup, Path(self.tmp.name)/"restored", self.u)
        try:
            self.assertEqual(restored.audit_raw(), [])
            self.assertEqual(restored.facts_asof("c0", T1), self.repo.facts_asof("c0", T1))
        finally:
            restored.close()
        with self.assertRaises(ValueError):
            self.repo.backup(backup)

    def test_all_seven_excluded_at_each_boundary(self):
        for i in range(7):
            for alias in ("DENY"+str(i), "Old Synthetic "+str(i), "Successor Synthetic "+str(i), "CIK-SYNTH-"+str(i)):
                with self.subTest(alias=alias):
                    with self.assertRaises(ValueError):
                        self.add(cid=alias)
                    with self.assertRaises(ValueError):
                        score_input(self.repo, alias, "2019-12-31", T1)
                    with self.assertRaises(ValueError):
                        ledger_preview(self.repo, alias, "x", "仮買い", {})
                    with self.assertRaises(ValueError):
                        compare_case(self.repo, {"company_id": alias}, {})
        self.assertEqual(self.repo.db.execute("SELECT COUNT(*) FROM filings").fetchone()[0], 0)

    def test_alias_normalization_unknown_and_conflict(self):
        self.assertEqual(self.u.resolve("Ａｌｉａｓ ０")["company_id"], "c0")
        with self.assertRaises(ValueError):
            self.u.resolve("UNKNOWN")
        data = copy.deepcopy(self.u.manifest)
        data["companies"][1]["aliases"].append("Alias 0")
        with self.assertRaises(ValueError):
            Universe(data)

    def test_public_path_forbidden(self):
        with self.assertRaises(ValueError):
            private_path(Path(__file__).resolve().parents[1]/"earnings.db")

    def test_delayed_source_unknown_timestamp_and_expired_policy(self):
        self.repo.policy("fixture", dict(enabled=True, minimum_delay_days=84))
        with self.assertRaises(ValueError):
            self.add()
        f = filing()
        f["available_at"] = "2020-04-26T12:00:00Z"
        self.add(f=f)
        self.assertEqual(self.repo.facts_asof("c0", T1), [])
        self.repo.policy("fixture", dict(enabled=True))
        f = filing("unknown")
        f["announced_at"], f["retrieved_at"] = None, T2
        with self.assertRaises(ValueError):
            self.add(f=f)
        self.repo.policy("fixture", dict(enabled=True, expires_at="2000-01-01T00:00:00Z"))
        with self.assertRaises(ValueError):
            self.add(f=filing("expired"))

    def test_bad_units_periods_and_missing_not_zero(self):
        for k, v in (("period_start", "2020-02-01"), ("basis", "時点"), ("value", float("nan")), ("scope", "unknown"), ("unit", "thousandsJPY")):
            f = fact()
            f[k] = v
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.add([f])
        self.add([fact(value=None, **{}) | {"status": "missing"}])
        inp = score_input(self.repo, "c0", "2019-12-31", T1)
        self.assertEqual(scorecard.score_card(inp).band, "保留")

    def test_cumulative_difference_safeguards(self):
        prev = fact(value=120) | dict(id="p", basis="累計", period_end="2019-09-30", available_at=T0)
        cur = fact(value=200) | dict(id="c", available_at=T1)
        out = standalone(cur, prev)
        self.assertEqual(out["value"], "80")
        self.assertEqual(out["period_start"], "2019-10-01")
        self.assertEqual(out["available_at"], T1)
        for key, value in (("unit", "USD"), ("scope", "standalone"), ("accounting", "other"), ("period_start", "2018-01-01")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                standalone(cur | {key: value}, prev)

    def score_fixture(self, cid="c0", dividend="無配"):
        fs = [fact("roe", 11.5), fact("sales_yoy_pct", 8.2), fact("margin_change_pt", .3),
              fact("cfo", 150), fact("cfi", -30), fact("net_income", 100),
              fact("guidance", 1, score_fields={"value": "据え置き"}),
              fact("dividend", 0, score_fields={"change": dividend, "payout_pct": 35.0})]
        self.add(fs, cid=cid)
        return save_score(self.repo, cid, "2019-12-31", T1)

    def test_score_v2_regression_insurance_nodividend_and_unverified(self):
        result = self.score_fixture()
        inp = result["input"]
        reference = dict(symbol=inp["symbol"], period=inp["period"], company_type="一般", roe={"value": 11.5},
                         sales_yoy_pct={"value": 8.2}, margin_change_pt={"value": .3}, guidance={"value": "据え置き"},
                         fcf={"value": 120, "net_income": 100}, dividend={"change": "無配"})
        expected, actual = scorecard.score_card(reference), scorecard.score_card(inp)
        self.assertEqual((actual.total, actual.total_max, actual.band), (expected.total, expected.total_max, expected.band))
        insurance = self.score_fixture("c1")
        self.assertEqual(next(i["status"] for i in insurance["result"]["items"] if i["key"] == "fcf"), "対象外")
        self.assertTrue(inp["provenance"]["fcf"])
        fs = [fact("roe", 20) | {"status": "extracted"}]
        self.add(fs, filing("unverified", T2))
        self.assertNotIn("roe", score_input(self.repo, "c0", "2019-12-31", T2))

    def test_four_stamps_preview_skip_and_benchmark_only(self):
        sc = self.score_fixture()
        stamps = dict(announced_at=T0, material_at=T0, scored_at=T1, approved_at=T2)
        row = ledger_preview(self.repo, "c0", sc["scorecard_id"], "見送り", stamps)
        self.assertEqual(row["owner_reason"], "")
        self.assertEqual(row["bench_symbol"], "1306.T")
        self.assertEqual(row, ledger_preview(self.repo, "c0", sc["scorecard_id"], "見送り", stamps))
        px = pd.Series([100.0], index=pd.to_datetime(["2020-04-02"]))
        for key in paper_ledger.STAMPS:
            missing = dict(row) | {key: ""}
            out = paper_ledger.settle_row(missing, px, px)
            self.assertEqual(out["fill_price"], "")
        self.assertEqual(paper_ledger.settle_row(row, px, px)["fill_price"], 100)
        sc = self.score_fixture("c3")
        row = ledger_preview(self.repo, "c3", sc["scorecard_id"], "仮買い", stamps)
        self.assertEqual(row["decision"], "採点だけ")
        with self.assertRaises(ValueError):
            ledger_preview(self.repo, "c0", sc["scorecard_id"], "仮買い", stamps)

    def test_sec_mock_duplicate_restart_and_date_precision(self):
        self.u.companies["c2"]["cik"] = "9999999999"
        source = {"cik": 9999999999, "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
            dict(val=100, start="2019-01-01", end="2019-12-31", filed="2020-02-01", accn="fiction", form="10-K")]}}}}}
        sub = {"cik": "9999999999", "tickers": ["SYNTH"], "filings": {"recent": {"accessionNumber": [], "acceptanceDateTime": []}}}
        client = Mock()
        client.get.side_effect = [(source, T2), (sub, T2), (source, T2), (sub, T2)]
        import_company(self.repo, "c2", client)
        import_company(self.repo, "c2", client)
        self.assertEqual(self.repo.facts_asof("c2", T1), [])
        self.assertEqual(len(self.repo.facts_asof("c2", T2)), 1)
        client.get.side_effect = RuntimeError("network unavailable")
        with self.assertRaises(RuntimeError):
            import_company(self.repo, "c2", client)
        self.assertEqual(self.repo.db.execute("SELECT status FROM intake_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0], "failed")

    def test_sec_source_mutation_never_backdates_and_pointer_escapes(self):
        self.u.companies["c2"]["cik"] = "9999999999"
        source = {"cik": 9999999999, "facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [
            dict(val=2, start="2019-01-01", end="2019-12-31", filed="2020-02-01", accn="fiction", form="10-K")]}}}}}
        sub = {"cik": "9999999999", "tickers": ["SYNTH"], "filings": {"recent": {"accessionNumber": ["fiction"], "acceptanceDateTime": [T0]}}}
        client = Mock()
        client.get.side_effect = [(source, T1), (sub, T1)]
        import_company(self.repo, "c2", client)
        self.assertEqual(audit_sec(self.repo)["errors"], [])
        self.assertEqual(audit_sec(self.repo)["checked"], 1)
        changed = copy.deepcopy(source)
        changed["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"][0]["val"] = 1
        client.get.side_effect = [(changed, T2), (sub, T2)]
        import_company(self.repo, "c2", client)
        self.assertEqual(self.repo.facts_asof("c2", T1)[0]["value"], "2")
        self.assertEqual(self.repo.facts_asof("c2", T2)[0]["value"], "1")
        self.assertEqual(audit_sec(self.repo)["errors"], [])

    def test_sec_transport_cache_and_bounded_retry(self):
        from unittest.mock import patch
        import urllib.error
        client = SECClient(self.repo.root, sec_contact="")
        response = Mock()
        response.read.return_value = b'{"cik":9999999999}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        route = "api/xbrl/companyfacts/CIK9999999999.json"
        with patch("urllib.request.OpenerDirector.open", return_value=response) as get, patch("time.sleep"):
            first = client.get(route)
            self.assertEqual(client.get(route), first)
            self.assertEqual(get.call_count, 1)
            req = get.call_args.args[0]
            self.assertEqual("EarningsResearch/0.3", req.headers["User-agent"])
            self.assertNotIn("@", req.headers["User-agent"])
        error = urllib.error.HTTPError("https://data.sec.gov", 429, "rate", {"Retry-After": "1"}, None)
        with patch("urllib.request.OpenerDirector.open", side_effect=error) as get, patch("time.sleep") as wait:
            with self.assertRaises(urllib.error.HTTPError):
                client.get(route, refresh=True)
            self.assertEqual(get.call_count, 3)
            self.assertTrue(all(0 <= c.args[0] <= 30 for c in wait.call_args_list))
        error = urllib.error.HTTPError("https://data.sec.gov", 403, "denied", {}, None)
        with patch("urllib.request.OpenerDirector.open", side_effect=error) as get, patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                client.get(route, refresh=True)
            self.assertEqual(get.call_count, 1)
class ResearchTest(unittest.TestCase):
    setUp = StoreTest.setUp
    tearDown = StoreTest.tearDown
    add = StoreTest.add

    def setup_market(self):
        self.fid = self.add()
        self.financial_id = self.repo.facts_asof("c0", T1)[0]["id"]
        evidence = dict(source_url="https://example.org/fiction/prices", version="synthetic-v1", raw_hash=digest("synthetic"))
        days = [d.date().isoformat() for d in pd.bdate_range("2020-02-03", "2020-06-02")]
        self.days = days
        bundles = {}
        for cid in ("c0", "c4"):
            prices = []
            for d in days:
                price = (100 if d < "2020-04-01" else 60 if d < "2020-06-01" else 75) if cid == "c0" else 100
                prices.append(dict(session=d+"T00:00:00Z", available_at=d+"T06:00:00Z", open=price,
                                   close=price, volume=10000, adjusted=False, currency="JPY", **evidence))
            bundle = dict(prices=prices, actions=[], valuations=[], terms_confirmed=True,
                          actions_complete_from=days[0], actions_complete_to=days[-1])
            if cid == "c0":
                bundle["actions"] = [dict(kind="split", value=2, effective_at="2020-04-01T00:00:00Z", known_at=T1, **evidence),
                                     dict(kind="dividend", value=1, effective_at="2020-03-16T00:00:00Z", known_at=T1, **evidence)]
            import_market(self.repo, cid, bundle)
            bundles[cid] = bundle
        lookup = {r["session"][:10]: r["id"] for r in self.repo.db.execute("SELECT * FROM prices WHERE company_id='c0'")}
        vals = []
        for i, d in enumerate(days[:8] + ["2020-04-01"]):
            vals.append(dict(observed_at=d+"T06:00:00Z", available_at=d+"T06:00:00Z", per=10 if i == 7 else 20,
                             price_id=lookup[d], financial_ids=[self.financial_id], **evidence))
        import_market(self.repo, "c0", bundles["c0"] | {"prices": [], "actions": [], "valuations": vals})
        self.case = dict(id="synthetic-case", company_id="c0", benchmark_id="c4", capital=100000, lot=100, benchmark_lot=10,
                         entry_known_at=T1, data_asof="2020-07-01T00:00:00Z", entry_filing_id=self.fid,
                         horizon_months=3, mode="historical_reconstruction", entry_delay_assumption="fixed 29 days after filing",
                         trading_sessions=days)
        self.cost = dict(broker="fiction scenario", course="eshiten_kobetsu", account_type="tax_unverified",
                         effective_date="2020-01-01", source_url="https://www.e-shiten.jp/TorihikiRule/cost/",
                         checked_at="2026-12-14", slippage=.0005, spread=0, fx_spread=0)

    def test_gross_cost_split_dividend_next_open_cash_and_repeat(self):
        self.setup_market()
        r = compare_case(self.repo, self.case, self.cost)
        self.assertEqual(r["status"], "simulated")
        hold, recovered = r["results"]
        self.assertEqual(recovered["exit"], "2020-04-02")
        self.assertEqual(hold["exit"], "2020-06-02")
        self.assertEqual(hold["stock"]["gross"]["final"], 151000)
        self.assertEqual(recovered["stock"]["gross"]["final"], 121000)
        self.assertEqual(recovered["stock"]["gross"]["cash_secured"], 121000)
        self.assertGreater(recovered["stock"]["gross"]["cash_wait_days"], 0)
        self.assertLess(hold["stock"]["after_cost_before_tax"]["final"], hold["stock"]["gross"]["final"])
        self.assertIsNone(hold["stock"]["after_tax"])
        a, b = run_review(self.repo, [self.case], self.cost), run_review(self.repo, [self.case], self.cost)
        self.assertEqual(a["run_id"], b["run_id"])
        self.assertEqual(a["cases"], b["cases"])
        self.assertEqual(self.repo.db.execute("SELECT COUNT(*) FROM backtest_runs").fetchone()[0], 1)
        self.assertTrue(all(x["median_pct"] is None for x in a["distribution"]))
        self.assertEqual(len(a["config"]["code_version"]), 64)
        self.repo.policy("fixture", dict(enabled=True, reviewed_at="2020-07-01"))
        revised_policy = run_review(self.repo, [self.case], self.cost)
        self.assertNotEqual(a["run_id"], revised_policy["run_id"])

    def test_small_capital_fee_model_changes_result_and_lot(self):
        self.setup_market()
        small = self.case | {"capital": 10000}
        fee = compare_case(self.repo, small, self.cost | {"slippage": 0})["results"][0]["stock"]["after_cost_before_tax"]
        zero = compare_case(self.repo, small, self.cost | {"course": "conditional_zero", "slippage": 0})["results"][0]["stock"]["after_cost_before_tax"]
        self.assertLess(fee["final"], zero["final"])
        lots = compare_case(self.repo, small, self.cost)["results"][0]["stock"]["after_cost_before_tax"]
        self.assertEqual(lots["trades"], 0)
        self.assertEqual(lots["final"], 10000)
        with self.assertRaises(ValueError):
            compare_case(self.repo, small | {"lot": 1}, self.cost)

    def test_missing_price_no_fabricated_distribution_and_market_separation(self):
        fid = self.add()
        case = dict(id="missing", company_id="c0", benchmark_id="c4", entry_known_at=T1,
                    data_asof=T2, mode="historical_reconstruction", entry_delay_assumption="fixed", entry_filing_id=fid)
        cost = dict(broker="fiction", course="conditional_zero", account_type="unverified", effective_date="2020-01-01",
                    source_url="https://example.org/fees", checked_at="2020-01-01", slippage=0, spread=0, fx_spread=0)
        r = run_review(self.repo, [case], cost)
        self.assertEqual(r["distribution"], [])
        self.assertEqual(r["cases"][0]["status"], "pending")
        with self.assertRaises(ValueError):
            compare_case(self.repo, case | {"benchmark_id": "c5"}, cost)

    def test_calendar_gap_source_delay_future_financial_and_adjusted_rejected(self):
        self.setup_market()
        with self.repo.db:
            self.repo.db.execute("DELETE FROM prices WHERE company_id='c4' AND session LIKE '2020-04-10%'")
        self.assertEqual(compare_case(self.repo, self.case, self.cost)["status"], "pending")
        evidence = dict(source_url="https://example.org/fiction", version="v", raw_hash="fiction")
        bundle = dict(terms_confirmed=True, actions_complete_from="2020-01-01", actions_complete_to="2020-12-31", prices=[
            dict(session="2020-01-01T00:00:00Z", available_at="2020-01-01T06:00:00Z", currency="JPY", adjusted=True,
                 open=100, close=100, volume=100, **evidence)])
        with self.assertRaises(ValueError):
            import_market(self.repo, "c0", bundle)
        price_id = self.repo.db.execute("SELECT id FROM prices WHERE company_id='c0' LIMIT 1").fetchone()[0]
        bundle["prices"] = []
        bundle["valuations"] = [dict(observed_at="2019-01-01T00:00:00Z", available_at="2019-01-01T00:00:00Z", per=10,
                                     price_id=price_id, financial_ids=[self.financial_id], **evidence)]
        with self.assertRaises(ValueError):
            import_market(self.repo, "c0", bundle)
        with self.assertRaises(ValueError):
            compare_case(self.repo, self.case | {"entry_known_at": "2019-01-01T00:00:00Z"}, self.cost)

    def test_ai_closed_does_not_stop_machine_intake(self):
        self.assertFalse(check_ai_window(datetime.now(timezone.utc), {}, 1)["open"])
        self.add()
        self.assertEqual(len(self.repo.facts_asof("c0", T1)), 1)


class WindowTest(unittest.TestCase):
    def test_boundaries_freshness_errors_and_no_ai_calls(self):
        n = datetime(2020, 12, 31, 23, tzinfo=timezone.utc)
        snap = {"checked_at": n.isoformat(), "engines": {"codex": dict(available=True,
                weekly=dict(used_percent=40, reset_at=(n+timedelta(hours=1)).isoformat()),
                short=dict(used_percent=10, reset_at=(n+timedelta(hours=2)).isoformat()))}}
        self.assertTrue(check_ai_window(n, snap, 1)["open"])
        closed = []
        for seconds in (0, -1, 86400, 86401):
            s = copy.deepcopy(snap)
            s["engines"]["codex"]["weekly"]["reset_at"] = (n+timedelta(seconds=seconds)).isoformat()
            closed.append(s)
        for age in (-1, 901):
            closed.append(snap | {"checked_at": (n-timedelta(seconds=age)).isoformat()})
        for key, val in (("available", False), ("limited", True)):
            s = copy.deepcopy(snap)
            s["engines"]["codex"][key] = val
            closed.append(s)
        for bucket, value in (("weekly", 90), ("short", 90), ("weekly", float("nan"))):
            s = copy.deepcopy(snap)
            s["engines"]["codex"][bucket]["used_percent"] = value
            closed.append(s)
        for s in [*closed, {}, {"checked_at": "unknown"}]:
            self.assertFalse(check_ai_window(n, s, 1)["open"])
        self.assertFalse(check_ai_window(n, snap, 0)["open"])
        self.assertFalse(check_ai_window(n.replace(tzinfo=None), snap, 1)["open"])
        # Gate is pure; no executable/subprocess/client is accepted or called.
        self.assertNotIn("subprocess", check_ai_window.__globals__)
