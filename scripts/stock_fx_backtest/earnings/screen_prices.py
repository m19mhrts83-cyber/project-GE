"""Daily Japanese closes from J-Quants (Free: twelve weeks late), and PER/PBR.

Prices live in their own database on this Mac and are not mirrored; only the two
ratios are. A ratio is dated by its price: it uses reports published before that
day, so a late price is never combined with a report nobody had seen yet.
"""
import argparse
import fcntl
import json
import re
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path

from .edinet import EDINETError,NoRedirect
from .model import Universe,digest,now,private_path,write_private

SOURCE='jquants-free-12w'
BASE='https://api.jquants.com/v2/'
DELAY=84                 # days; the plan refuses anything newer
LIMITS=dict(max_requests=150,lookback_days=500,spacing=15,max_minutes=60)   # the plan allows 5 a minute
MAX_STALE=10             # days a last traded close may be older than the newest session
MAX_REPORT_AGE=460       # days from fiscal year end to the price
STOP=('jquants_http_401','jquants_http_403','jquants_http_429')
TABLES='''
CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY,rows INTEGER NOT NULL,sha256 TEXT NOT NULL,retrieved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS closes(code TEXT NOT NULL,day TEXT NOT NULL,close TEXT,volume TEXT,turnover TEXT,factor TEXT NOT NULL,event TEXT,PRIMARY KEY(code,day)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS closes_events ON closes(code,day) WHERE factor<>'1' OR event IS NOT NULL;
'''


class PriceError(EDINETError):pass


def read_key(path):
    path=Path(path).expanduser()
    for line in path.read_text().splitlines() if path.exists() else ():
        match=re.match(r'^\s*(?:export\s+)?JQUANTS_API_KEY\s*=\s*(.*?)\s*$',line)
        if match:
            value=match[1]
            value=value[1:-1] if value[:1] in ('"',"'") and value[-1:]==value[:1] else value.split(' #',1)[0].strip()
            return value if re.fullmatch(r'[\x21-\x7e]{16,512}',value) else None
    return None


class Client:
    def __init__(self,key,*,opener=None,sleep=time.sleep,spacing=LIMITS['spacing']):
        if opener is None:
            import certifi
            opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())))
        self.key=key;self.opener=opener;self.sleep=sleep;self.spacing=spacing;self.last=None;self.requests=0

    def page(self,day,token=None):
        """The key travels in one header only; it is in no URL, log or error text."""
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day) or (token is not None and not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,4000}',token)):raise PriceError('invalid_jquants_route')
        if self.last is not None:self.sleep(max(0,self.spacing-(time.monotonic()-self.last)))
        self.last=time.monotonic();self.requests+=1
        url=BASE+'equities/bars/daily?date='+day+('&pagination_key='+urllib.request.quote(token,safe='') if token else '')
        try:
            with self.opener.open(urllib.request.Request(url,headers={'x-api-key':self.key,'User-Agent':'EarningsResearch/0.2 LocalPersonalResearch'}),timeout=60) as response:body=response.read(30_000_001)
        except urllib.error.HTTPError as exc:raise PriceError('jquants_http_'+str(exc.code)) from None
        except (urllib.error.URLError,TimeoutError,OSError):raise PriceError('jquants_network_unavailable') from None
        try:data=json.loads(body,parse_float=str,parse_int=str)
        except ValueError:raise PriceError('jquants_response_invalid') from None
        if not isinstance(data,dict) or not isinstance(data.get('data'),list):raise PriceError('jquants_response_invalid')
        return data['data'],data.get('pagination_key'),digest(body)

    def day(self,day):
        """All issues of one day, or nothing at all: a half-read day is not stored."""
        rows=[];hashes=[];token=None
        while True:
            page,token,sha=self.page(day,token);rows+=page;hashes.append(sha)
            if not token:break
            if len(hashes)>=20:raise PriceError('jquants_too_many_pages')
        if any(r.get('Date')!=day or not re.fullmatch(r'[0-9A-Z]{5}',str(r.get('Code'))) for r in rows) or len({r['Code'] for r in rows})!=len(rows):raise PriceError('jquants_response_invalid')
        return rows,digest(hashes)


def text(value):
    if value is None:return None
    plain=format(Decimal(value),'f');return plain.rstrip('0').rstrip('.') if '.' in plain else plain


