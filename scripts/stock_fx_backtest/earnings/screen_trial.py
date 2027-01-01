"""Two frozen orders per month, without and with PER/PBR, and a paper trial of both.

Nothing here places an order. Both orders rank the same companies: those with a rank
in the list and with both ratios. The others are followed apart. The orders are saved
once, when the month's lists and ratios are final, and the paper purchase is the close
of the first session AFTER the day they were saved. The twelve-week-old price behind
PER/PBR is never a purchase price, so a report published after it cannot leak in.
Results are written once, when every price up to the exit has arrived.
"""
import json
from datetime import date,datetime,timedelta
from decimal import Decimal
from pathlib import Path

from ..costs import eshiten_kobetsu
from .model import digest,now,write_private
from .screen_credit import store as store_credit
from .screen_lists import SECTOR,load_weights,percentile
from .screen_metrics import plain
from .screen_schema import specification

LISTS=('growth','dividend')
VARIANTS=('without','with')
ONE=Decimal(1)


def load_trial():
    config=json.loads((Path(__file__).parent/'screen_trial.json').read_text())
    if set(config['mix'])!=set(LISTS) or any(not m['points']>0 or not m['cheap']>0 for m in config['mix'].values()):raise ValueError('Screen trial: mix')
    if not all(block['reason'].strip() for block in (*config['mix'].values(),config['cheap'],config['pbr_mark'],*config['trade'].values(),config['benchmarks'])):raise ValueError('Screen trial: reason is required')
    return config


def trial_id(config):return config['version']+'/'+digest(config)[:12]


def marked(rows,share):
    """Companies in the highest share of PBR; a tie at the line is marked as well."""
    values=sorted((Decimal(r['pbr']) for r in rows if r['pbr']),reverse=True);n=int(len(values)*Decimal(str(share)))
    return {r['edinet_code'] for r in rows if r['pbr'] and Decimal(r['pbr'])>=values[n-1]} if n else set()


def order(rows,mix,cheap,minimum):
    """Adds pool, cheapness and both ranks to the rows of one list.

    Cheapness is the position among the same peers as the frozen score, so that an
    industry with low PBR throughout does not fill the top.
    """
    for r in rows:
        r.update(cheap_per=None,cheap_pbr=None,cheap=None,mixed=None,rank_without=None,rank_with=None)
        reason='' if r['rank'] else 'not_ranked'
        if not reason and not (r['per'] and r['pbr']):reason='no_ratio:'+(r['held_ratio'] or 'not_valued')
        r.update(pool='apart' if reason.startswith('no_ratio') else 'held' if reason else 'common',pool_reason=reason)
    inside=lambda r,peers:peers=='all' or peers in (r['industry'],SECTOR.get(r['industry'],r['industry']))
    common=[r for r in rows if r['pool']=='common'];sizes={p:[r for r in common if inside(r,p)] for p in {r['peers'] for r in common}}
    for peers,members in sizes.items():
        tables={k:percentile([Decimal(r[k]) for r in members]) for k in ('per','pbr')}
        for r in common:
            if r['peers']!=peers:continue
            if len(members)<minimum:r.update(pool='apart',pool_reason='too_few_peers');continue
            low={k:ONE-tables[k][Decimal(r[k])] for k in tables};weights={k:Decimal(str(cheap[k])) for k in tables}
            r['cheap_per'],r['cheap_pbr']=low['per'],low['pbr'];r['cheap']=sum(low[k]*weights[k] for k in low)/sum(weights.values())
            points,part=Decimal(str(mix['points'])),Decimal(str(mix['cheap']));r['mixed']=(Decimal(r['score'])*points+r['cheap']*part)/(points+part)
    common=[r for r in rows if r['pool']=='common']
    for name,key in (('rank_without',lambda r:int(r['rank'])),('rank_with',lambda r:(-r['mixed'],r['symbol']))):
        for n,r in enumerate(sorted(common,key=key),1):r[name]=n
    return rows


def insert(db,table,records):
    columns=specification()[table]['columns']
    db.executemany(f"INSERT INTO {table} VALUES ({','.join('?'*len(columns))})",[[r[c] for c in columns] for r in records])


