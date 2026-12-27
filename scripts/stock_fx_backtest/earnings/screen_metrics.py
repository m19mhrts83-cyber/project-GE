"""Price-free screening measures from one EDINET annual/semiannual XBRL archive.

Only the standard EDINET/IFRS taxonomies are read. A missing number stays missing,
a nil is never turned into zero, and PER/PBR are not calculated here: they need a
share price whose licence and connection have not been decided.
"""
import re
import xml.etree.ElementTree as ET
from decimal import Decimal,InvalidOperation

from .edinet import EDINETError,XBRLI,documents_from_zip

PARSER='screen-xbrl-v3'
METRICS_VERSION='screen-metrics-v2'
YEARS=5  # the annual report's own five-year summary is the longest streak visible
TRUSTED=('http://disclosure.edinet-fsa.go.jp/taxonomy/','https://disclosure.edinet-fsa.go.jp/taxonomy/',
         'http://xbrl.ifrs.org/taxonomy/','https://xbrl.ifrs.org/taxonomy/')
XSI_NIL='{http://www.w3.org/2001/XMLSchema-instance}nil'
CONTEXT=re.compile(r'^(?:CurrentYear|Prior[1-9]Year|Interim)(?:Duration|Instant)(?:_NonConsolidatedMember|_ConsolidatedMember)?$')
CONTRACT_PROFIT='GrossProfitOnCompletedConstructionContractsCNS'
SUMMARY=re.compile(r'(?:SummaryOfBusinessResults|KeyFinancialData)$')
STANDARD=re.compile(r'(IFRS|USGAAP|JMIS)$')

# item -> (unit, five-year-summary names, statement names used only as a fallback).
# Names are written without the SummaryOfBusinessResults and IFRS/USGAAP suffixes.
# The taxonomy's EquityToAssetRatioIFRS element is, despite its name, equity PER
# SHARE; the unit check below is what separates it from the ratio.
ITEMS={
 'roe':('pure',('RateOfReturnOnEquity',),()),
 'equity_ratio':('pure',('RatioOfOwnersEquityToGrossAssets','EquityToAssetRatio'),()),
 'bps':('JPY/shares',('NetAssetsPerShare','EquityToAssetRatio','EquityAttributableToOwnersOfParentPerShare'),()),
 'eps':('JPY/shares',('BasicEarningsLossPerShare',),('BasicEarningsLossPerShare',)),
 'dps':('JPY/shares',('DividendPaidPerShare',),()),
 # Evidence of payment only: filers leave the annual total nil in a split year.
 'interim_dps':('JPY/shares',('InterimDividendPaidPerShare',),()),
 'payout_ratio':('pure',('PayoutRatio',),()),
 'cfo':('JPY',('NetCashProvidedByUsedInOperatingActivities','CashFlowsFromUsedInOperatingActivities'),
        ('NetCashProvidedByUsedInOperatingActivities',)),
 'net_income':('JPY',('ProfitLossAttributableToOwnersOfParent','NetIncomeLossAttributableToOwnersOfParent','NetIncomeLoss'),
               ('ProfitLossAttributableToOwnersOfParent',)),
 'net_assets':('JPY',('NetAssets',),('NetAssets',)),
 'equity':('JPY',('EquityAttributableToOwnersOfParent',),('EquityAttributableToOwnersOfParent',)),
 'assets':('JPY',('TotalAssets',),('Assets',)),
 'shareholders_equity':('JPY',(),('ShareholdersEquity',)),
 'valuation_adjustments':('JPY',(),('ValuationAndTranslationAdjustments',)),
 # Added for the growth/dividend/financial lists; see ADDED for the column order.
 'sales':('JPY',('NetSales','Revenue','OperatingRevenue1','OperatingRevenue2','GrossOperatingRevenue'),('NetSales','Revenue','OperatingRevenue1','OperatingRevenue2')),
 # A builder's completed-contract profit is its whole gross profit only when no
 # other line of business is reported next to it; parse() checks that.
 'gross_profit':('JPY',(),('GrossProfit','OperatingGrossProfit',CONTRACT_PROFIT)),
 'operating_income':('JPY',(),('OperatingIncome','OperatingProfitLoss')),
 'cfi':('JPY',('NetCashProvidedByUsedInInvestingActivities','CashFlowsFromUsedInInvestingActivities'),
        ('NetCashProvidedByUsedInInvestmentActivities','NetCashProvidedByUsedInInvestingActivities')),
 'cff':('JPY',('NetCashProvidedByUsedInFinancingActivities','CashFlowsFromUsedInFinancingActivities'),
        ('NetCashProvidedByUsedInFinancingActivities',)),
 'cash':('JPY',('CashAndCashEquivalents',),('CashAndCashEquivalents',)),
 # Totals only. The part inside selling expenses alone is a different number.
 'research':('JPY',(),('ResearchAndDevelopmentExpensesResearchAndDevelopmentActivities',
        'ResearchAndDevelopmentExpensesIncludedInGeneralAndAdministrativeExpensesAndManufacturingCostForCurrentPeriod',
        'ResearchAndDevelopmentExpenditureRecognizedAsExpenseDuringPeriod')),
 'shares_issued':('shares',('TotalNumberOfIssuedShares',),()),
 'treasury_shares':('shares',(),('TotalNumberOfSharesHeldTreasurySharesEtc',)),
}
# item -> alternatives, best first; each alternative is the set of elements to add
# up. A filer without any of these elements is "no source", never zero debt.
def _sides(*names):return {n+s for n in names for s in ('CL','NCL')}
SUMS={
 'debt':(_sides('InterestBearingLiabilities'),_sides('BondsAndBorrowings'),
   _sides('Borrowings','BondsPayable')|{'CurrentPortionOfLongTermBorrowingsCL','ShortTermLoansPayable','CurrentPortionOfLongTermLoansPayable','LongTermLoansPayable',
   'BondsPayable','CurrentPortionOfBonds','ShortTermBondsPayable','CommercialPapersLiabilities','ConvertibleBondTypeBondsWithSubscriptionRightsToShares',
   'BondsWithSubscriptionRightsToSharesNCL','ShortTermLoansPayableToSubsidiariesAndAffiliates','LongTermLoansPayableToSubsidiariesAndAffiliates',
   'CurrentPortionOfLongTermLoansPayableToSubsidiariesAndAffiliates'}),
 'lease_debt':(_sides('LeaseObligations','LeaseLiabilities'),),
 'share_issue':({'ProceedsFromIssuanceOfCommonStockFinCF','ProceedsFromIssuanceOfSharesFinCF',
   'ProceedsFromIssuanceOfStockResultingFromExerciseOfSubscriptionRightsToSharesFinCF'},),
}
PART_OF={name:item for item,groups in SUMS.items() for group in groups for name in group}
# Columns already in production first; the rest is appended in this order.
ADDED=('sales','gross_profit','operating_income','cfi','cff','cash','debt','lease_debt','research','shares_issued','treasury_shares','share_issue')
FIELDS=tuple(i for i in ITEMS if i not in ADDED)+ADDED


