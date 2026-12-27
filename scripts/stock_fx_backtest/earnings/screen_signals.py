"""What changed at a company, from one annual report and its corrections.

Return on equity is efficiency, not growth: it also rises when equity shrinks. It is
stored next to sales, margins, asset turnover and share count, with a note of which
side moved. Every number carries the time its report became public ("at"), and years
are only compared when the same element was used and the periods are a year apart.
"""
from datetime import date
from decimal import Decimal

from . import screen_metrics as sm

SIGNALS_VERSION='screen-signals-v1'
ZERO=Decimal(0)
# Items whose availability is counted for the whole market.
COUNTED=('sales','operating_income','gross_profit','cfi','cff','cash','debt','lease_debt','research','shares_issued')
NO_SOURCE='no_source'            # no standard element in the report (元なし)
NIL='nil'                        # the element is there, marked as having no value
CONFLICT='conflict'              # two different values, none chosen
NOT_COMPARABLE='not_comparable'  # fewer than the needed comparable years
UNDEFINED='undefined'            # denominator zero or negative


def a_year_apart(earlier,later):
    return 350<=(date.fromisoformat(later)-date.fromisoformat(earlier)).days<=380


class Reader:
    """Collects values and remembers when the reports behind them were published."""
    def __init__(self,rows):
        annual=[r for r in rows if r['period']=='annual'];filled,self.scope=sm.latest_scope(annual)
        self.group=[r for r in filled if r['scope']==self.scope];self.annual=annual
        self.last=self.group[-1] if self.group else None
        self.numbers={};self.missing={}

    def other_scope(self,item):
        """Dividends and share counts are reported by the filing company itself."""
        return next((r for r in self.annual if r['period_end']==self.last['period_end'] and item in r['values']),None)

    def run(self,item):
        """Latest consecutive years, oldest first, that use one definition."""
        years=[]
        for row in reversed(self.group):
            if item not in row['values']:break
            if years and (row['tags'].get(item)!=years[-1]['tags'].get(item) or not a_year_apart(row['period_end'],years[-1]['period_end'])):break
            years.append(row)
        return years[::-1]

    def shared_run(self,*items):
        """Years in which all the items form an unbroken run up to the latest one."""
        runs=[self.run(i) for i in items];n=min(map(len,runs));return runs[0][-n:] if n else []

    def put(self,name,value,used,note=None):
        """used: (row, item) pairs the number was calculated from."""
        # A value worked out from other items of a row is as new as that row's newest.
        at=''
        for r,i in used:
            known=r.get('known',{});at=max([at]+([known[i][0]] if i in known else [t for t,_ in known.values()]))
        self.numbers[name]=dict(v=sm.plain(round(value,6)),at=at)|(dict(note=note) if note else {})

    def lack(self,name,item=None,reason=None):
        if reason is None:
            reason=NOT_COMPARABLE if item in self.last['values'] else CONFLICT if item in self.last.get('conflicts',()) else NIL if item in self.last['nil'] else NO_SOURCE
        self.missing[name]=reason


def roe_of(row,previous):
    """Reported value unless it is a percentage typed into a ratio element."""
    equity=sm.owners_equity(row);before=sm.owners_equity(previous) if previous else None;v=row['values']
    average=(equity+before)/2 if equity is not None and before is not None else equity
    calculated=v['net_income']/average if 'net_income' in v and average and average>0 else None
    if 'roe' in v:return calculated if sm.misscaled(v['roe'],calculated) else v['roe']
    return None


