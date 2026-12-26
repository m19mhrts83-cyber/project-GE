"""Read designated local contact only; never include its value in diagnostics."""
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

SEC_HOSTS = frozenset(('sec.gov', 'www.sec.gov', 'data.sec.gov'))


def read_sec_contact(path=None):
    value=os.environ.get('SEC_CONTACT_EMAIL')
    if value is None:
        path=Path(path or Path.home()/'git-repos/.env.jarvis_private').expanduser()
        if path.exists():
            for line in path.read_text().splitlines():
                match=re.match(r'^\s*(?:export\s+)?SEC_CONTACT_EMAIL\s*=\s*(.*?)\s*$',line)
                if match:
                    value=match[1]
                    if value[:1] in ('"', "'") and value[-1:]==value[:1]:
                        value=value[1:-1]
                    else:
                        value=value.split(' #',1)[0].strip()
                    break
    # A malformed/header-injecting value is equivalent to unset, without echo.
    return value if value and re.fullmatch(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',value) else None


def sec_user_agent(contact):
    return 'EarningsResearch/0.3'+(' '+contact if contact else '')


class SECRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urllib.parse.urlsplit(newurl)
        if target.scheme!='https' or target.hostname not in SEC_HOSTS or target.username or target.password:
            raise ValueError('SEC redirect rejected')
        return super().redirect_request(req,fp,code,msg,headers,newurl)