def number(text):
    try:value=Decimal((text or '').strip())
    except InvalidOperation:return None
    return value if value.is_finite() else None


def plain(value):
    text=None if value is None else format(value,'f')
    return text.rstrip('0').rstrip('.') if text and '.' in text else text


def match(local,unit,standard):
    """All (item, preference) pairs for an element; lower preference wins."""
    summary=bool(SUMMARY.search(local));base=SUMMARY.sub('',local)
    suffix=STANDARD.search(base);base=STANDARD.sub('',base)
    # In a transition year both standards can appear; the filing's own one wins.
    own=(suffix[1] if suffix else 'Japan GAAP')==standard
    for item,(expected,names,fallback) in ITEMS.items():
        pool=names if summary else fallback
        if base in pool and unit==expected:
            yield item,(0 if summary else 100)+(0 if own else 10)+pool.index(base)


def parse(body,edinet_code):
    """Return (rows by period, issues). One row per reported period and scope."""
    best={};nils=set();issues=[];standard='';parts={};side_business=set()
    for _,raw in documents_from_zip(body):
        try:root=ET.fromstring(raw)
        except ET.ParseError:raise EDINETError('edinet_xml_invalid') from None
        local=lambda tag:tag.rsplit('}',1)[-1]
        dei={local(e.tag):(e.text or '').strip() for e in root if local(e.tag).endswith('DEI')}
        if dei.get('EDINETCodeDEI') not in (None,'',edinet_code):raise EDINETError('edinet_instance_entity_mismatch')
        standard=dei.get('AccountingStandardsDEI') or standard
        own={'US GAAP':'USGAAP'}.get(standard,standard)
        consolidated=dei.get('WhetherConsolidatedFinancialStatementsArePreparedDEI') in ('true','1')
        contexts={};units={}
        # A filer that stopped consolidating keeps its old consolidated years in
        # member-less contexts, next to its own figures marked NonConsolidated.
        marked=any(e.tag=='{'+XBRLI+'}context' and CONTEXT.match(e.attrib['id']) and e.attrib['id'].endswith('_NonConsolidatedMember') for e in root)
        for e in root:
            if e.tag=='{'+XBRLI+'}context' and CONTEXT.match(e.attrib['id']):
                entity=e.find('.//{'+XBRLI+'}identifier');period=e.find('{'+XBRLI+'}period')
                if entity is None or period is None or (entity.text or '').split('-')[0]!=edinet_code:continue
                members=[x.text or '' for x in e.iter() if local(x.tag) in ('explicitMember','typedMember')]
                if any(not m.endswith(':NonConsolidatedMember') and not m.endswith(':ConsolidatedMember') for m in members):continue
                end=period.find('{'+XBRLI+'}instant')
                if end is None:end=period.find('{'+XBRLI+'}endDate')
                if end is None or not end.text:continue
                scope='standalone' if any(m.endswith(':NonConsolidatedMember') for m in members) or not (consolidated or marked) else 'consolidated'
                contexts[e.attrib['id']]=(end.text.strip(),scope,'interim' if e.attrib['id'].startswith('Interim') else 'annual')
            elif e.tag=='{'+XBRLI+'}unit':
                measures=[(x.text or '').split(':')[-1] for x in e.iter() if x.tag=='{'+XBRLI+'}measure']
                units[e.attrib['id']]='/'.join(measures) if len(measures)<=2 else None
        for e in root:
            where=contexts.get(e.attrib.get('contextRef'))
            if not where or not e.tag[1:].startswith(TRUSTED):continue
            name=STANDARD.sub('',local(e.tag))
            if name.startswith('GrossProfitOn') and name!=CONTRACT_PROFIT:side_business.add(where)
            if name in PART_OF and units.get(e.attrib.get('unitRef'))=='JPY' and e.attrib.get(XSI_NIL) not in ('true','1'):
                value=number(e.text);found=parts.setdefault(where+(PART_OF[name],),{})
                if name in found and found[name]!=value:value=None;issues.append('conflict:'+PART_OF[name])
                found[name]=value
            for item,preference in match(local(e.tag),units.get(e.attrib.get('unitRef')),own):
                key=where+(item,)
                if e.attrib.get(XSI_NIL) in ('true','1'):nils.add(key);continue
                value=number(e.text)
                if value is None:issues.append('number_unresolved:'+item);continue
                old=best.get(key)
                if old and old[0]==preference and old[1]!=value:
                    # Same element, same period, two values: do not pick one.
                    best[key]=(preference,None,local(e.tag));issues.append('conflict:'+item)
                elif not old or preference<old[0]:best[key]=(preference,value,local(e.tag))
    for key,found in parts.items():
        names=next(g&set(found) for g in SUMS[key[3]] if g&set(found))
        # One unreadable part makes the total unknown rather than too small.
        best[key]=(0,None if any(found[n] is None for n in names) else sum(found[n] for n in names),'+'.join(sorted(names)))
    for where in side_business:
        if best.get(where+('gross_profit',),(0,0,''))[2]==CONTRACT_PROFIT:del best[where+('gross_profit',)];issues.append('partial:gross_profit')
    rows={}
    for (end,scope,period,item),(_,value,tag) in best.items():
        row=rows.setdefault((end,scope,period),dict(period_end=end,scope=scope,period=period,values={},tags={},nil=[]))
        if value is not None:row['values'][item]=value;row['tags'][item]=tag
    for end,scope,period,item in nils:
        row=rows.setdefault((end,scope,period),dict(period_end=end,scope=scope,period=period,values={},tags={},nil=[]))
        if item not in row['values']:row['nil'].append(item)
    for row in rows.values():row.update(standard=standard,nil=sorted(row['nil']))
    return sorted(rows.values(),key=lambda r:(r['period_end'],r['scope'],r['period'])),sorted(set(issues))


