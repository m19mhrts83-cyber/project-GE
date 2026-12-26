"""Observed daily evidence, without AI, orders, notifications or backdating."""
from __future__ import annotations

import argparse
import base64
import csv
import fcntl
import io
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as day_time, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

from .bridge import save_score
from .credentials import SEC_HOSTS,read_sec_contact,sec_user_agent
from .model import Universe, decimal, digest, now, private_path, stamp, write_private
from .sec import import_company
from .store import Repository

JST = ZoneInfo("Asia/Tokyo")
NY = ZoneInfo("America/New_York")


def latest_trade_date(clock):
    local=clock.astimezone(NY)
    day=local.date() if local.time()>=day_time(16,0) else local.date()-timedelta(days=1)
    while day.weekday()>=5:
        day-=timedelta(days=1)
    return day


def latest_available_date(clock):
    """Basic REST publishes a trade date at 20:15 ET, not the 16:00 close."""
    local=clock.astimezone(NY)
    day=local.date() if local.time()>=day_time(20,15) else local.date()-timedelta(days=1)
    while day.weekday()>=5:
        day-=timedelta(days=1)
    return day

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_runs(day TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, metadata TEXT);
CREATE TABLE IF NOT EXISTS daily_observations(day TEXT,company_id TEXT,kind TEXT,status TEXT,
 acquired_at TEXT,source_url TEXT,version TEXT,payload TEXT,PRIMARY KEY(day,company_id,kind));
CREATE TABLE IF NOT EXISTS daily_attempts(id TEXT PRIMARY KEY,day TEXT,company_id TEXT,kind TEXT,
 acquired_at TEXT,status TEXT,payload TEXT);
CREATE TABLE IF NOT EXISTS daily_announcements(id TEXT PRIMARY KEY,company_id TEXT,document_id TEXT,
 accepted_at TEXT,first_seen_at TEXT,source_url TEXT,version TEXT,payload TEXT);
CREATE TABLE IF NOT EXISTS daily_guidance(id TEXT PRIMARY KEY,company_id TEXT,document_id TEXT,
 acquired_at TEXT,source_url TEXT,version TEXT,status TEXT,payload TEXT);
CREATE TABLE IF NOT EXISTS market_history(id TEXT PRIMARY KEY,company_id TEXT,session_date TEXT,
 acquired_at TEXT,source_url TEXT,version TEXT,payload TEXT);
CREATE TABLE IF NOT EXISTS market_history_events(id TEXT PRIMARY KEY,company_id TEXT,event_date TEXT,
 acquired_at TEXT,source_url TEXT,version TEXT,payload TEXT);