class Prices:
    def __init__(self,root):
        self.root=private_path(root)/'prices';self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.db=sqlite3.connect(self.root/'prices.db');self.db.executescript(TABLES);(self.root/'prices.db').chmod(0o600)

    def close(self):self.db.close()

    def sessions(self):
        """Weekdays read so far -> number of rows; zero rows is a market holiday."""
        return dict(self.db.execute('SELECT day,rows FROM days'))

    def newest(self):
        return self.db.execute('SELECT max(day) FROM days WHERE rows>0').fetchone()[0]

    def wanted(self,today,lookback):
        """Newest first. An empty newest day may just be late, so it is asked again."""
        known=self.sessions();newest=self.newest() or '';edge=today-timedelta(days=DELAY);days=[]
        for i in range(lookback):
            day=edge-timedelta(days=i);key=day.isoformat()
            if day.weekday()<5 and (key not in known or (not known[key] and key>newest)):days.append(key)
        return days

    def fetch(self,client,today,limits):
        """Stops at the daily limit, counted in requests across restarts."""
        path=self.root/'usage.json';usage=json.loads(path.read_text()) if path.exists() else {};used=usage.get(today.isoformat(),0)
        started=time.monotonic();result=dict(days=0,rows=0,requests=0,stopped=None);refused=0
        for day in self.wanted(today,limits['lookback_days']):
            if used+client.requests>=limits['max_requests']:result['stopped']='daily_limit';break
            if time.monotonic()-started>limits['max_minutes']*60:result['stopped']='time_limit';break
            try:rows,sha=client.day(day)
            except PriceError as exc:
                # 400 on the newest day only means that the plan does not reach it yet.
                if str(exc)=='jquants_http_400' and not result['days'] and refused<3:refused+=1;continue
                result['stopped']=str(exc);break
            finally:write_private(path,{today.isoformat():used+client.requests})
            with self.db:
                self.db.execute('DELETE FROM closes WHERE day=?',(day,))
                self.db.executemany('INSERT INTO closes VALUES (?,?,?,?,?,?,?)',[(r['Code'],day,text(r.get('C')),text(r.get('Vo')),text(r.get('Va')),text(r.get('AdjFactor')) or '1',None if r.get('ExRT') is None else str(r['ExRT'])) for r in rows])
                self.db.execute('INSERT OR REPLACE INTO days VALUES (?,?,?,?)',(day,len(rows),sha,now()))
            result['days']+=1;result['rows']+=len(rows)
        result['requests']=client.requests;return result

    def last_close(self,code,newest):
        oldest=(date.fromisoformat(newest)-timedelta(days=MAX_STALE)).isoformat()
        return self.db.execute('SELECT day,close FROM closes WHERE code=? AND day<=? AND day>=? AND close IS NOT NULL ORDER BY day DESC LIMIT 1',(code,newest,oldest)).fetchone()

    def events(self,code,after,until):
        return self.db.execute("SELECT day,factor,event FROM closes WHERE code=? AND day>? AND day<=? AND (factor<>'1' OR event IS NOT NULL)",(code,after,until)).fetchall()


def source(root,today):
    """Name of the price source while it is really being read, otherwise None."""
    path=Path(root)/'prices/prices.db'
    if not path.exists():return None
    db=sqlite3.connect(f'file:{path}?mode=ro',uri=True)
    try:newest=db.execute('SELECT max(day) FROM days WHERE rows>0').fetchone()[0]
    except sqlite3.Error:return None
    finally:db.close()
    return SOURCE if newest and (today-date.fromisoformat(newest)).days<=DELAY+21 else None


def valuate(signal,close,price_date,events,complete):
    """PER and PBR from actual results, on the share basis of the price date."""
    result=dict(per=None,pbr=None,split_factor=None,held='')
    submitted=min(s['submitted_at'] for s in signal['sources'])[:10]
    if signal['known_at'][:10]>=price_date or submitted>=price_date:raise PriceError('screen_lookahead')
    if (date.fromisoformat(price_date)-date.fromisoformat(signal['period_end'])).days>MAX_REPORT_AGE:return dict(result,held='report_too_old')
    if not complete:return dict(result,held='price_history_incomplete')
    if any(event=='3' for _,_,event in events):return dict(result,held='rights_issue')
    # A split between year end and filing may or may not be in the reported figures.
    if any(day<=submitted for day,_,_ in events):return dict(result,held='split_near_report')
    factor=Decimal(1)
    for _,f,_ in events:factor*=Decimal(f)
    result['split_factor']=text(factor)
    for name,item in (('per','eps'),('pbr','bps')):
        number=signal['numbers'].get(item)
        if number and Decimal(number['v'])>0:result[name]=text(round(Decimal(close)/(Decimal(number['v'])*factor),4))
    result['held']=','.join(f'{item}_{"not_positive" if item in signal["numbers"] else "no_source"}' for name,item in (('per','eps'),('pbr','bps')) if result[name] is None)
    return result


