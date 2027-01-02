#!/usr/bin/env python3
"""746: file-only shadow producers and daily evidence ledger. No AI or delivery API."""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value

JST = ZoneInfo('Asia/Tokyo')
START, END = date(2027, 1, 5), date(2027, 1, 18)
ROOT = Path.home() / '.jarvis_state' / 'item746'
SLOTS = ('09:31', '11:31', '13:31', '15:31', '17:31')
LABELS = {1: '返信', 2: '天気', 3: '週報', 4: '不動産9:00', 5: 'S1', 6: '楽待', 7: '修繕オプチャ'}
CRITERIA = {1: '1,4,5', 2: '1,4,6', 3: '1,2,5', 4: '2,3,4', 5: '2', 6: '2,4', 7: '2'}
UNKNOWN = '未確認'


def stamp() -> str:
    return datetime.now(JST).isoformat(timespec='seconds')


def parse_at(value: str) -> datetime:
    at = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if at.tzinfo is None:
        raise ValueError('timezone required')
    return at.astimezone(JST)


def write_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.chmod(0o600)
    temp.replace(path)


def event_path(root: Path, side: str, day: date, target: int, case: str) -> Path:
    key = hashlib.sha256(case.encode()).hexdigest()[:24]
    return root / side / day.isoformat() / str(target) / f'{key}.json'


def store_event(root: Path, side: str, target: int, case: str, at: str, **data) -> dict:
    day = parse_at(at).date()
    row = dict(target=target, case_id=case, at=at, **data)
    path = event_path(root, side, day, target, case)
    if not path.exists():
        write_json(path, row)
    return json.loads(path.read_text())