"""


def read_massive_key(path):
    """Read only the designated literal value. Never source/evaluate a shell file."""
    path = Path(path).expanduser()
    if not path.exists():
        return None
    with path.open() as handle:
        for line in handle:
            match = re.match(r"^\s*(?:export\s+)?MASSIVE_API_KEY\s*=\s*(.*?)\s*$", line)
            if match:
                value = match[1]
                if value.startswith(('"', "'")) and value[-1:] == value[:1]:
                    value = value[1:-1]
                else:
                    value = value.split(" #", 1)[0].strip()
                if not value or any(c in value for c in ("$", "`", "\n", "\r")):
                    return None
                return value
    return None


class FetchError(Exception):
    """Safe diagnostic only: never include request headers, URL or server body."""


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if new.scheme != 'https' or (req.has_header('Authorization') and new.hostname != old.hostname) or (old.hostname in SEC_HOSTS and new.hostname not in SEC_HOSTS):
            raise FetchError('unexpected_redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HTTP:
    def __init__(self, key=None, sec_contact=None):
        self.key = key
        self.sec_contact=sec_contact
        self.last = {}

    def get(self, url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise FetchError("invalid_https_url")
        host = parsed.hostname
        if self.sec_contact and self.sec_contact in url:
            raise FetchError('contact_in_url_rejected')
        if host=='fred.stlouisfed.org' and parsed.path=='/graph/fredgraph.csv':
            from .public_csv import fetch_fred_csv
            try:
                result=fetch_fred_csv(url)
            except Exception:
                raise FetchError('public_csv_transport_unavailable') from None
            if (self.key and self.key.encode() in result['body']) or (self.sec_contact and self.sec_contact.encode() in result['body']):
                raise FetchError('secret_in_response_rejected')
            return result
        if host in SEC_HOSTS and parsed.path.startswith('/Archives/') and not self.sec_contact:
            raise FetchError('sec_contact_unset')
        interval = 13 if host == "api.massive.com" else 1.05
        headers = {"User-Agent": "EarningsResearch/0.2 LocalPersonalResearch"}
        if host in SEC_HOSTS:
            headers['User-Agent']=sec_user_agent(self.sec_contact)
        rate_key='sec' if host in SEC_HOSTS else host
        if host == "api.massive.com":
            if not self.key:
                raise FetchError("missing_massive_key")
            headers["Authorization"] = "Bearer " + self.key
        for attempt in range(3):
            time.sleep(max(0, interval - (time.monotonic() - self.last.get(rate_key, 0))))
            self.last[rate_key] = time.monotonic()
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.build_opener(SafeRedirect()).open(request, timeout=35) as response:
                    if urllib.parse.urlsplit(response.geturl()).hostname != host and host in ("api.massive.com", "data.sec.gov", "www.sec.gov"):
                        raise FetchError("unexpected_redirect")
                    raw = response.read(20_000_001)
                    content_type = response.headers.get("Content-Type", "")
                if len(raw) > 20_000_000:
                    raise FetchError("response_too_large")
                if self.key and self.key.encode() in raw:
                    raise FetchError("secret_in_response_rejected")
                if self.sec_contact and self.sec_contact.encode() in raw:
                    raise FetchError('contact_in_response_rejected')
                return dict(url=url, retrieved_at=now(), content_type=content_type,
                            sha256=digest(raw), body=raw)
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise FetchError("HTTP_" + str(exc.code)) from None
                time.sleep(min(30, 2 ** (attempt + 1)))
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise FetchError("network_unavailable") from None
                time.sleep(2 ** (attempt+1))


def envelope(response):
    return {k: v for k, v in response.items() if k != "body"} | {
        "body_base64": base64.b64encode(response["body"]).decode("ascii")}


def save_response(repo, response):
    path = repo.root / "daily_raw" / (response["sha256"] + ".json")
    # Content addressed original bytes, first retrieval provenance is retained.
    if not path.exists():
        write_private(path, envelope(response))
    return str(path.relative_to(repo.root))


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.links, self.href, self.label, self.hidden = [], [], None, [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "div", "tr", "br", "h1", "h2", "h3", "li"):
            self.text.append("\n")
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "a" and self.href:
            self.links.append((self.href, " ".join(self.label)))
            self.href = None

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)
            if self.href:
                self.label.append(data.strip())


def document_text(response):
    if "pdf" in response["content_type"].lower() or response["body"].startswith(b"%PDF"):
        from pypdf import PdfReader
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        reader = PdfReader(io.BytesIO(response["body"]))
        pages = []
        for i, page in enumerate(reader.pages[:30]):
            contents = page.get_contents()
            if contents and len(contents.get_data()) > 12_000_000:
                raise FetchError("pdf_page_too_large")
            pages.append((i + 1, page.extract_text(extraction_mode="layout") or ""))
        return pages, []
    text = response["body"].decode("utf-8", errors="replace")
    page = Page()
    page.feed(text)
    return [(1, "".join(page.text))], page.links


METRICS = {
    "revenue": r"revenue|net sales|売上(?:高|収益)?",
    "operating_income": r"operating (?:income|profit)|営業利益",
    "net_income": r"net income|net profit|当期(?:純)?利益",
    "eps": r"(?:diluted |adjusted |non-GAAP )?EPS|earnings per share|[１1]株(?:当たり|当り).*利益",
}


def extract_guidance(pages, source_url, version):
    """Conservative literal candidates; no inferred year/unit, no score promotion."""
    found = []
    for page, text in pages:
        lines = [re.sub(r"\s+", " ", s).strip() for s in text.splitlines() if s.strip()]
        for i, line in enumerate(lines):
            if not re.search(r"guidance|outlook|forecast|expects?|見通し|予想", line, re.I):
                continue
            context = " ".join(lines[max(0, i-1):min(len(lines), i+5)])[:2400]
            numbers = re.findall(r"(?<!\w)\d[\d,]*(?:\.\d+)?%?", context)
            if not numbers:
                continue
            context_metrics = [k for k, pattern in METRICS.items() if re.search(pattern, context, re.I)]
            if not context_metrics:
                continue
            line_metrics = [k for k, pattern in METRICS.items() if re.search(pattern, line, re.I)]
            metric = line_metrics[0] if len(line_metrics)==1 else "mixed_or_unresolved"
            period = re.search(r"(?:fiscal (?:year|quarter)|full.year|FY|第\s*[1-4１-４]\s*四半期|\d{4}年[^。]{0,20}期)[^.;。]{0,45}", context, re.I)
            # Only an amount on the guidance line itself gets a typed amount.
            amount_pattern = r"(?:\$|USD\s*)(\d[\d,]*(?:\.\d+)?)\s*(?:(?:to|[-–])\s*\$?(\d[\d,]*(?:\.\d+)?))?\s*(billion|million)?"
            amount = re.search(amount_pattern, line, re.I)
            yen = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(百万円|億円|千円|円)", line)
            typed = None
            unique_amount = len(re.findall(amount_pattern,line,re.I))==1 and len(line_metrics)==1
            if amount and unique_amount and (not amount[2] or len(re.findall(r"(?:\$|USD\s*)\d",line))<=2):
                scale = {"billion": 1_000_000_000, "million": 1_000_000}.get((amount[3] or "").lower(), 1)
                from decimal import Decimal
                typed = dict(currency="USD", unit="USD/shares" if metric == "eps" else "USD",
                             low=str(Decimal(amount[1].replace(",", ""))*scale),
                             high=str(Decimal((amount[2] or amount[1]).replace(",", ""))*scale))
            elif yen and len(line_metrics)==1 and len(re.findall(r"\d[\d,]*(?:\.\d+)?\s*(?:百万円|億円|千円|円)",line))==1:
                from decimal import Decimal
                scale = {"百万円": 1_000_000, "億円": 100_000_000, "千円": 1000, "円": 1}[yen[2]]
                value = str(Decimal(yen[1].replace(",", ""))*scale)
                typed = dict(currency="JPY", unit="JPY/shares" if metric == "eps" else "JPY", low=value, high=value)
            found.append(dict(metric=metric, literal_numbers=numbers, amount=typed,
                              period_text=period[0] if period else None, context=context,
                              status="extracted", review_status="pending",
                              pending_reason="machine candidate; context, actual/forecast columns and period need review",
                              page=page, line=i+1, source_url=source_url, version=version))
    return list({digest(x): x for x in found}.values())


def init_daily(repo):
    repo.db.executescript(SCHEMA)


def record(repo, day, cid, kind, result, replace_success=False):
    if cid != "__fx__":
        cid = repo.universe.resolve(cid)["company_id"]
    status = result["status"]
    acquired = result.get("acquired_at", now())
    payload = json.dumps(result, ensure_ascii=False)
    with repo.db:
        repo.db.execute("INSERT OR IGNORE INTO daily_attempts VALUES (?,?,?,?,?,?,?)",
                        (digest([day, cid, kind, acquired, result]), day, cid, kind, acquired, status, payload))
        repo.db.execute("""INSERT INTO daily_observations VALUES (?,?,?,?,?,?,?,?)
          ON CONFLICT(day,company_id,kind) DO UPDATE SET status=excluded.status,
          acquired_at=excluded.acquired_at,source_url=excluded.source_url,version=excluded.version,payload=excluded.payload
          WHERE daily_observations.status != 'succeeded' OR ?""", (day, cid, kind, status, acquired,
                          result.get("source_url"), result.get("version"), payload,replace_success))


def run_part(repo, day, cid, kind, fn, source_url=None):
    existing = repo.db.execute("SELECT status FROM daily_observations WHERE day=? AND company_id=? AND kind=?", (day,cid,kind)).fetchone()
    refresh=getattr(repo,'daily_refresh',False)
    if existing and existing[0] == "succeeded" and not refresh:
        return
    try:
        result = fn()
    except Exception as exc:
        result = dict(status="failed", acquired_at=now(), error=str(exc) if isinstance(exc, FetchError) else type(exc).__name__)
    if not result.get('source_url'):
        result['source_url']=source_url or 'local://'+kind
    if not result.get('version'):
        result['version']=digest(result)
    record(repo, day, cid, kind, result,replace_success=refresh)


class Daily:
    def __init__(self, repo, config, http, day, *, clock=None, edinet_key=None):
        self.repo, self.config, self.http, self.day = repo, config, http, day
        self.clock = clock or datetime.now(timezone.utc)
        self.cutoff = stamp(self.clock.isoformat())
        self.sec_cache = {}
        self.edinet_key=edinet_key
        self.companies = [repo.universe.resolve(c) for c in config["companies"]]
        self.price_companies = [repo.universe.resolve(c) for c in config["price_companies"]]
        if len({c["company_id"] for c in self.companies}) != len(self.companies):
            raise ValueError("Duplicate daily company")
        for c in self.price_companies:
            if c["market"] != "US":
                raise ValueError("Massive price target must be US")

    def sec_json(self, route):
        if route not in self.sec_cache:
            r = self.http.get("https://data.sec.gov/" + route)
            save_response(self.repo, r)
            self.sec_cache[route] = (json.loads(r["body"]), r["retrieved_at"])
        return self.sec_cache[route]

    def get(self, route, refresh=False):
        return self.sec_json(route)

    def price(self, company):
        if not self.http.key:
            return dict(status="pending", reason="price_pending_missing_massive_key", acquired_at=now())
        desired_day=latest_trade_date(self.clock)
        trade_day = latest_available_date(self.clock)
        url = f"https://api.massive.com/v1/open-close/{urllib.parse.quote(company['symbol'], safe='')}/{trade_day}?adjusted=false"
        try:
            r = self.http.get(url)
        except FetchError as exc:
            if str(exc)=='HTTP_404':
                return dict(status='pending',reason='market_closed_or_no_data',source_url=url,acquired_at=now())
            raise
        data = json.loads(r["body"])
        if data.get("status") in ("NOT_FOUND", "NO_DATA"):
            return dict(status="pending", reason="market_closed_or_no_data", acquired_at=r["retrieved_at"], source_url=url, version=r["sha256"])
        if data.get("symbol") != company["symbol"] or data.get("from") != str(trade_day):
            raise FetchError("price_identity_or_date_mismatch")
        for k in ("open", "close"):
            if float(decimal(data[k])) <= 0:
                raise FetchError("invalid_price")
        raw_path = save_response(self.repo, r)
        lagged=trade_day<desired_day
        return dict(status="pending" if lagged else "succeeded", acquired_at=r["retrieved_at"], source_url=url, version=r["sha256"],
                    requested_trade_date=str(desired_day),reason='latest_close_not_released_on_basic_until_20_15_ET; earlier_close_captured' if lagged else None,
                    trade_date=str(trade_day), raw_path=raw_path, open=decimal(data["open"]), close=decimal(data["close"]),
                    currency="USD", adjusted=False, session_definition="daily open-close; preMarket/afterHours separate",
                    extra_sessions={k: data[k] for k in ("preMarket", "afterHours", "overnight", "overnightTrading") if k in data},
                    fill_eligible=False, note="snapshot only; no paper fill, dividend/split and opening auction review required")

    def save_document(self, c, document_id, accepted, url, period_end, extra=None):
        r = self.http.get(url)
        raw_path = save_response(self.repo, r)
        source = "daily-official-document"
        self.repo.policy(source, dict(enabled=True, use="local private observation", checked_at=now()))
        filing = dict(source=source, document_id=c["company_id"]+":"+document_id, version=r["sha256"],
                      source_url=url, announced_at=accepted, retrieved_at=r["retrieved_at"],
                      available_at=max(accepted or r["retrieved_at"], r["retrieved_at"]), period_end=period_end,
                      historical_reconstruction=False, extra=extra or {})
        fid = self.repo.ingest(c["company_id"], filing, [], envelope(r)) if period_end else None
        pages, links = document_text(r)
        candidates = extract_guidance(pages, url, r["sha256"])
        with self.repo.db:
            for g in candidates:
                self.repo.db.execute("INSERT OR IGNORE INTO daily_guidance VALUES (?,?,?,?,?,?,?,?)",
                    (digest([c["company_id"], document_id, g]),c["company_id"],document_id,r["retrieved_at"],url,r["sha256"],"extracted",json.dumps(g,ensure_ascii=False)))
        return dict(filing_id=fid,raw_path=raw_path,source_url=url,version=r["sha256"],
                    acquired_at=r["retrieved_at"],guidance_candidates=len(candidates)), links

    def submissions(self, c):
        route = f"submissions/CIK{int(c['cik']):010d}.json"
        sub, retrieved = self.sec_json(route)
        if int(sub["cik"]) != int(c["cik"]) or c["symbol"] not in sub.get("tickers", []):
            raise FetchError("sec_identity_mismatch")
        recent = sub["filings"]["recent"]
        records = [dict(zip(recent, values)) for values in zip(*recent.values())]
        eligible = [r for r in records if r.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A") or
                    (r.get("form") in ("8-K", "8-K/A") and re.search(r"(?:^|[,;\s])2\.02(?:$|[,;\s])", r.get("items", "")))]
        boundary = datetime.combine(date.fromisoformat(self.day), day_time(), JST).astimezone(timezone.utc).isoformat()
        new, baseline, retries = [], [], []
        for item in eligible:
            accepted = stamp(item["acceptanceDateTime"])
            if accepted > self.cutoff:
                continue
            accn = item["accessionNumber"]
            known=self.repo.db.execute("SELECT payload FROM daily_announcements WHERE company_id=? AND document_id=?", (c["company_id"],accn)).fetchone()
            if known:
                if json.loads(known[0]).get("raw_status") != "succeeded":
                    retries.append(item)
                continue
            if accepted >= boundary:
                new.append(item)
            elif (not any(x["form"].startswith("8-K") for x in baseline) and item["form"].startswith("8-K")) or (not any(not x["form"].startswith("8-K") for x in baseline) and not item["form"].startswith("8-K")):
                baseline.append(item)
        # Only bootstrap older material once per company; subsequent runs use last
        # successful scan, including submissions missed during downtime.
        if self.repo.db.execute('SELECT 1 FROM daily_announcements WHERE company_id=? LIMIT 1',(c['company_id'],)).fetchone():
            baseline=[]
        prior = self.repo.db.execute("SELECT payload FROM daily_observations WHERE company_id=? AND kind='submissions' AND status='succeeded' ORDER BY day DESC LIMIT 1", (c["company_id"],)).fetchone()
        if prior:
            since = json.loads(prior[0])["acquired_at"]
            new = [r for r in eligible if since < stamp(r["acceptanceDateTime"]) <= self.cutoff and not self.repo.db.execute("SELECT 1 FROM daily_announcements WHERE company_id=? AND document_id=?", (c["company_id"],r["accessionNumber"])).fetchone()]
            baseline = []
        documents, failures = [], []
        contact_missing=not getattr(self.http,'sec_contact',None)
        for item in (retries + new + baseline)[:5]:
            accn = item["accessionNumber"]
            prefix = f"https://www.sec.gov/Archives/edgar/data/{int(c['cik'])}/{accn.replace('-', '')}/"
            primary = item["primaryDocument"]
            if "/" in primary or ".." in primary:
                raise FetchError("invalid_primary_document")
            url = prefix + primary
            accepted = stamp(item["acceptanceDateTime"])
            prior_meta=self.repo.db.execute("SELECT payload FROM daily_announcements WHERE company_id=? AND document_id=?",(c["company_id"],accn)).fetchone()
            meta = json.loads(prior_meta[0]) if prior_meta else dict(form=item["form"],items=item.get("items"),is_new=item in new,observed_day=self.day,raw_status="pending")
            # Detection is durable even if downloading the source fails.
            with self.repo.db:
                self.repo.db.execute("INSERT OR IGNORE INTO daily_announcements VALUES (?,?,?,?,?,?,?,?)",
                    (digest([c["company_id"],accn]),c["company_id"],accn,accepted,retrieved,url,digest(item),json.dumps(meta)))
            if contact_missing:
                continue
            try:
                document_start=len(documents)
                result, links = self.save_document(c,accn,accepted,url,item.get("reportDate") or None,meta)
                documents.append(result)
                if item["form"].startswith("8-K"):
                    exhibits = []
                    for href,label in links:
                        target = urllib.parse.urljoin(url,href)
                        if target.startswith(prefix) and re.search(r"ex(?:hibit)?[-_]?99|99\.1", href+" "+label,re.I) and re.search(r"\.(?:htm|html|pdf)(?:$|\?)",target,re.I):
                            exhibits.append(target)
                    for exhibit in list(dict.fromkeys(exhibits))[:2]:
                        ex, _ = self.save_document(c,accn+":"+digest(exhibit)[:12],accepted,exhibit,item.get("reportDate") or None,meta)
                        documents.append(ex)
                meta.update(raw_status="succeeded",documents=documents[document_start:])
                with self.repo.db:
                    self.repo.db.execute("UPDATE daily_announcements SET payload=? WHERE company_id=? AND document_id=?", (json.dumps(meta),c["company_id"],accn))
            except Exception as exc:
                failures.append(dict(document_id=accn,error=str(exc) if isinstance(exc,FetchError) else type(exc).__name__))
        return dict(status="pending" if contact_missing else "failed" if failures else "pending" if len(retries+new+baseline)>5 else "succeeded",acquired_at=retrieved,
                    reason='sec_contact_unset' if contact_missing else None,contact_configured=not contact_missing,
                    source_url="https://data.sec.gov/"+route,version=digest(sub),new_announcements=len(new),
                    baseline_announcements=len(baseline),documents=documents,failures=failures,
                    observed_documents=len(new+baseline),retry_documents=len(retries),limit_per_run=5)

    def ir(self,c):
        cfg=self.config.get("ir",{}).get(c["company_id"])
        if not cfg:
            return dict(status="pending",reason="official_ir_source_not_configured",acquired_at=now())
        url=cfg["url"]
        try:
            r=self.http.get(url)
        except FetchError as exc:
            if str(exc)=='HTTP_403':
                return dict(status='pending',reason='official_ir_access_restricted_403; source_review_required',
                            acquired_at=now(),source_url=url,error='HTTP_403')
            raise
        raw_path=save_response(self.repo,r)
        pages,links=document_text(r)
        allowed_hosts=set(cfg.get("document_hosts",[])) | {urllib.parse.urlsplit(url).hostname}
        results=[]
        for href,label in links:
            target=urllib.parse.urljoin(url,href)
            pattern=cfg.get('link_pattern',r"決算短信|consolidated financial results|summary.*financial|financial results|summary report|tanshin")
            if urllib.parse.urlsplit(target).hostname in allowed_hosts and re.search(pattern,label+' '+href.replace('_',' '),re.I) and re.search(r"\.(?:pdf|html?|xhtml)(?:$|[?&#])",target,re.I):
                results.append(dict(url=target,label=label))
        previous=self.repo.db.execute("SELECT payload FROM daily_observations WHERE company_id=? AND kind='ir' AND status='succeeded' ORDER BY day DESC LIMIT 1",(c["company_id"],)).fetchone()
        old=json.loads(previous[0]).get("links",[]) if previous else []
        added=[x for x in results if x not in old]
        documents,failures=[],[]
        candidates=added if previous else results[:2] # bounded initial baseline
        captured=set()
        for row in self.repo.db.execute("SELECT payload FROM daily_attempts WHERE company_id=? AND kind='ir'",(c['company_id'],)):
            captured.update(x['source_url'] for x in json.loads(row[0]).get('documents',[]))
        remaining=[x for x in candidates if x['url'] not in captured]
        for item in remaining[:2]:
            try:
                doc,_=self.save_document(c,digest(item["url"]),None,item["url"],None,
                                         dict(period_unknown=True,link_label=item["label"]))
                documents.append(doc)
            except Exception as exc:
                failures.append(dict(source_url=item["url"],error=str(exc) if isinstance(exc,FetchError) else type(exc).__name__))
        return dict(status="failed" if failures else "pending" if not results or len(remaining)>2 else "succeeded",acquired_at=r["retrieved_at"],source_url=url,
                    version=r["sha256"],raw_path=raw_path,links=results,new_links=len(added) if previous else 0,
                    baseline=not bool(previous),documents=documents,failures=failures,
                    backlog=max(0,len(remaining)-2),
                    reason="result_links_not_machine_readable" if not results else None,
                    extraction_note="page/link observation; no inferred publication time or accounting period")

    def fx(self):
        end=self.clock.astimezone(JST).date()
        start=end-timedelta(days=28)
        url='https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXJPUS'
        r=self.http.get(url)
        rows=list(csv.DictReader(r["body"].decode().splitlines()))
        valid=[x for x in rows if x.get("DEXJPUS") not in (None,"",".") and str(start)<=x.get("observation_date","")<=str(end)]
        if not valid:
            raise FetchError("fred_no_observations")
        last=max(valid,key=lambda x:x["observation_date"])
        value=decimal(last["DEXJPUS"])
        if float(value)<=0:
            raise FetchError("invalid_fx")
        return dict(status="succeeded",acquired_at=r["retrieved_at"],source_url=url,version=r["sha256"],
                    raw_path=save_response(self.repo,r),observation_date=last["observation_date"],value=value,
                    unit="JPY per USD",available_at=r["retrieved_at"],
                    note="reference noon rate; publication/retrieval lag retained, not executable FX")

    def score(self,c):
        asof=now()
        row=self.repo.db.execute("SELECT MAX(period_end) FROM filings WHERE company_id=? AND available_at<=? AND source!='daily-official-document'",(c["company_id"],asof)).fetchone()
        period=row[0] or self.day
        score=save_score(self.repo,c["company_id"],period,asof)
        return dict(status="succeeded",acquired_at=asof,source_url="local://scorecard-v2",version=digest(score),
                    period_end=period,score=score,decision="採点だけ" if c["role"]=="benchmark" else "未判断",
                    owner_reason="",approved_at=None,note="pending scores retained; no AI, no approval, no ledger write")

    def guidance_summary(self,c):
        rows=self.repo.db.execute("SELECT id,payload,acquired_at,source_url,version FROM daily_guidance WHERE company_id=? AND acquired_at<=? ORDER BY acquired_at DESC",(c["company_id"],now())).fetchall()
        return dict(status="succeeded" if rows else "pending",acquired_at=now(),
                    source_url=rows[0]["source_url"] if rows else None,version=digest([r["id"] for r in rows]),
                    candidates=[dict(r) | {"payload":json.loads(r["payload"])} for r in rows[:100]],
                    reason=None if rows else "no_machine_extractable_guidance; source failures or review pending")

    def run(self, report_root):
        init_daily(self.repo)
        phase='final' if self.clock.astimezone(JST).time()>=day_time(10,30) else 'provisional'
        prior=self.repo.db.execute('SELECT metadata FROM daily_runs WHERE day=?',(self.day,)).fetchone()
        previous=json.loads(prior[0]) if prior else {}
        # A manual run before the scheduled capture must not freeze yesterday's
        # close or hide filings arriving before 10:30. Attempts remain immutable.
        self.repo.daily_refresh=bool(prior and previous.get('snapshot_phase','provisional')=='provisional' and phase=='final')
        with self.repo.db:
            self.repo.db.execute("INSERT OR IGNORE INTO daily_runs VALUES (?,?,NULL,?)",(self.day,self.cutoff,json.dumps(dict(universe_hash=self.repo.universe.hash,config_hash=digest(self.config),ai_calls=0))))
        for c in self.price_companies:
            run_part(self.repo,self.day,c["company_id"],"price",lambda c=c:self.price(c),"https://api.massive.com/v1/open-close/"+c["symbol"])
        edinet=None
        if self.config.get('edinet',{}).get('enabled'):
            from .edinet import Intake,Client
            edinet=Intake(self.repo,Client(self.repo.root,self.edinet_key),[c['company_id'] for c in self.companies if c['market']=='JP'],clock=self.clock)
        for c in self.companies:
            cid=c["company_id"]
            if c['market']=='JP':
                run_part(self.repo,self.day,cid,'price',lambda:dict(status='pending',reason='japanese_daily_price_source_not_connected; no registration attempted',acquired_at=now()))
            if c.get("cik"):
                run_part(self.repo,self.day,cid,"submissions",lambda c=c:self.submissions(c),f"https://data.sec.gov/submissions/CIK{int(c['cik']):010d}.json")
                def facts(c=c):
                    r=import_company(self.repo,c["company_id"],self,refresh=True)
                    return dict(status="succeeded",acquired_at=now(),source_url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(c['cik']):010d}.json",version=digest(r),**r)
                run_part(self.repo,self.day,cid,"financials",facts,f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(c['cik']):010d}.json")
            else:
                alternative=None
                if edinet:
                    run_part(self.repo,self.day,cid,'edinet',lambda c=c:edinet.company(c),'https://api.edinet-fsa.go.jp/api/v2/documents.json')
                    row=self.repo.db.execute("SELECT payload FROM daily_observations WHERE day=? AND company_id=? AND kind='edinet'",(self.day,cid)).fetchone()
                    candidate=json.loads(row[0]) if row else {}
                    if candidate.get('status')=='succeeded' and self.config['edinet'].get('ir_fallback'):
                        alternative=candidate|dict(reason='EDINET statutory report alternative; official IR web page not acquired')
                def ir_with_alternative(c=c,alternative=alternative):
                    primary=self.ir(c)
                    if primary.get('status')!='succeeded' and alternative:
                        return alternative|dict(ir_web_status=primary.get('status'),ir_web_reason=primary.get('reason') or primary.get('error'))
                    return primary
                run_part(self.repo,self.day,cid,"ir",ir_with_alternative,self.config.get("ir",{}).get(cid,{}).get("url"))
            run_part(self.repo,self.day,cid,"guidance",lambda c=c:self.guidance_summary(c))
            run_part(self.repo,self.day,cid,"score",lambda c=c:self.score(c))
        run_part(self.repo,self.day,"__fx__","fx",self.fx,'https://fred.stlouisfed.org/series/DEXJPUS')
        rows=[dict(r) for r in self.repo.db.execute("SELECT * FROM daily_observations WHERE day=? ORDER BY company_id,kind",(self.day,))]
        totals={s:sum(r["status"]==s for r in rows) for s in ("succeeded","pending","failed")}
        summary=dict(day=self.day,finished_at=now(),totals=totals,observations=len(rows),ai_calls=0,
                     universe_hash=self.repo.universe.hash,config_hash=digest(self.config),
                     snapshot_phase=phase,
                     score_pending=sum(json.loads(r["payload"]).get("score",{}).get("result",{}).get("band")=="保留" for r in rows if r["kind"]=="score"),
                     new_announcements=sum(json.loads(r[0]).get("observed_day")==self.day and json.loads(r[0]).get("is_new",False) for r in self.repo.db.execute("SELECT payload FROM daily_announcements WHERE document_id NOT LIKE 'EDINET:%'")),
                     new_edinet_filings=sum(json.loads(r[0]).get('observed_day')==self.day and json.loads(r[0]).get('is_new',False) for r in self.repo.db.execute("SELECT payload FROM daily_announcements WHERE document_id LIKE 'EDINET:%'")),
                     new_ir_links=sum(json.loads(r["payload"]).get("new_links",0) for r in rows))
        lines=[f"# 決算DBの日次記録 {self.day}","",f"取得成功 {totals['succeeded']} / 保留 {totals['pending']} / 失敗 {totals['failed']}（処理項目数）",f"新しいSEC決算発表 {summary['new_announcements']} / 日本IRの新リンク {summary['new_ir_links']} / 採点保留 {summary['score_pending']}","AI呼出し0。本人判断・仮約定・外部通知なし。", ""]
        for r in rows:
            p=json.loads(r["payload"])
            label="USD/JPY" if r["company_id"]=="__fx__" else self.repo.universe.resolve(r["company_id"])["symbol"]
            detail=p.get("reason") or p.get("error") or ("原文取得失敗あり" if p.get("failures") else "記録済み")
            lines.append(f"- {label} / {r['kind']}: {r['status']} — {detail}")
        lines += ['',f"EDINETの新しい提出 {summary['new_edinet_filings']}件（初回の過去分baselineは除く）。"]
        lines += ["", "各行の取得時刻・出所URL・版・失敗理由・原文参照はSQLiteのdaily_observations/daily_attempts。成功項目は当日固定し、再実行で上書きしない。", "古い決算の初回収集はbaselineで、新発表件数と分ける。会社予想は数値候補をextractedのまま保存し、採点へ自動昇格しない。"]
        write_private(Path(report_root)/(self.day.replace("-","")+".md"),"\n".join(lines)+"\n")
        write_private(self.repo.root/"daily"/(self.day+".json"),summary)
        with self.repo.db:
            self.repo.db.execute("UPDATE daily_runs SET finished_at=?,metadata=? WHERE day=?",(summary["finished_at"],json.dumps(summary),self.day))
        return summary


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",default=str(Path.home()/".jarvis_state/earnings_db"))
    ap.add_argument("--universe",required=True)
    ap.add_argument("--config",required=True)
    ap.add_argument("--secrets-file",default=str(Path.home()/"git-repos/.env.jarvis_private"))
    ap.add_argument("--reports",default=str(Path.home()/".jarvis_reports/earnings_db/daily"))
    args=ap.parse_args()
    root=private_path(args.root)
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (root/"daily.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print("Daily capture already running")
            return 0
        repo=None
        try:
            repo=Repository(root,Universe.load(args.universe))
            config=json.loads(Path(args.config).expanduser().read_text())
            current=datetime.now(timezone.utc)
            edinet_key=None
            if config.get('edinet',{}).get('enabled'):
                from .edinet import read_key
                edinet_key=read_key(args.secrets_file)
            daily=Daily(repo,config,HTTP(read_massive_key(args.secrets_file),read_sec_contact(args.secrets_file)),current.astimezone(JST).date().isoformat(),clock=current,edinet_key=edinet_key)
            result=daily.run(args.reports)
            from .mirror import after_daily
            after_daily(repo,config,args.secrets_file,result,args.reports)
            print(json.dumps(result,ensure_ascii=False))
            return 0  # partial failures are durable and summarized; other sources continue
        except Exception as exc:
            # Deliberately no traceback or arbitrary exception text: credentials stay private.
            write_private(root/"daily-fatal.json",dict(at=now(),error=type(exc).__name__))
            print("Daily capture failed; see private daily-fatal.json")
            return 1
        finally:
            if repo:
                repo.close()


if __name__=="__main__":
    raise SystemExit(main())