def save_orders(screen,config,clock=None):
    """Write every month whose lists and ratios are final and that has no orders yet."""
    from .screen import denied_keys,is_denied,today
    db=screen.db;saved=[];day=today(clock).isoformat();denied=denied_keys(screen.universe);minimum=load_weights()['lines']['min_peers']['value']
    months=[r[0] for r in db.execute("""SELECT DISTINCT month FROM screen_lists l WHERE status='final' AND EXISTS (SELECT 1 FROM screen_valuations v WHERE v.month=l.month AND v.status='final')
      AND NOT EXISTS (SELECT 1 FROM screen_ranks r WHERE r.month=l.month) ORDER BY month""")]
    for month in months:
        created=now();records=[];flagged={}
        for name in LISTS:
            rows=[dict(r) for r in db.execute("""SELECT l.*,c.name,c.industry,c.candidate_allowed,v.per,v.pbr,v.price_date,v.held held_ratio FROM screen_lists l JOIN screen_companies c USING(edinet_code)
              LEFT JOIN screen_valuations v ON v.month=l.month AND v.edinet_code=l.edinet_code WHERE l.month=? AND l.list=? ORDER BY l.symbol""",(month,name))]
            rows=[r for r in rows if r['candidate_allowed']=='1' and not is_denied(r,denied)];order(rows,config['mix'][name],config['cheap'],minimum)
            high=marked(rows,config['pbr_mark']['share']) if name=='growth' else set();share=plain(Decimal(str(config['pbr_mark']['share']))*100)
            for r in rows:
                if 'check_' in r['flags']:flagged[r['edinet_code']]=r
                # Traded from the month it was saved in; a month saved late is a record only.
                records.append(dict(r,list_rank=r['rank'],mark=f"PBR上位{share}%（株価 {r['price_date']}）" if r['edinet_code'] in high else '',price_date=r['price_date'] or '',
                    late_report='1' if r['price_date'] and r['known_at'][:10]>=r['price_date'] else '0',traded='1' if day[:7]==month else '0',trial=trial_id(config),saved_day=day,created_at=created,
                    **{k:None if r[k] is None else plain(round(r[k],6)) for k in ('cheap_per','cheap_pbr','cheap','mixed')},**{k:None if r[k] is None else str(r[k]) for k in ('rank_without','rank_with')}))
        with db:insert(db,'screen_ranks',records);store_credit(screen,month,list(flagged.values()),created)
        saved.append(month)
    return saved


class Paths:
    """Closes on one share basis. Returns only; a close is never written anywhere."""
    def __init__(self,prices):
        self.db=prices.db;known=prices.sessions();self.days=sorted(d for d,n in known.items() if n>0);self.known=known

    def complete(self,start,end):
        """No weekday between the two days is still unread."""
        first,last=date.fromisoformat(start),date.fromisoformat(end)
        return all(d.isoformat() in self.known for i in range((last-first).days+1) if (d:=first+timedelta(days=i)).weekday()<5)

    def after(self,day):return next((d for d in self.days if d>day),None)
    def at_or_after(self,day):return next((d for d in self.days if d>=day),None)
    def between(self,start,end):return [d for d in self.days if start<=d<=end]

    def closes(self,code,start,end):
        """Session -> close on the share basis of the start day."""
        rows=self.db.execute('SELECT day,close,factor FROM closes WHERE code=? AND day>=? AND day<=? ORDER BY day',(code,start,end)).fetchall();result={};factor=ONE
        for day,close,change in rows:
            if day>start:factor*=Decimal(change)
            if close is not None:result[day]=Decimal(close)/factor
        return result


