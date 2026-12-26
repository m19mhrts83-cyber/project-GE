"""Bounded two-year Massive intake. Unverified session opens never become fills."""
import argparse
import json
import fcntl
import urllib.parse
from datetime import datetime,timedelta,timezone
from pathlib import Path

from .daily import HTTP,NY,FetchError,init_daily,read_massive_key,save_response,latest_available_date
from .model import Universe,decimal,digest,now,write_private
from .store import Repository


def check_identity(c,data):
    if data.get('status') not in (None,'OK','DELAYED') or not isinstance(data.get('results',[]),list):
        raise FetchError('invalid_history_response')
    if data.get("ticker",c["symbol"])!=c["symbol"]:
        raise FetchError("history_identity_mismatch")


def ingest_bars(repo,c,response):
    repo.universe.resolve(c["company_id"])
    data=json.loads(response["body"])
    check_identity(c,data)
    if data.get("adjusted") is not False:
        raise FetchError("unadjusted_history_required")
    raw_path=save_response(repo,response)
    sessions=[]
    with repo.db:
        for item in data.get("results",[]):
            dt=datetime.fromtimestamp(item["t"]/1000,timezone.utc).astimezone(NY)
            # New overnight bars are stamped the previous evening. Preserve the
            # native timestamp plus provider date rule; never label it 09:30.
            session=(dt.date()+timedelta(days=1) if dt.hour>=21 and dt.date().isoformat()>="2026-12-06" else dt.date()).isoformat()
            for field in ("o","h","l","c"):
                if float(decimal(item[field]))<=0:
                    raise FetchError("invalid_history_bar")
            payload=dict(original=item,raw_path=raw_path,adjusted=False,currency="USD",
                         provider_bar_timestamp=dt.isoformat(),session_date=session,
                         open_definition="provider regular-session eligible OHLC, 09:30-16:00 ET; exact opening auction unverified",
                         definition_source="https://massive.com/blog/us-equities-move-to-23-5-trading",
                         fill_eligible=False,research_eligible=False,needs_opening_auction_verification=True)
            key=digest([c["company_id"],session,response["sha256"]])
            repo.db.execute("INSERT OR IGNORE INTO market_history VALUES (?,?,?,?,?,?,?)",
                (key,c["company_id"],session,response["retrieved_at"],response["url"],response["sha256"],json.dumps(payload)))
            sessions.append(session)
    return sorted(set(sessions))


def ingest_events(repo,c,kind,response):
    repo.universe.resolve(c["company_id"])
    data=json.loads(response["body"])
    check_identity(c,data)
    raw_path=save_response(repo,response)
    count=0
    with repo.db:
        for item in data.get("results",[]):
            if item.get("ticker")!=c["symbol"]:
                raise FetchError("event_identity_mismatch")
            event_date=item.get("ex_dividend_date") if kind=="dividend" else item.get("execution_date")
            if not event_date:
                raise FetchError("event_date_missing")
            if kind=="dividend":
                decimal(item["cash_amount"])
            else:
                if float(decimal(item["split_from"]))<=0 or float(decimal(item["split_to"]))<=0:
                    raise FetchError("invalid_split")
            payload=dict(kind=kind,original=item,raw_path=raw_path,status="extracted",
                         available_at=response["retrieved_at"],historical_reconstruction=True)
            repo.db.execute("INSERT OR IGNORE INTO market_history_events VALUES (?,?,?,?,?,?,?)",
                (digest([c["company_id"],kind,item]),c["company_id"],event_date,response["retrieved_at"],response["url"],response["sha256"],json.dumps(payload)))
            count+=1
    return count


def backfill(repo,identities,http):
    init_daily(repo)
    end=latest_available_date(datetime.now(timezone.utc))
    # Free history is rolling. Add a two-day margin at the oldest boundary.
    start=datetime.now(timezone.utc).astimezone(NY).date()-timedelta(days=728)
    results=[]
    for identity in identities:
        c=repo.universe.resolve(identity)
        if c["market"]!="US":
            raise ValueError("US history only")
        base="https://api.massive.com"
        item=dict(company_id=c["company_id"],symbol=c["symbol"],requested_from=str(start),requested_to=str(end),failures=[])
        if not http.key:
            item.update(status="pending",reason="missing_massive_key")
            results.append(item)
            continue
        url=f"{base}/v2/aggs/ticker/{urllib.parse.quote(c['symbol'],safe='')}/range/1/day/{start}/{end}?adjusted=false&sort=asc&limit=50000"
        try:
            r=http.get(url)
            payload=json.loads(r["body"])
            if payload.get("next_url"):
                raise FetchError("unexpected_bar_pagination")
            sessions=ingest_bars(repo,c,r)
            item.update(bar_rows=len(sessions),first=min(sessions,default=None),last=max(sessions,default=None),sessions=sessions,
                        weekday_gaps=[(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)
                                      if (start+timedelta(days=i)).weekday()<5 and (start+timedelta(days=i)).isoformat() not in sessions],
                        gap_note="weekday gaps include US exchange holidays; do not fill or call them errors without calendar evidence")
        except Exception as exc:
            item["failures"].append(dict(kind="bars",error=str(exc) if isinstance(exc,FetchError) else type(exc).__name__))
        for kind,endpoint,field in (("dividend","dividends","ex_dividend_date"),("split","splits","execution_date")):
            try:
                event_url=f"{base}/stocks/v1/{endpoint}?ticker={urllib.parse.quote(c['symbol'],safe='')}&{field}.gte={start}&{field}.lte={end}&limit=1000"
                r=http.get(event_url)
                data=json.loads(r["body"])
                if data.get("next_url"):
                    raise FetchError("unexpected_event_pagination")
                item[kind+"_rows"]=ingest_events(repo,c,kind,r)
            except Exception as exc:
                item["failures"].append(dict(kind=kind,error=str(exc) if isinstance(exc,FetchError) else type(exc).__name__))
        item["status"]="failed" if item["failures"] else "succeeded"
        results.append(item)
    nonempty=[set(x["sessions"]) for x in results if x.get("sessions")]
    common=set.intersection(*nonempty) if nonempty else set()
    for r in results:
        r["missing_vs_other_target_sessions"]=sorted(set.union(*nonempty)-set(r.get("sessions",[]))) if nonempty else []
    report=dict(checked_at=now(),results=results,common_sessions=len(common),
                price_rows=sum(r.get("bar_rows",0) for r in results),
                note="raw aggregate history only; not regular-auction fills; gaps and event coverage must be reviewed",investment_status="pending")
    write_private(repo.root/"history"/"massive-two-years.json",report)
    return report


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",default=str(Path.home()/".jarvis_state/earnings_db"))
    ap.add_argument("--universe",required=True)
    ap.add_argument("--config",required=True)
    ap.add_argument("--secrets-file",default=str(Path.home()/"git-repos/.env.jarvis_private"))
    args=ap.parse_args()
    repo=Repository(args.root,Universe.load(args.universe))
    lock=(repo.root/'daily.lock').open('a')
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        config=json.loads(Path(args.config).expanduser().read_text())
        result=backfill(repo,config["price_companies"],HTTP(read_massive_key(args.secrets_file)))
        print(json.dumps(dict(price_rows=result["price_rows"],status_counts={s:sum(x["status"]==s for x in result["results"]) for s in ("succeeded","pending","failed")})))
        return 0
    except Exception as exc:
        write_private(repo.root/"history-fatal.json",dict(at=now(),error=type(exc).__name__))
        print("History intake failed; private diagnostic saved")
        return 1
    finally:
        lock.close()
        repo.close()


if __name__=="__main__":
    raise SystemExit(main())