def request_json(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.load(resp)


def slack_day(channel: str, day: date, token: str) -> list[dict]:
    lo = datetime.combine(day, time(), JST).timestamp()
    hi = datetime.combine(day + timedelta(days=1), time(), JST).timestamp()
    out, cursor = [], ''
    for _ in range(100):
        params = dict(channel=channel, oldest=f'{lo:.6f}', latest=f'{hi:.6f}', limit=200, cursor=cursor)
        data = request_json('https://slack.com/api/conversations.history?' + urllib.parse.urlencode(params), token)
        if data.get('ok') is not True:
            raise RuntimeError('Slack read refused')
        out.extend(data.get('messages', []))
        cursor = data.get('response_metadata', {}).get('next_cursor', '')
        if not cursor:
            return out
    raise RuntimeError('Slack pagination incomplete')


def weather_fields(text: str) -> dict:
    fields = {}
    for label in ('今日の天気', '予定', '乗る便', '明日の天気', 'メモ'):
        found = re.search(re.escape(label) + r'[:：]\s*([^\n]+)', text)
        if found:
            fields[label] = found.group(1).strip()
    return fields


def weather(root: Path, now: datetime) -> int:
    import jarvis_weather_morning_brief as brief
    from jarvis_weather_transit_hints import build_transit_section
    brief.WMO_LABELS.update({56: '弱い着氷性霧雨', 57: '強い着氷性霧雨', 66: '弱い着氷性の雨',
                            67: '強い着氷性の雨', 71: '弱い雪', 73: '雪', 75: '強い雪', 77: '雪あられ',
                            82: '激しいにわか雨', 85: '弱いにわか雪', 86: '強いにわか雪',
                            96: '雹を伴う雷雨', 99: '強い雹を伴う雷雨'})
    if not (brief.token_dir() / brief.CALENDAR_TOKEN).is_file() and not brief.setting(brief.TOKEN_DIR_ENV):
        brief.MANUAL = Path.home() / 'git-repos' / '215_kamiooya' / 'C1_cursor' / '1b_Cursorマニュアル'
    day = now.date().isoformat()
    case = f'weather:{day}'
    path = event_path(root, 'new', now.date(), 2, case)
    if path.exists() and json.loads(path.read_text()).get('status') == 'ok':
        return 0
    fields, errors = {}, []
    try:
        forecast = brief.fetch_open_meteo(*brief.load_home_lat_lon())
        dates = forecast.get('daily', {}).get('time', [])
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        if day not in dates or tomorrow not in dates:
            raise ValueError('forecast dates missing')
        for key in ('weathercode', 'temperature_2m_max', 'temperature_2m_min'):
            if len(forecast['daily'][key]) < 2 or any(v is None for v in forecast['daily'][key][:2]):
                raise ValueError('forecast incomplete')
        if any(code not in brief.WMO_LABELS for code in forecast['daily']['weathercode'][:2]):
            raise ValueError('unknown weather code')
        if any(v is None for d in (day, tomorrow) for v in brief.precip_buckets_for_day(forecast, d).values()):
            raise ValueError('precipitation buckets incomplete')
        fields['今日の天気'] = brief.weather_summary(forecast, day=day).replace('\n', ' · ')
        fields['明日の天気'] = brief.weather_summary(forecast, day=tomorrow).replace('\n', ' · ')
    except Exception as exc:
        errors.append('weather:' + type(exc).__name__)
    try:
        events, calendar_md = brief.fetch_calendar(day)
        fields['予定'] = calendar_md.replace('\n', ' / ').strip(' /')
        transit = build_transit_section(events, **brief.transit_options())
        fields['乗る便'] = transit.replace('\n', ' / ').strip(' /')
    except Exception as exc:
        errors.append('calendar/transit:' + type(exc).__name__)
    fields['メモ'] = 'AIなし・Open-Meteo。予定と乗換は取得した材料のみ。'
    for label in ('今日の天気', '予定', '乗る便', '明日の天気'):
        fields.setdefault(label, UNKNOWN)
    body = f'【746 天気・並行出力】{day}\n\n' + '\n\n'.join(f'• {k}: {v}' for k, v in fields.items()) + '\n'
    out = root / 'drafts' / day / 'weather.md'
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    out.write_text(body, encoding='utf-8')
    out.chmod(0o600)
    # A failed attempt is retained separately, never blocks a retry.
    row = dict(target=2, case_id=case, at=stamp(), status='failed' if errors else 'ok',
               fields=fields, errors=errors, output=str(out))
    write_json(path if not errors else path.with_name(path.stem + '-failed.json'), row)
    return int(bool(errors))


def gmail_service(token_override: str | None = None):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    token = token_override or personal_value('ITEM746_GMAIL_TOKEN_PATH')
    if not token:
        token = str(Path.home() / 'git-repos' / '215_kamiooya' / 'C1_cursor' / '1b_Cursorマニュアル' / 'token_livingsupport.json')
    creds = Credentials.from_authorized_user_file(str(Path(token).expanduser()))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build('gmail', 'v1', credentials=creds, cache_discovery=False)


def notification_window(now: datetime, slot: str) -> tuple[datetime, datetime]:
    end = datetime.combine(now.date(), time.fromisoformat(slot), JST)
    index = SLOTS.index(slot)
    if index:
        start = datetime.combine(now.date(), time.fromisoformat(SLOTS[index - 1]), JST)
    else:
        prev = now.date() - timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= timedelta(days=1)
        start = datetime.combine(prev, time.fromisoformat(SLOTS[-1]), JST)
    return start, end


def rakumachi(root: Path, now: datetime, slot: str) -> int:
    if now.weekday() >= 5 or slot not in SLOTS:
        raise ValueError('weekday slot required')
    start, end = notification_window(now, slot)
    if now < end:
        raise ValueError('slot not reached')
    case = 'rakumachi:' + end.isoformat()
    path = event_path(root, 'new', now.date(), 6, case)
    if path.exists():
        return 0
    service = gmail_service()
    users = service.users().messages()
    query = f'from:(rakumachi.jp) subject:メッセージ after:{int(start.timestamp())-1} before:{int(end.timestamp())+1}'
    page, rows = '', []
    while True:
        data = users.list(userId='me', q=query, maxResults=100, pageToken=page).execute()
        for item in data.get('messages', []):
            msg = users.get(userId='me', id=item['id'], format='metadata', metadataHeaders=['From', 'Subject', 'Date']).execute()
            headers = {h['name'].lower(): h['value'] for h in msg.get('payload', {}).get('headers', [])}
            sender = headers.get('from', '')
            if not re.search(r'@(?:[\w-]+\.)*rakumachi\.jp\b', sender, re.I):
                continue
            if 'メッセージが届きました' not in headers.get('subject', ''):
                continue
            received = datetime.fromtimestamp(int(msg['internalDate']) / 1000, JST)
            if not start <= received < end:
                continue
            rows.append(dict(id=msg['id'], thread_id=msg.get('threadId'), at=received.isoformat(), headers=headers,
                             body=UNKNOWN, reason='本文は楽待サイト内。通知数はサイトの新着数と同一とは未確認'))
        page = data.get('nextPageToken', '')
        if not page:
            break
    rows = sorted({r['id']: r for r in rows}.values(), key=lambda r: (r['at'], r['id']))
    store_event(root, 'new', 6, case, stamp(), status='ok', slot=slot, window_start=start.isoformat(),
                window_end=end.isoformat(), notification_count=len(rows), notifications=rows,
                message_count=None, coverage='notification-only', reason='サイト本文・新着件数は未確認')
    return 0



def collect_old_mail(root: Path, day: date, source: dict) -> None:
    """Exact subject match; incomplete/candidate sources must never establish zero."""
    from jarvis_weather_transit_hints import _gmail_body_text
    target = int(source['target'])
    service = gmail_service(source.get('token_path'))
    api = service.users().messages()
    lo = datetime.combine(day, time(), JST)
    hi = lo + timedelta(days=1)
    query = source['query'] + f' after:{int(lo.timestamp())-1} before:{int(hi.timestamp())+1}'
    page = ''
    while True:
        result = api.list(userId='me', q=query, maxResults=100, pageToken=page).execute()
        for item in result.get('messages', []):
            msg = api.get(userId='me', id=item['id'], format='full').execute()
            payload = msg.get('payload', {})
            headers = {h['name'].lower(): h['value'] for h in payload.get('headers', [])}
            at = datetime.fromtimestamp(int(msg['internalDate']) / 1000, JST)
            if not lo <= at < hi or not re.search(source['subject_pattern'], headers.get('subject', '')):
                continue
            store_event(root, 'old', target, 'gmail:' + item['id'], at.isoformat(), status='ok',
                        source='gmail', source_ref=item['id'], headers=headers, text=_gmail_body_text(payload),
                        candidate=source.get('candidate', False), timing_basis='Gmail internalDate（受信時刻）')
        page = result.get('nextPageToken', '')
        if not page:
            break
    if source.get('complete'):
        write_json(root / 'coverage' / day.isoformat() / f'{target}.json', dict(at=stamp(), complete=True))


def collect_old(root: Path, day: date, config: dict) -> list[str]:
    errors = []
    token = personal_value('SLACK_BOT_TOKEN')
    # Only a verified exact heading is built in. Other sources require a specific matcher.
    sources = [dict(target=2, channel='C0CKGEE604S', pattern=r'^【Grok定型報告】天気お知らせ', complete=True)]
    sources += config.get('slack_sources', [])
    for source in sources:
        target = int(source['target'])
        try:
            if not token:
                raise RuntimeError('Slack token missing')
            messages = slack_day(source['channel'], day, token)
            matched = [m for m in messages if re.search(source['pattern'], m.get('text', ''))
                       and (not source.get('user') or m.get('user') == source['user'])]
            for msg in matched:
                at = datetime.fromtimestamp(float(msg['ts']), JST).isoformat()
                store_event(root, 'old', target, 'slack:' + source['channel'] + ':' + msg['ts'], at,
                            status='ok', source='slack', source_ref=source['channel'] + '/' + msg['ts'],
                            text=msg.get('text', ''), fields=weather_fields(msg.get('text', '')) if target == 2 else {})
            if source.get('complete'):
                write_json(root / 'coverage' / day.isoformat() / f'{target}.json', dict(at=stamp(), complete=True))
        except Exception as exc:
            # A previous success is not evidence that a subsequent read succeeded.
            write_json(root / 'coverage' / day.isoformat() / f'{target}.json', dict(at=stamp(), complete=False))
            errors.append(f'old:{target}:{type(exc).__name__}')
    # Verified legacy daily-mail subject from the existing routine; other task mail
    # needs a configured matcher because ordinary research/forwarded mail is ambiguous.
    estate_token = Path.home() / 'git-repos/215_kamiooya/C1_cursor/1b_Cursorマニュアル/token_estate.json'
    mail_sources = [dict(target=4, token_path=str(estate_token), query='subject:"[Grok部長]" subject:日報',
                         subject_pattern=r'^\[Grok部長\]\s*日報\s*' + day.isoformat(), complete=False)]
    mail_sources += config.get('gmail_sources', [])
    for source in mail_sources:
        try:
            collect_old_mail(root, day, source)
        except Exception as exc:
            errors.append(f'old-mail:{source["target"]}:{type(exc).__name__}')
    return errors


def read_events(root: Path, side: str, day: date, target: int) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((root / side / day.isoformat() / str(target)).glob('*.json'))]


