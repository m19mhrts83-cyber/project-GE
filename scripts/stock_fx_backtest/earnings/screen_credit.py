"""Reference columns for companies with an equity-ratio mark: what falls due, and cash.

Read from the annual report already stored on this Mac, for marked companies only.
Nothing is estimated. What the report does not state in a readable way is listed in
"unconfirmed"; a missing element is never taken as "no debt".
"""
import html
import re
import unicodedata
import xml.etree.ElementTree as ET
from decimal import Decimal

from .edinet import EDINETError,XBRLI,documents_from_zip
from .screen_metrics import STANDARD,TRUSTED,XSI_NIL,number,plain

# Alternatives for the amount due within a year, best first. Leases are not in it.
CURRENT=({'InterestBearingLiabilitiesCL'},{'BondsAndBorrowingsCL'},
  {'BorrowingsCL','BondsPayableCL','CurrentPortionOfLongTermBorrowingsCL','ShortTermLoansPayable','CurrentPortionOfLongTermLoansPayable','CurrentPortionOfBonds','ShortTermBondsPayable','CommercialPapersLiabilities','CurrentPortionOfNonRecourseLoansCL',
   'ShortTermLoansPayableToSubsidiariesAndAffiliates','CurrentPortionOfLongTermLoansPayableToSubsidiariesAndAffiliates'})
BONDS={'BondsPayable','CurrentPortionOfBonds','BondsPayableCL','BondsPayableNCL','ShortTermBondsPayable','ConvertibleBondTypeBondsWithSubscriptionRightsToShares','BondsWithSubscriptionRightsToSharesNCL'}
LOANS=re.compile(r'^Annexed(?:Consolidated)?DetailedScheduleOfBorrowings\w*TextBlock$')
BOND_TABLE=re.compile(r'^Annexed(?:Consolidated)?DetailedScheduleOfCorporateBonds\w*TextBlock$')
NONE_STATED=re.compile(r'該当事項は(?:ありません|ございません|ない)|該当事項なし')
DATE=re.compile(r'(?:19|20)\d\d年|(?:平成|令和)(?:元|\d+)年|(?:19|20)\d\d[./]\d')


def table_rows(block):
    clean=lambda x:re.sub(r'\s+','',html.unescape(re.sub(r'<[^>]+>','',x)))
    return [[clean(c) for c in re.findall(r'<t[dh]\b.*?</t[dh]>',row,re.S|re.I)] for row in re.findall(r'<tr\b.*?</tr>',block,re.S|re.I)]


def column(rows,title,wanted=lambda label:True):
    """Cells under a column title, for the rows whose first cell is wanted."""
    found=[];at=None
    for row in rows:
        hit=next((i for i,c in enumerate(row) if title in c),None)
        if hit is not None:at=(hit,len(row));continue
        if at and len(row)==at[1] and wanted(row[0]) and DATE.search(row[at[0]]):found.append(row[at[0]])
    return list(dict.fromkeys(found))


WITHIN_A_YEAR=re.compile('1年以?内')


def long_term(label):
    label=unicodedata.normalize('NFKC',label);return '長期借入金' in label and ('除く' in label or not WITHIN_A_YEAR.search(label))


def schedule_due(rows,text):
    """Loans due within a year by the filer's own schedule, or None if unreadable.

    Railways and utilities book the current part of long loans under a wider line of
    the balance sheet, so the balance sheet elements alone can be far too small.
    """
    plain_text=unicodedata.normalize('NFKC',text);unit=next((n for word,n in (('千円',1000),('百万円',1000000)) if word in plain_text),None);at=None;total=Decimal(0);seen=False
    for row in rows:
        row=[unicodedata.normalize('NFKC',c) for c in row];hit=next((i for i,c in enumerate(row) if '当期末残高' in c),None)
        if hit is not None:at=(hit,len(row));continue
        if not at or len(row)!=at[1] or '除く' in row[0] or 'リース' in row[0] or not ('短期借入金' in row[0] or 'コマーシャル' in row[0] or WITHIN_A_YEAR.search(row[0])):continue
        value=row[at[0]].replace(',','')
        if re.fullmatch(r'\d+',value):total+=int(value);seen=True
        elif not re.fullmatch(r'[-‐―—–─ー−]*',value):return None
        else:seen=True
    return total*unit if seen and unit else None


