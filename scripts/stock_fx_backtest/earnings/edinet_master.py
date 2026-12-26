"""Read the public EDINET issuer master without broadening an active manifest."""
import csv
import io
import json
import zipfile
from .model import normalize
from .edinet import EDINETError


def listed_master(body,universe):
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names=[i for i in z.infolist() if i.filename.lower().endswith('.csv')]
        if len(names)!=1 or names[0].file_size>20_000_000:raise EDINETError('edinet_master_invalid')
        rows=list(csv.reader(z.read(names[0]).decode('cp932').splitlines()))
    header=next((i for i,r in enumerate(rows) if '上場区分' in r and '証券コード' in r),None)
    if header is None:raise EDINETError('edinet_master_header_missing')
    selected=[];denied=0;listed=0
    for fields in rows[header+1:]:
        item=dict(zip(rows[header],fields));code=item.get('証券コード','').strip()
        if item.get('上場区分')!='上場' or not __import__('re').fullmatch(r'[0-9A-Z]{4}0',code):continue
        listed+=1;c=None
        for alias in (code[:-1]+'.T',item.get('提出者名','').replace('株式会社','').strip(),item.get('提出者名（英字）','')):
            cid=universe.aliases.get(normalize(alias))
            if cid:c=universe.companies[cid];break
        if c and c['role']=='exclude':denied+=1;continue
        selected.append(dict(edinet_code=item['ＥＤＩＮＥＴコード'],symbol=code[:-1]+'.T',name=item['提出者名'],industry=item.get('提出者業種'),role=c['role'] if c else 'not_in_active_manifest',candidate_allowed=not c or c['role']=='observe'))
    return dict(version_note=rows[0],source_listed_count=listed,excluded_count=denied,eligible_candidate_count=sum(x['candidate_allowed'] for x in selected),companies=selected,note='EDINET listed issuer set; reconcile JPX exchange universe before using as a verified whole-market denominator')