def run_group(paths,codes,entry,exit_day,trade):
    """Equal amounts, bought at the entry close, sold at the exit close, after costs."""
    days=paths.between(entry,exit_day);waits=days[:int(trade['fill_sessions']['value'])];unit=Decimal(trade['unit_yen']['value']);slip=Decimal(str(trade['slippage_bps']['value']))/10000
    fee=lambda amount:Decimal(str(eshiten_kobetsu(float(amount))));total=[unit*len(codes)]+[Decimal(0)]*len(days);filled=stopped=large=0;gross=Decimal(0)
    for code in codes:
        closes=paths.closes(code,entry,exit_day);bought=next((d for d in waits if d in closes),None)
        if bought is None:
            for i in range(1,len(total)):total[i]+=unit
            continue
        filled+=1;price=closes[bought];large+=price*100>unit;shares=unit/(price*(1+slip));cash=-fee(unit);last=price
        for i,day in enumerate(days,1):
            if day<bought:total[i]+=unit;continue
            last=closes.get(day,last);total[i]+=shares*last+cash
        # A share that stopped trading is valued at its last close, and counted.
        stopped+=exit_day not in closes;sold=shares*last*(1-slip);total[-1]+=sold-fee(sold)-shares*last;gross+=last/price-1
    if not codes:return dict(companies=0,filled=0,stopped=0,over_unit=0,gross=None,net=None,cost=None,max_drop=None)
    peak=total[0];drop=Decimal(0)
    for value in total:peak=max(peak,value);drop=max(drop,1-value/peak)
    gross/=len(codes);net=total[-1]/total[0]-1
    return dict(companies=len(codes),filled=filled,stopped=stopped,over_unit=large,gross=gross,net=net,cost=gross-net,max_drop=drop)


def groups(db,month,name,trade):
    """Same number of companies from the same pool for both versions."""
    rows=[dict(r) for r in db.execute('SELECT * FROM screen_ranks WHERE month=? AND list=?',(month,name))];n=trade['companies']['value']
    code=lambda r:r['symbol'].split('.')[0]+'0';pick=lambda key:[code(r) for r in sorted((r for r in rows if r[key]),key=lambda r:int(r[key])) if int(r[key])<=n]
    return dict(without=pick('rank_without'),**{'with':pick('rank_with')},apart=[code(r) for r in rows if r['pool']=='apart' and int(r['list_rank'])<=trade['apart_top']['value']])


def settle(screen,prices,config):
    """Finished months become one row per version; the rest only get a state."""
    db=screen.db;paths=Paths(prices);trade=config['trade'];states={}
    percent=lambda x:None if x is None else plain(round(x*100,3))
    for month,saved_day,traded,used in db.execute('SELECT DISTINCT month,saved_day,traded,trial FROM screen_ranks ORDER BY month').fetchall():
        if traded!='1':states[month]=dict(state='record_only');continue
        if db.execute('SELECT 1 FROM screen_trials WHERE month=?',(month,)).fetchone():states[month]=dict(state='done');continue
        if used!=trial_id(config):states[month]=dict(state='conditions_changed');continue
        entry=paths.after(saved_day)
        if entry is None or not paths.complete(saved_day,entry):states[month]=dict(state='waiting_entry_price');continue
        target=(date.fromisoformat(entry)+timedelta(days=trade['hold_days']['value'])).isoformat();exit_day=paths.at_or_after(target)
        if exit_day is None or not paths.complete(entry,exit_day):states[month]=dict(state='waiting_exit_price',entry_day=entry,exit_from=target);continue
        records=[];computed=now()
        bench=[]
        for code in config['benchmarks']['codes']:
            closes=paths.closes(code,entry,exit_day);bench.append(closes[exit_day]/closes[entry]-1 if entry in closes and exit_day in closes else None)
        for name in LISTS:
            chosen=groups(db,month,name,trade);shared=len(set(chosen['without'])&set(chosen['with']))
            for variant,codes in chosen.items():
                r=run_group(paths,codes,entry,exit_day,trade)
                records.append(dict(month=month,list=name,variant=variant,trial=used,saved_day=saved_day,entry_day=entry,exit_day=exit_day,shared=None if variant=='apart' else str(shared),
                    **{k:str(r[k]) for k in ('companies','filled','stopped','over_unit')},**{k+'_pct':percent(r[k]) for k in ('gross','cost','net','max_drop')},
                    topix_etf_pct=percent(bench[0]),nikkei_etf_pct=percent(bench[1]),computed_at=computed))
        with db:insert(db,'screen_trials',records)
        states[month]=dict(state='done')
    return states


STATE=dict(record_only='記録だけ（保存が翌月以降になったので、仮の売買には乗せない）',done='採点ずみ',conditions_changed='保存した時と条件の版が違うので採点しない',waiting_entry_price='始まりの日の株価待ち',waiting_exit_price='終わりの日の株価待ち')
CREDIT=dict(due_1y='1年以内の返済',long_term_until='長期借入金の期限',bonds_until='社債の償還期限',cash='手元の資金')