def expected(day: date, target: int) -> int | None:
    if target == 1:
        return None  # event-driven: no event is not proof that the inbox was checked
    if target == 2:
        return 1
    if target == 3:
        return int(day.weekday() == 6)
    if target == 4:
        return int(day.weekday() < 5)
    if target == 5:
        return int(day.weekday() in (0, 2, 4))
    if target == 6:
        return 5 if day.weekday() < 5 else 0
    return int(day.weekday() == 0)


def judge(root: Path, day: date, target: int) -> dict:
    old, new = (read_events(root, s, day, target) for s in ('old', 'new'))
    old = [r for r in old if r.get('status') == 'ok']
    new_ok = [r for r in new if r.get('status') == 'ok']
    coverage = root / 'coverage' / day.isoformat() / f'{target}.json'
    complete = coverage.exists() and json.loads(coverage.read_text()).get('complete') is True
    row = dict(day=day.isoformat(), target=target, name=LABELS[target], expected=expected(day, target),
               old_present=('候補あり（未確認）' if all(r.get('candidate') for r in old) else 'あり') if old else ('なし' if complete else UNKNOWN),
               old_at=';'.join(r['at'] for r in old) or UNKNOWN,
               new_present='あり' if new_ok else ('失敗' if new else UNKNOWN),
               new_at=';'.join(r['at'] for r in new_ok) or UNKNOWN,
               verdict=UNKNOWN, timing=UNKNOWN, content=UNKNOWN, reason='内容・対応する同一IDの照合が必要',
               criteria=CRITERIA[target], duplicate=UNKNOWN, usage=UNKNOWN, rework=UNKNOWN)
    if new and not new_ok:
        row['reason'] = '出力失敗: ' + ';'.join(','.join(r.get('errors', ['理由未確認'])) for r in new)
    if expected(day, target) == 0 and not old and not new:
        row.update(verdict='予定なし', reason='曜日に基づく予定。旧の停止や欠け0を意味しない')
    if target == 2:
        if len(old) > 1 or len(new_ok) > 1:
            row.update(verdict='ずれ', reason='同じ日の天気が複数。訂正版か二重か要確認')
        elif len(old) == len(new_ok) == 1:
            minutes = (parse_at(new_ok[0]['at']) - parse_at(old[0]['at'])).total_seconds() / 60
            row['timing'] = '30分以内' if abs(minutes) <= 30 else '30分超'
            required = {'今日の天気', '予定', '乗る便', '明日の天気', 'メモ'}
            valid = all(required <= set(r.get('fields', {})) and UNKNOWN not in r['fields'].values() for r in (old[0], new_ok[0]))
            row['content'] = ('一致' if old[0]['fields'] == new_ok[0]['fields'] else 'ずれ（表記・出典を含む）') if valid else UNKNOWN
            row['verdict'] = '一致' if row['content'] == '一致' and abs(minutes) <= 30 else 'ずれ'
            diffs = [k for k in ('今日の天気', '予定', '乗る便', '明日の天気', 'メモ')
                     if old[0].get('fields', {}).get(k) != new_ok[0].get('fields', {}).get(k)]
            row['reason'] = f'時差{minutes:.1f}分。差分項目: ' + ','.join(diffs) + '。原因・許容可否は未確認'
        elif complete and not old:
            row.update(verdict='ずれ', reason='全ページ読取済み・旧の天気投稿なし')
    if target == 6 and new_ok:
        row['reason'] = f'通知受信{len(new_ok)}/5枠。通知数とサイト新着数・判断の一致は未確認'
    if target not in (2, 6) and old and new_ok:
        old_by_id = {r['case_id']: r for r in old if not r.get('candidate')}
        paired = [(old_by_id[r['case_id']], r) for r in new_ok if r['case_id'] in old_by_id]
        if paired:
            timings = [abs((parse_at(n['at']) - parse_at(o['at'])).total_seconds()) <= 1800 for o, n in paired]
            row['timing'] = '30分以内' if all(timings) else '30分超'
            reviews = [n.get('comparison') for _, n in paired]
            reviewed = all(isinstance(v, dict) and v.get('verdict') in ('一致', 'ずれ')
                           and v.get('reason') and v.get('reviewer') for v in reviews)
            if reviewed and len(paired) == len(old) == len(new_ok):
                row['content'] = 'ずれ' if any(v['verdict'] == 'ずれ' for v in reviews) else '一致'
                row['verdict'] = '一致' if row['content'] == '一致' and all(timings) else 'ずれ'
                row['reason'] = ' / '.join(v['reason'] for v in reviews)
            else:
                row['reason'] = f'同一IDの対{len(paired)}件。未対応IDまたは理由・確認者つき内容判定が未確認'
    return row