def value_all(screen,prices,month):
    """One row per allowed company for the month, rebuilt until it is final."""
    from .screen import denied_keys,is_denied
    if screen.db.execute("SELECT 1 FROM screen_valuations WHERE month=? AND status='final'",(month,)).fetchone():return dict(month=month,status='final',rebuilt=False)
    newest=prices.newest()
    if not newest:return dict(month=month,status='no_price',rebuilt=False)
    known=prices.sessions();denied=denied_keys(screen.universe);rows=[]
    for code,company in screen.companies().items():
        if company['candidate_allowed']!='1' or is_denied(company,denied):continue
        row=dict(month=month,edinet_code=code,symbol=company['symbol'],price_date=newest,price_source=SOURCE,per=None,pbr=None,split_factor=None,report_known_at='',period_end='',basis='',held='')
        found=prices.last_close(company['symbol'].split('.')[0]+'0',newest)
        if not found:rows.append(dict(row,held='no_price'));continue
        price_date,close=found;row['price_date']=price_date;signal=screen.signal(code,price_date)
        if signal is None:rows.append(dict(row,held='no_report_before_price_date'));continue
        end=date.fromisoformat(signal['period_end']);span=(date.fromisoformat(price_date)-end).days
        complete=all(d.isoformat() in known for i in range(1,span+1) if (d:=end+timedelta(days=i)).weekday()<5)
        rows.append(row|dict(report_known_at=signal['known_at'],period_end=signal['period_end'],basis=signal['basis'])|valuate(signal,close,price_date,prices.events(company['symbol'].split('.')[0]+'0',signal['period_end'],price_date),complete))
    lists=screen.db.execute("SELECT 1 FROM screen_lists WHERE month=? AND status='final'",(month,)).fetchone()
    status='final' if lists and not any(r['held']=='price_history_incomplete' for r in rows) else 'partial'
    from .screen_schema import specification
    columns=specification()['screen_valuations']['columns'];at=now()
    with screen.db:
        screen.db.execute('DELETE FROM screen_valuations WHERE month=?',(month,))
        for r in rows:screen.db.execute(f"INSERT INTO screen_valuations VALUES ({','.join('?'*len(columns))})",[dict(r,status=status,computed_at=at)[c] for c in columns])
    held={}
    for r in rows:
        for reason in filter(None,r['held'].split(',')):held[reason]=held.get(reason,0)+1
    return dict(month=month,status=status,rebuilt=True,price_date=newest,companies=len(rows),per=sum(r['per'] is not None for r in rows),pbr=sum(r['pbr'] is not None for r in rows),held=held)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('action',choices=('run','fetch','value'),nargs='?',default='run')
    ap.add_argument('--root',default=str(Path.home()/'.jarvis_state/earnings_db'));ap.add_argument('--universe',required=True)
    ap.add_argument('--secrets-file',default=str(Path.home()/'git-repos/.env.jarvis_private'));ap.add_argument('--reports',default=str(Path.home()/'.jarvis_reports/earnings_db/screen'))
    args=ap.parse_args();root=Path(args.root).expanduser()
    from .screen import Screen,quiet,today
    from .screen_trial import step
    prices=Prices(root);summary=dict(at=now(),fetch=None,value=None,trial=None)
    try:
        with (prices.root/'prices.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:print('Prices already running');return 1
            while quiet():time.sleep(60)
            if args.action!='value':
                key=read_key(args.secrets_file)
                summary['fetch']=prices.fetch(Client(key),today(),LIMITS) if key else dict(stopped='jquants_key_unset')
            if args.action!='fetch':
                (root/'screen').mkdir(parents=True,exist_ok=True,mode=0o700)
                with (root/'screen/screen.lock').open('a') as busy:
                    # The 13:00 job owns the screen database while it runs.
                    try:fcntl.flock(busy,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:summary['value']=dict(status='screen_busy')
                    else:
                        screen=Screen(root,Universe.load(args.universe))
                        try:
                            summary['value']=value_all(screen,prices,today().isoformat()[:7]);summary['trial']=step(screen,prices,args.reports)
                            if not screen.exclusion_ok():raise EDINETError('screen_exclusion_leak')
                        finally:screen.close()
            summary.update(newest=prices.newest(),remaining=len(prices.wanted(today(),LIMITS['lookback_days'])))
            write_private(prices.root/'last-run.json',summary);print(json.dumps(summary,ensure_ascii=False));return 0
    except EDINETError as exc:
        write_private(prices.root/'last-error.json',dict(at=now(),error=str(exc)));print('Prices stopped: '+str(exc));return 1
    finally:prices.close()


if __name__=='__main__':raise SystemExit(main())