def signals(rows,measured):
    """Numbers, reasons for the missing ones, and yes/no signs of improvement."""
    r=Reader(rows)
    if r.last is None:return None
    last=r.last;v=last['values'];improving={}
    # Plain amounts of the latest year.
    for item in ('sales','operating_income','gross_profit','net_income','cfo','cfi','cff','cash','debt','lease_debt','research','share_issue'):
        if item in v:r.put(item,v[item],[(last,item)])
        else:r.lack(item,item)
    for item in ('shares_issued','treasury_shares'):
        row=r.other_scope(item)
        if row:r.put(item,row['values'][item],[(row,item)])
        else:r.lack(item,item)

    # Sales growth: up to three years, so that one good year does not decide it.
    run=r.run('sales');n=min(3,len(run)-1);sales=[x['values']['sales'] for x in run]
    if n>=1 and sales[-1]>0 and sales[-1-n]>0:
        r.put('sales_growth',(sales[-1]/sales[-1-n])**(Decimal(1)/n)-1,[(run[-1],'sales'),(run[-1-n],'sales')],f'{n}y')
    else:r.lack('sales_growth','sales',UNDEFINED if n>=1 else None)
    improving['sales']=sales[-1]>sales[-2] if n>=1 else None

    # Margins and turnover: change on the year before.
    def ratio(name,top,bottom,sign):
        years=r.shared_run(top,bottom);pairs=[x['values'] for x in years[-2:]]
        if not years or pairs[-1][bottom]<=0:
            r.lack(name,next((i for i in (top,bottom) if i not in v),top),UNDEFINED if years else None);r.missing[name+'_change']=r.missing[name];improving[sign]=None;return
        used=[(x,i) for x in years[-2:] for i in (top,bottom)];now_=pairs[-1][top]/pairs[-1][bottom];r.put(name,now_,used[-2:])
        if len(pairs)==2 and pairs[0][bottom]>0:
            change=now_-pairs[0][top]/pairs[0][bottom];r.put(name+'_change',change,used);improving[sign]=change>0
        else:r.missing[name+'_change']=NOT_COMPARABLE;improving[sign]=None
    ratio('gross_margin','gross_profit','sales','gross_margin')
    ratio('operating_margin','operating_income','sales','operating_margin')
    ratio('asset_turnover','sales','assets','asset_turnover')
    ratio('research_to_sales','research','sales','_');improving.pop('_')

    # A smaller loss and a better cash flow count as signs even below zero.
    for item,sign in (('net_income','net_income'),('cfo','cfo')):
        years=r.run(item);improving[sign]=years[-1]['values'][item]>years[-2]['values'][item] if len(years)>1 else None

    # Return on equity, shown with what moved it. Never evidence of growth alone.
    years=r.run('roe');values=[roe_of(x,r.group[r.group.index(x)-1] if r.group.index(x) else None) for x in years]
    while None in values:values=values[values.index(None)+1:]
    years=years[len(years)-len(values):]
    if 'roe' in measured['values']:r.put('roe',measured['values']['roe'],[(last,'roe' if 'roe' in v else 'net_income')])
    else:r.lack('roe','roe')
    if len(values)>=3:
        mean=sum(values)/len(values);used=[(x,'roe') for x in years]
        r.put('roe_level',mean,used,f'{len(values)}y');r.put('roe_spread',(sum((x-mean)**2 for x in values)/len(values)).sqrt(),used,f'{len(values)}y')
    else:r.missing['roe_level']=r.missing['roe_spread']=NOT_COMPARABLE if values else r.missing.get('roe',NO_SOURCE)
    equity=[(x,sm.owners_equity(x)) for x in r.group[-2:]]
    if len(values)>=2:
        income=[x['values'].get('net_income') for x in years[-2:]];moved='unknown'
        if len(equity)==2 and None not in income and None not in (equity[0][1],equity[1][1]):
            moved=('profit_up' if income[1]>income[0] else 'profit_not_up')+('_equity_down' if equity[1][1]<equity[0][1] else '')
        r.put('roe_change',values[-1]-values[-2],[(x,'roe') for x in years[-2:]],moved)
    else:r.missing['roe_change']=NOT_COMPARABLE

    # Shares outstanding implied by equity / BPS. Reports restate the prior year's BPS
    # for a split, so a split does not look like an issue; issued shares would.
    pairs=[(x,e,x['values'].get('bps')) for x,e in equity]
    if len(pairs)==2 and a_year_apart(pairs[0][0]['period_end'],pairs[1][0]['period_end']) and all(e and b and e>0 and b>0 for _,e,b in pairs) and pairs[0][0]['tags'].get('bps')==pairs[1][0]['tags'].get('bps'):
        r.put('share_growth',(pairs[1][1]/pairs[1][2])/(pairs[0][1]/pairs[0][2])-1,[(x,'bps') for x,_,_ in pairs])
    else:r.missing['share_growth']=NOT_COMPARABLE

    # Months of cash at the operating outflow alone: investment, repayments,
    # restricted cash and seasonality are not in it.
    if 'cfo' in v and v['cfo']<0 and 'cash' in v:r.put('runway_months',12*v['cash']/-v['cfo'],[(last,'cash'),(last,'cfo')])
    elif 'cfo' in v and v['cfo']>=0:r.missing['runway_months']='cfo_not_negative'
    else:r.lack('runway_months','cash' if 'cfo' in v else 'cfo')

    # Dividend: years in a row, and the share of profit paid out.
    for item in ('cfo_streak','dividend_streak','equity_ratio','eps','bps'):
        if item in measured['values']:
            source={'cfo_streak':'cfo','dividend_streak':'dps'}.get(item,item);row=last if source in v else r.other_scope(source) or last
            r.put(item,measured['values'][item],[(row,source)])
        else:r.missing[item]=NO_SOURCE
    paid=r.other_scope('dps');own=r.other_scope('payout_ratio')
    calculated=paid['values']['dps']/v['eps'] if paid and v.get('eps',ZERO)>0 else None
    if own and v.get('eps',ZERO)>0 and not sm.misscaled(own['values']['payout_ratio'],calculated):r.put('payout',own['values']['payout_ratio'],[(own,'payout_ratio')],'reported')
    elif calculated is not None:r.put('payout',calculated,[(paid,'dps'),(last,'eps')],'calculated')
    else:r.missing['payout']=UNDEFINED if v.get('eps',ZERO)<=0 and 'eps' in v else NO_SOURCE

    known=[at for row in rows for at,_ in row.get('known',{}).values()]
    return dict(period_end=last['period_end'],scope=r.scope,standard=last.get('standard',''),years=len(r.run('sales')) or len(r.group),
                known_at=max(known,default=''),numbers=r.numbers,missing=r.missing,improving=improving)