def ledger(root: Path, now: datetime, config: dict) -> int:
    day = now.date()
    errors = collect_old(root, day, config)
    rows = [judge(root, day, t) for t in LABELS]
    write_json(root / 'ledger' / f'{day}.json', dict(at=stamp(), rows=rows, errors=errors))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    out = root / 'ledger' / f'{day}.csv'
    out.write_text(buf.getvalue(), encoding='utf-8')
    out.chmod(0o600)
    return int(bool(errors))


def watch(root: Path, now: datetime) -> list[str]:
    """Independent process: inspect actual successful evidence, never last process launch."""
    alerts = []
    for target in (2, 3, 4, 5, 6, 7):
        deadline = {2: time(6, 30), 3: time(22, 30), 4: time(9, 30),
                    5: time(11, 0), 6: time(18, 1), 7: time(11, 30)}[target]
        needed = expected(now.date(), target)
        if now.time() < deadline or not needed:
            continue
        events = read_events(root, 'new', now.date(), target)
        if target == 6:
            found = {r.get('slot') for r in events if r.get('status') == 'ok'}
            if not set(SLOTS) <= found:
                alerts.append('6:notification slots missing')
        elif not any(r.get('status') == 'ok' for r in events):
            alerts.append(f'{target}:output missing/failed')
    if now.time() >= time(22, 30):
        path = root / 'ledger' / f'{now.date()}.json'
        if not path.exists() or json.loads(path.read_text()).get('errors'):
            alerts.append('ledger missing/failed')
        elif any(r.get('target') == 2 and r.get('old_present') == 'なし' for r in json.loads(path.read_text()).get('rows', [])):
            alerts.append('2:legacy weather absent')
    write_json(root / 'watch' / f'{now.date()}.json', dict(at=stamp(), alerts=alerts, ok=not alerts))
    return alerts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['weather', 'rakumachi', 'ledger', 'watch', 'record'])
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--slot', choices=SLOTS)
    parser.add_argument('--event', type=Path, help='private JSON for record (side, target, case_id, at, status)')
    args = parser.parse_args()
    os.umask(0o077)
    now = datetime.now(JST)
    if not START <= now.date() <= END and args.command != 'record':
        print('746: outside shadow period; no operation')
        return 0
    args.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.root / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('746: busy; evidence not updated')
            return 1
        try:
            config = json.loads(args.config.read_text()) if args.config else {}
            if args.command == 'weather':
                return weather(args.root, now)
            if args.command == 'rakumachi':
                return rakumachi(args.root, now, args.slot)
            if args.command == 'ledger':
                return ledger(args.root, now, config)
            if args.command == 'watch':
                return int(bool(watch(args.root, now)))
            data = json.loads(args.event.read_text())
            side, target, case, at = (data.pop(k) for k in ('side', 'target', 'case_id', 'at'))
            if side not in ('old', 'new') or target not in LABELS or not case or data.get('status') not in ('ok', 'failed'):
                raise ValueError('invalid event')
            if side == 'new' and data['status'] == 'ok':
                output = Path(data.get('output', '')).expanduser()
                if not output.is_file() or output.stat().st_size == 0:
                    raise ValueError('successful draft file required')
            store_event(args.root, side, target, case, at, **data)
            return 0
        except Exception as exc:
            print('746: failed (' + type(exc).__name__ + '); no values logged', file=sys.stderr)
            return 1


if __name__ == '__main__':
    raise SystemExit(main())
