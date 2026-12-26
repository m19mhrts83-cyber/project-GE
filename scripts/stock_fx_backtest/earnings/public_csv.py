"""Bounded, keyless FRED CSV transport using the system curl TLS stack."""
import subprocess
import urllib.parse
from .model import digest,now


def fetch_fred_csv(url):
    # No generic subprocess downloader: contact/key/header arguments are absent.
    target=urllib.parse.urlsplit(url)
    if target.scheme!='https' or target.netloc!='fred.stlouisfed.org' or target.path!='/graph/fredgraph.csv' or target.query!='id=DEXJPUS':
        raise ValueError('unsupported_public_csv_url')
    result=subprocess.run(['curl','--disable','--silent','--show-error','--max-time','35',
                           '--max-filesize','20000000','--proto','=https',
                           '--user-agent','EarningsResearch/0.3 LocalPersonalResearch',
                           '--write-out','\n%{http_code}',url],capture_output=True,timeout=40)
    if result.returncode:
        raise RuntimeError('public_csv_transport_failed')
    body,separator,code=result.stdout.rpartition(b'\n')
    if not separator or code!=b'200':
        raise RuntimeError('public_csv_http_failed')
    if len(body)>20_000_000:
        raise RuntimeError('public_csv_too_large')
    return dict(url=url,retrieved_at=now(),content_type='text/csv',sha256=digest(body),body=body)