def overlay(documents):
    """Merge an original and its corrections, oldest first; a correction wins."""
    merged={}
    for rows in documents:
        for row in rows:
            key=(row['period_end'],row['scope'],row['period'])
            target=merged.setdefault(key,dict(row,values={},tags={},nil=[],known={}))
            target['values'].update(row['values']);target['tags'].update(row['tags'])
            target['known']={**target.get('known',{}),**row.get('known',{})}
            target['nil']=sorted((set(target['nil'])|set(row['nil']))-set(target['values']))
    return sorted(merged.values(),key=lambda r:r['period_end'])


def owners_equity(row):
    v=row['values']
    if 'equity' in v:return v['equity']
    if 'shareholders_equity' in v:return v['shareholders_equity']+v.get('valuation_adjustments',Decimal(0))
    if v.get('equity_ratio') is not None and 'assets' in v and abs(v['equity_ratio'])<=1:return v['equity_ratio']*v['assets']
    return None


def misscaled(reported,calculated):
    """A percentage typed into a ratio element is about 100 times too large."""
    return calculated is not None and calculated!=0 and 50<=abs(reported/calculated)<=200


def positive(row,item):
    """True/False when the filing says so, None when it says nothing."""
    if item!='dps':
        value=row['values'].get(item)
        return None if value is None else value>0
    # A nil annual dividend is normal in a split year. It counts as paid only if
    # the same filing reports an interim dividend or a payout ratio above zero.
    if any(row['values'].get(k,Decimal(0))>0 for k in ('dps','interim_dps','payout_ratio')):return True
    return False if 'dps' in row['values'] or 'dps' in row['nil'] else None


