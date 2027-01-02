"""885: A is the default. Preferences use owner_decisions, events use report_log.

No notification body is copied to Supabase. Existing quiet_reports keeps the original.
Important legacy callers fail open; ordinary events fail quiet even before the SQL upgrade.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

IMPORTANT = frozenset(('deadline', 'approval', 'serious_fault'))
KINDS = (*sorted(IMPORTANT), 'decision', 'answer', 'progress', 'done', 'coordination', 'normal')
MODES = ('immediate', 'digest', 'quiet')
TARGET = 'notification_rule'


def source_key(value: str) -> str:
    value = str(value or '000').strip()
    return value if re.fullmatch(r'[A-Za-z0-9_.-]{1,60}', value) else '000'


def classify(text: str, channel: str, kind: str | None = None) -> str:
    if kind in IMPORTANT:
        return kind
    # Explicit recovery/normal reports do not become an incident merely by using #ops.
    if re.search(r'^(?:復旧しました|正常に戻りました|回復しました|問題ありません)', text.strip()) and not re.search(r'未解決|引き続き|ただし|残る|至急|期限', text):
        return kind if kind in KINDS else 'normal'
    # Consult/ops and explicit risk language remain protected for legacy callers.
    # A caller cannot demote a legacy important message by supplying normal.
    if channel.lstrip('#') == 'consult' or re.search(r'承認(?!済|不要)|了承.{0,8}(必要|待ち)|送って(?:よい|いい)|(?:送信|マージ|公開|振込|支払|注文|契約|削除|登録).{0,10}(?:してよい|していい|してもよい|してもいい)', text):
        return 'approval'
    if channel.lstrip('#') == 'ops' or re.search(r'漏えい|漏洩|本番.{0,10}(停止|止ま)|重大.{0,8}(障害|異常)|締切切れ|不正送金', text):
        return 'serious_fault'
    if re.search(r'期限直前|今日.{0,8}(期限|締切)|本日.{0,8}(期限|締切)|夜.{0,8}間に合わ|至急', text):
        return 'deadline'
    if kind in KINDS:
        return kind
    if re.search(r'判断|選んで|可否', text):
        return 'decision'
    if re.search(r'完了|済み|済[｜。]|success', text):
        return 'done'
    if re.search(r'着手|途中|経過', text):
        return 'progress'
    return 'coordination' if channel.lstrip('#') in ('hub', 'ai-hub', 'deal', 'purchase') else 'normal'


def choose(kind: str, preference: str | None = None, *, digest_run: bool = False) -> str:
    if kind in IMPORTANT:
        return 'immediate'
    if preference == 'immediate':
        return 'immediate'
    if preference == 'digest':
        return 'immediate' if digest_run else 'digest'
    return 'quiet'


def request(method: str, url: str, headers: dict, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={'Content-Type': 'application/json', **headers})
    with urllib.request.urlopen(req, timeout=8) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def preference(source: str, kind: str) -> str | None:
    url = os.environ.get('JARVIS_SUPABASE_URL', '').rstrip('/')
    key = os.environ.get('JARVIS_SUPABASE_SERVICE_ROLE_KEY', '')
    if not url or not key:
        return None
    query = urllib.parse.urlencode({'select': 'payload,action', 'surface': 'eq.rule_review',
        'target_type': 'eq.' + TARGET, 'target_id': 'eq.' + source + ':' + kind,
        'order': 'created_at.desc,id.desc', 'limit': '1'})
    rows = request('GET', url + '/rest/v1/owner_decisions?' + query, {'apikey': key, 'Authorization': 'Bearer ' + key})
    if not rows or rows[0].get('action') != 'rule_accept':
        return None
    mode = (rows[0].get('payload') or {}).get('notification_mode')
    return mode if mode in MODES else None


def log_event(source: str, kind: str, mode: str, text: str, channel: str, event_ref: str = '',
              item: int | None = None, request_ts: str | None = None) -> bool:
    from jarvis_quiet_report import record
    # Preserve the existing local record even if the production table still has the old schema.
    local = record('notification:' + source + ':' + kind + ':' + mode, text)
    now = datetime.now(timezone.utc)
    ref = event_ref or hashlib.sha256((source + ':' + kind + ':' + channel + ':' + now.date().isoformat() + ':' + text).encode()).hexdigest()
    safe_ref = ref if re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', ref) else hashlib.sha256(ref.encode()).hexdigest()
    event = {'v': 1, 'source': source, 'category': kind, 'mode': mode,
             'event_ref': safe_ref, 'channel': channel, 'example': kind,
             'origin_item': item if isinstance(item, int) and item > 0 else None,
             'origin_request_ts': request_ts if request_ts and re.fullmatch(r'[0-9]{10}\.[0-9]{6}', request_ts) else None}
    try:
        from jarvis_report_log import bot_headers
        env = dict(os.environ)
        def auth_post(url, body, headers):
            result = request('POST', url, headers, body)
            return 200, json.dumps(result)
        headers = {**bot_headers(env, auth_post), 'Prefer': 'return=minimal'}
        ts = f'{time.time():.6f}'
        request('POST', env['JARVIS_SUPABASE_URL'].rstrip('/') + '/rest/v1/report_log', headers,
            {'kind': 'notification', 'item': 885, 'run_kind': 'self',
             'run_id': 'notification-' + hashlib.sha256(ref.encode()).hexdigest()[:40],
             'request_ts': event['origin_request_ts'] or ts, 'work_type': '定型', 'agent': source, 'model': None,
             'notification': event})
    except (Exception, SystemExit):
        # Missing column/check/credentials/network: never retry an ambiguous insert.
        return local
    return local


def gate(text: str, channel: str, source: str = '000', kind: str | None = None,
         *, digest_run: bool = False, dry_run: bool = False, event_ref: str = '',
         item: int | None = None, request_ts: str | None = None) -> dict:
    source = source_key(source)
    kind = classify(text, channel, kind)
    pref = None
    if kind not in IMPORTANT and not dry_run:
        try:
            pref = preference(source, kind)
        except Exception:
            pass
    mode = choose(kind, pref, digest_run=digest_run)
    try:
        if dry_run:
            recorded = True
        elif kind in IMPORTANT:
            # Do not wait on authentication or a DB deployment before an urgent send.
            from jarvis_quiet_report import record
            recorded = record('notification:' + source + ':' + kind + ':' + mode, text)
        else:
            recorded = log_event(source, kind, mode, text, channel, event_ref, item, request_ts)
    except Exception:
        recorded = False
    return {'send': mode == 'immediate', 'mode': mode, 'source': source,
            'category': kind, 'recorded': recorded, 'important': kind in IMPORTANT}
