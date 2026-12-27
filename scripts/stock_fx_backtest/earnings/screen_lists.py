"""Four separate lists. They are never merged into one overall order.

growth    main list: is the business improving? Loss-making and very short records
          are not scored here, they are described in "watch".
dividend  side list: dividend payers with steady cash.
financial banks, insurers, brokers and other finance, in a small list of their own.
watch     loss-making, short record, new listing code or more shares. Not ranked:
          signs of improvement and months of cash are kept instead. A profitable
          company that issued shares stays in "growth" as well, without a deduction.

Nothing here says a company is cheap: that needs a share price of a stated date.
"""
import json
import re
from bisect import bisect_left,bisect_right
from decimal import Decimal
from pathlib import Path

from .model import digest

LISTS=('growth','dividend','financial','watch')
FINANCIAL=('銀行業','保険業','証券、商品先物取引業','その他金融業')
# The exchange's own ten larger groups, used when an industry has too few companies.
SECTORS={'製造業':('食料品','繊維製品','パルプ・紙','化学','医薬品','石油・石炭製品','ゴム製品','ガラス・土石製品','鉄鋼','非鉄金属','金属製品','機械','電気機器','輸送用機器','精密機器','その他製品'),
         '運輸・情報通信業':('陸運業','海運業','空運業','倉庫・運輸関連','情報・通信業'),'商業':('卸売業','小売業')}
SECTOR={industry:sector for sector,members in SECTORS.items() for industry in members}
# Codes with a letter have been assigned to new listings since 2024.
NEW_CODE=re.compile(r'^\d[0-9A-Z]*[A-Z][0-9A-Z]*(?:\.T)?$')
PENDING_PRICE='pending_price_source'


def load_weights(override=None):
    config=override or json.loads((Path(__file__).parent/'screen_weights.json').read_text())
    if set(config['lists'])!=set(LISTS)-{'watch'}:raise ValueError('Screen weights: unknown list')
    for items in config['lists'].values():
        for item in items.values():
            if item['better'] not in ('high','low') or not item['weight']>0 or not item['reason'].strip():raise ValueError('Screen weights: weight, direction and reason are required')
    if any(not line['reason'].strip() for line in config['lines'].values()):raise ValueError('Screen weights: reason is required')
    return config


def percentile(values):
    """Share of the other companies at or below this value; ties share a rank."""
    ordered=sorted(values);n=len(ordered)
    return {v:Decimal(bisect_left(ordered,v)+bisect_right(ordered,v))/(2*n) for v in set(ordered)}


def value(row,name,lines):
    number=lambda k:Decimal(row['numbers'][k]['v']) if k in row['numbers'] else None
    if name!='payout_room':return number(name)
    payout=number('payout')
    if payout is None or payout<0:return None
    full=Decimal(str(lines['payout_full']['value']));return max(Decimal(0),min(Decimal(1),(1-payout)/(1-full)))


def watch_reasons(row,lines):
    number=lambda k:Decimal(row['numbers'][k]['v']) if k in row['numbers'] else None
    reasons=[];income=number('net_income');operating=number('operating_income')
    if income is None:income=number('eps')
    if (income is not None and income<0) or (operating is not None and operating<0):reasons.append('loss')
    if row['years']<lines['min_years']['value']:reasons.append('short_history')
    if NEW_CODE.match(row['symbol']):reasons.append('new_code')
    grown=number('share_growth')
    # A merger paid in shares raises the count too, so the cause is not claimed.
    if grown is not None and grown>Decimal(str(lines['share_growth']['value'])):reasons.append('shares_up')
    return reasons


def check_flags(row,line):
    """Marks that ask a person to look. They never remove or lower a company."""
    ratio=row['numbers'].get('equity_ratio');flags=[]
    if ratio is None:flags.append('check_equity_ratio_missing')
    elif Decimal(ratio['v'])<=0:flags.append('check_negative_equity')
    elif Decimal(ratio['v'])<Decimal(str(line)):flags.append('check_low_equity_ratio')
    return flags


def score(rows,items,lines,grouped):
    """Rank rows that have every item; the others keep the reason for the hold."""
    ready=[]
    for row in rows:
        row['held']=['missing:'+i for i in items if value(row,i,lines) is None]
        if not row['held']:ready.append(row)
    minimum=lines['min_peers']['value']
    def size(key):
        counts={}
        for r in ready:counts[key(r)]=counts.get(key(r),0)+1
        return counts
    industry=lambda r:r['industry'];sector=lambda r:SECTOR.get(r['industry'],r['industry']);small,large=size(industry),size(sector)
    groups={}
    for row in ready:
        if not grouped:peers='all';count=len(ready)
        elif row['industry'] and small[industry(row)]>=minimum:peers=industry(row);count=small[peers]
        else:peers=sector(row);count=large[peers] if peers else 0
        row['peers']=peers
        if count<minimum:row['held']=['too_few_peers']
        else:groups.setdefault(peers,[])
    # A small industry is compared with its whole sector, not only with leftovers.
    total=sum(Decimal(str(i['weight'])) for i in items.values());ranked=[]
    for peers in groups:
        members=[r for r in ready if peers=='all' or peers in (industry(r),sector(r))]
        tables={i:percentile([value(r,i,lines) for r in members]) for i in items}
        for row in ready:
            if row['peers']!=peers or row['held']:continue
            row['score']=sum((tables[i][value(row,i,lines)] if spec['better']=='high' else 1-tables[i][value(row,i,lines)])*Decimal(str(spec['weight'])) for i,spec in items.items())/total
            ranked.append(row)
    ranked.sort(key=lambda r:(-r['score'],r['symbol']))
    for n,row in enumerate(ranked,1):row['rank']=n


def build(rows,config):
    """rows: allowed companies with their signals. Returns one entry per list."""
    lines=config['lines'];lists={name:[] for name in LISTS}
    for source in sorted(rows,key=lambda r:r['symbol']):
        entry=lambda **given:dict(source,rank=None,score=None,held=[],peers='',**given)
        if source['industry'] in FINANCIAL:lists['financial'].append(entry(flags=[]));continue
        reasons=watch_reasons(source,lines);growth=check_flags(source,lines['equity_ratio_growth']['value'])
        if reasons:lists['watch'].append(entry(flags=reasons+growth))
        if 'loss' in reasons or 'short_history' in reasons:continue
        lists['growth'].append(entry(flags=[x for x in reasons]+growth))
        streak=source['numbers'].get('dividend_streak')
        if streak and Decimal(streak['v'])>0:lists['dividend'].append(entry(flags=[x for x in reasons]+check_flags(source,lines['equity_ratio_dividend']['value'])))
    for name in ('growth','dividend','financial'):score(lists[name],config['lists'][name],lines,grouped=name!='financial')
    return lists


def weights_id(config):return config['version']+'/'+digest(config)[:12]