def report(screen,config,month,states):
    """Private page for one month: both orders, the marks and the reference columns."""
    db=screen.db;rows=[dict(r) for r in db.execute('SELECT r.*,c.name FROM screen_ranks r JOIN screen_companies c USING(edinet_code) WHERE month=?',(month,))];n=config['trade']['companies']['value'];show=lambda v:'—' if v in (None,'') else v
    lines=[f'# 2つの版の順位と印 {month}','',f"条件 {rows[0]['trial'] if rows else trial_id(config)}、保存した日 {rows[0]['saved_day'] if rows else '—'}、仮の売買 {STATE[states[month]['state']]}",'どれも発注ではない。PER・PBRは株価の日付の時点で、今の割安ではない。']
    for name,label in (('growth','伸びの芽'),('dividend','底堅い配当株')):
        part=[r for r in rows if r['list']==name];common=[r for r in part if r['pool']=='common'];mix=config['mix'][name]
        lines+=['',f'## {label}',f"共通の比較 {len(common)}社、別に追う {sum(r['pool']=='apart' for r in part)}社、順位保留 {sum(r['pool']=='held' for r in part)}社、株価の日より後の決算で順位を付けた会社 {sum(r['late_report']=='1' for r in common)}社（共通の比較のうち）、印 {sum(bool(r['mark']) for r in part)}社",'',
          f"入れた版は 点数{mix['points']}：割安{mix['cheap']}。割安はPERとPBRを{config['cheap']['per']}：{config['cheap']['pbr']}",'','| 入れない版 | 入れた版 | 会社 | PER | PBR | 印 | 要確認 |','|---|---|---|---|---|---|---|']
        for r in sorted((r for r in common if int(r['rank_without'])<=n or int(r['rank_with'])<=n),key=lambda r:int(r['rank_without'])):
            lines.append(f"| {r['rank_without']} | {r['rank_with']} | {r['symbol']} {r['name']} | {r['per']} | {r['pbr']} | {show(r['mark'])} | {'自己資本比率' if 'check_' in r['flags'] else '—'} |")
    credit=[dict(r) for r in db.execute('SELECT k.*,c.name FROM screen_credit k JOIN screen_companies c USING(edinet_code) WHERE month=? ORDER BY symbol',(month,))];million=lambda v:'未確認' if v is None else f'{int(Decimal(v))//1000000:,}'
    lines+=['','## 自己資本比率の要確認の会社（参考。順位には使わない）','有報の期末の数字。金額は百万円。期限は有報の書き方のまま','','| 会社 | 手元の資金 | 1年以内の返済 | 長期借入金の期限 | 社債の償還期限 | 未確認 |','|---|---|---|---|---|---|']
    lines+=[f"| {r['symbol']} {r['name']} | {million(r['cash'])} | {million(r['due_1y'])} | {show(r['long_term_until'])} | {show(r['bonds_until'])} | {'、'.join(CREDIT[x] for x in r['unconfirmed'].split(',') if x) or '—'} |" for r in credit]
    results=db.execute('SELECT * FROM screen_trials ORDER BY month,list,variant').fetchall()
    lines+=['','## 仮の売買の結果','費用は立花証券e支店の個別コースの手数料と片道の滑り。配当と税は入っていない。','','| 月 | 表 | 版 | 社数 | 費用後 | 費用 | 最大の下げ | TOPIXのETF |','|---|---|---|---|---|---|---|---|']
    lines+=[f"| {r['month']} | {r['list']} | {dict(without='入れない版',apart='別に追う').get(r['variant'],'入れた版')} | {r['companies']} | {show(r['net_pct'])}% | {show(r['cost_pct'])}% | {show(r['max_drop_pct'])}% | {show(r['topix_etf_pct'])}% |" for r in results] or ['まだ無い']
    return '\n'.join(lines)+'\n'


def step(screen,prices,reports,clock=None):
    """After the ratios: save new orders, score what is due, refresh the private pages."""
    config=load_trial();saved=save_orders(screen,config,clock);states=settle(screen,prices,config)
    if not screen.exclusion_ok():return dict(saved=saved,states=states)
    for month in states:write_private(Path(reports)/f"two_versions_{month.replace('-','')}.md",report(screen,config,month,states))
    return dict(saved=saved,states=states)