def read(body,edinet_code,scope):
    """Amount due within a year and the stated repayment periods of one report."""
    amounts={};bonds=False;blocks={LOANS:[],BOND_TABLE:[]}
    contexts=('CurrentYearInstant',) if scope=='consolidated' else ('CurrentYearInstant_NonConsolidatedMember','CurrentYearInstant')
    for _,raw in documents_from_zip(body):
        try:root=ET.fromstring(raw)
        except ET.ParseError:raise EDINETError('edinet_xml_invalid') from None
        units={e.attrib['id']:[(x.text or '').split(':')[-1] for x in e.iter('{'+XBRLI+'}measure')] for e in root if e.tag=='{'+XBRLI+'}unit'}
        for e in root:
            name=e.tag.rsplit('}',1)[-1]
            if name=='EDINETCodeDEI' and (e.text or '').strip() not in ('',edinet_code):raise EDINETError('edinet_instance_entity_mismatch')
            if not e.tag[1:].startswith(TRUSTED):continue
            for pattern,found in blocks.items():
                if pattern.match(name) and e.text:found.append((name,e.text))
            name=STANDARD.sub('',name);where=e.attrib.get('contextRef')
            if where not in contexts or units.get(e.attrib.get('unitRef'))!=['JPY'] or e.attrib.get(XSI_NIL) in ('true','1'):continue
            value=number(e.text);bonds=bonds or (name in BONDS and bool(value))
            if any(name in group for group in CURRENT):
                old=amounts.setdefault(where,{});old[name]=value if name not in old or old[name]==value else None
    found=next((amounts[c] for c in contexts if c in amounts),{});group=next((g&set(found) for g in CURRENT if g&set(found)),set());parts=[found[n] for n in group]
    due=sum(parts) if parts and None not in parts else None
    # The group's own schedule comes first; a parent-only one is used for a parent-only report.
    text=lambda pattern:next((t for n,t in sorted(blocks[pattern],key=lambda x:('Consolidated' in x[0])!=(scope=='consolidated'))),None)
    loans,bond_table=text(LOANS),text(BOND_TABLE);until='';bond_until='';unconfirmed=[]
    if loans:
        rows=table_rows(loans);until='、'.join(column(rows,'返済期限',long_term));stated=not rows and NONE_STATED.search(html.unescape(loans))
        if stated:until='借入なしと記載'
        if stated and due is None and not bonds:due=Decimal(0)
        scheduled=schedule_due(rows,html.unescape(loans)) if rows else None
        # Never show less than the schedule states; rounding is below one percent.
        if rows and due is not None and (scheduled is None or due<scheduled*Decimal('0.99')-1000000):due=None
    if bond_table and bonds:
        dates=column(table_rows(bond_table),'償還期限');bond_until='、'.join(dates)
    if due is None:unconfirmed.append('due_1y')
    if not until:unconfirmed.append('long_term_until')
    if bonds and not bond_until:unconfirmed.append('bonds_until')
    return dict(due_1y=due,long_term_until=until[:400],bonds_until=bond_until[:400],unconfirmed=unconfirmed)


def store(screen,month,rows,created):
    """One row per marked company, from the report its frozen list used."""
    for r in sorted(rows,key=lambda r:r['symbol']):
        found=screen.signal(r['edinet_code'],r['as_of']);record=dict(month=month,edinet_code=r['edinet_code'],symbol=r['symbol'],doc_id='',period_end='',cash=None,due_1y=None,cash_to_due=None,long_term_until='',bonds_until='',created_at=created);missing=['cash','due_1y','long_term_until']
        if found:
            # Corrections rarely repeat the schedules: take the newest report that has them.
            cash=found['numbers'].get('cash');record.update(period_end=found['period_end'],cash=cash and cash['v']);best=None
            for source in reversed(found['sources']):
                path=screen.db.execute('SELECT raw_path FROM documents WHERE doc_id=?',(source['doc_id'],)).fetchone()[0]
                try:part=read((screen.root/path).read_bytes(),r['edinet_code'],found['scope'])
                except (EDINETError,OSError,TypeError):continue
                if best is None or len(part['unconfirmed'])<len(best[1]['unconfirmed']):best=(source['doc_id'],part)
            if best:
                doc,part=best;due=part['due_1y'];missing=([] if cash else ['cash'])+part['unconfirmed'];record.update(doc_id=doc,due_1y=plain(due),long_term_until=part['long_term_until'],bonds_until=part['bonds_until'],
                    cash_to_due=plain(round(Decimal(cash['v'])/due,3)) if cash and due else None)
            elif cash:missing=missing[1:]
        record['unconfirmed']=','.join(missing);names=list(record)
        screen.db.execute(f"INSERT INTO screen_credit ({','.join(names)}) VALUES ({','.join('?'*len(names))})",list(record.values()))