def streak(rows,item):
    """(consecutive latest years above zero, years visible). None if unknown."""
    states=[positive(r,item) for r in rows[-YEARS:]]
    if not states or states[-1] is None:return None,0
    count=0
    for state in reversed(states):
        if not state:break
        count+=1
    return count,sum(s is not None for s in states)


def restatement(annual_rows,later_rows):
    """Factor by which a later report restated the last annual EPS (a split)."""
    m=measures(annual_rows);old=m['values'].get('eps')
    for row in later_rows:
        new=row['values'].get('eps')
        if old and new and row['period']=='annual' and row['scope']==m['scope'] and row['period_end']==m['period_end'] and abs(new/old-1)>Decimal('0.02'):
            return new/old
    return None


def latest_scope(annual):
    """Use the scope of the latest year: old consolidated years are not "latest"."""
    core={'roe','equity_ratio','cfo','eps','net_income','assets'};filled=[r for r in annual if set(r['values'])&core]
    newest=max((r['period_end'] for r in filled),default='')
    return filled,'consolidated' if any(r['scope']=='consolidated' and r['period_end']==newest for r in filled) else 'standalone'


def measures(rows):
    """Measures from the annual rows of one company, without any share price."""
    annual=[r for r in rows if r['period']=='annual'];result=dict(values={},basis={},missing=[])
    filled,scope=latest_scope(annual);group=[r for r in filled if r['scope']==scope];own=[r for r in annual if r['scope']=='standalone']
    if not group:return dict(result,missing=['roe','equity_ratio','cfo_streak','dividend_streak','eps','bps'],scope=None,period_end=None)
    last=group[-1];previous=group[-2] if len(group)>1 else None;v=last['values'];out=result['values'];basis=result['basis']
    equity=owners_equity(last);before=owners_equity(previous) if previous else None
    ratio=equity/v['assets'] if equity is not None and v.get('assets') else None
    if 'equity_ratio' in v and abs(v['equity_ratio'])<=1 and not misscaled(v['equity_ratio'],ratio):
        out['equity_ratio']=v['equity_ratio'];basis['equity_ratio']='reported'
    elif ratio is not None:out['equity_ratio']=ratio;basis['equity_ratio']='calculated'
    average=(equity+before)/2 if equity is not None and before is not None else equity
    roe=v['net_income']/average if 'net_income' in v and average and average>0 else None
    if 'roe' in v and not misscaled(v['roe'],roe):out['roe']=v['roe'];basis['roe']='reported'
    elif roe is not None:out['roe']=roe;basis['roe']='calculated'
    for item in ('eps','bps'):
        if item in v:out[item]=v[item];basis[item]='reported'
    # Cash flow is reported once per year, consolidated or not. When a filer starts
    # or stops consolidating, the other scope is that year's only cash flow.
    chosen={r['period_end']:r for r in filled if r['scope']!=scope and 'cfo' in r['values']}
    chosen.update({r['period_end']:r for r in group if 'cfo' in r['values'] or r['period_end'] not in chosen})
    flows=[chosen[k] for k in sorted(chosen)]
    for item,source,years in (('cfo_streak','cfo',flows),('dividend_streak','dps',own)):
        # Dividends per share are always reported by the filing company itself.
        # Stale history must not stand in for the latest fiscal year.
        if not years or years[-1]['period_end']!=last['period_end']:continue
        count,seen=streak(years,source)
        if count is not None:out[item]=Decimal(count);basis[item]=f'{seen} years visible'
    result.update(scope=scope,period_end=last['period_end'],standard=last.get('standard',''),
                  missing=[k for k in ('roe','equity_ratio','cfo_streak','dividend_streak','eps','bps') if k not in out])
    return result
