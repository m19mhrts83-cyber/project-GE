"""885: called by the existing morning/night procedure, never a new schedule.

Only records whose current owner choice is digest are eligible. Draft/inspect is the
default; --send sends once and records the outcome in existing quiet_reports.
"""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import jarvis_quiet_report as quiet
from jarvis_notification_policy import preference


def pending(rows: list[dict], choices: dict[str, str], now: datetime) -> list[dict]:
    sent = set()
    for r in rows:
        if r.get('source') in ('notification_digest.sent', 'notification_digest.unknown'):
            try:
                sent.update(json.loads(r['text']))
            except (KeyError, TypeError, ValueError):
                pass
        elif r.get('source') == 'notification_digest.failed':
            try:
                sent.difference_update(json.loads(r['text']))
            except (KeyError, TypeError, ValueError):
                pass
    selected = {}
    for r in rows:
        parts = str(r.get('source', '')).split(':')
        if len(parts) != 4 or parts[0] != 'notification' or parts[3] != 'digest':
            continue
        key = ':'.join(parts[1:3])
        if choices.get(key) != 'digest':
            continue
        try:
            at = datetime.fromisoformat(r['at'])
            if not now - timedelta(days=1) <= at <= now:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        event = hashlib.sha256((r['at'] + ':' + r['source'] + ':' + r['text']).encode()).hexdigest()
        if event not in sent:
            selected[event] = {**r, 'event': event, 'key': key}
    return list(selected.values())


def run() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--send', action='store_true')
    args = ap.parse_args()
    if not quiet.path().exists():
        return 0
    rows = [json.loads(l) for l in quiet.path().read_text(encoding='utf-8').splitlines() if l.strip()]
    keys = {':'.join(str(r.get('source', '')).split(':')[1:3]) for r in rows if str(r.get('source', '')).startswith('notification:')}
    choices = {k: preference(*k.split(':')) for k in keys if len(k.split(':')) == 2}
    selected = pending(rows, choices, datetime.now(timezone.utc))
    if not args.send:
        print(json.dumps({'pending': len(selected), 'sources': sorted({r['key'] for r in selected})}))
        return 0
    # Each source/category is checked again by the common sender in digest-run mode.
    for key in sorted({r['key'] for r in selected}):
        group = [r for r in selected if r['key'] == key]
        source, kind = key.split(':')
        text = '\n\n'.join(r['text'] for r in group)
        refs = json.dumps([r['event'] for r in group])
        # Durable claim before sending. A crash/ambiguous result is never retried automatically.
        if not quiet.record('notification_digest.unknown', refs):
            return 1
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / 'receipt.json'
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('jarvis_slack_webhook_post.py')),
                '--channel', 'report', '--agent', source, '--notification-source', source, '--notification-kind', kind,
                '--notification-digest-run', '--receipt-file', str(receipt), '--text', text], capture_output=True, text=True)
            status = json.loads(receipt.read_text()).get('status') if receipt.exists() else 'failed'
        if status in ('sent', 'unknown'):
            quiet.record('notification_digest.' + status, refs)
        else:
            quiet.record('notification_digest.failed', refs)
        if result.returncode or status != 'sent':
            print('まとめ未送信または結果不明（本文は出力しません）', file=sys.stderr)
            return result.returncode or 1
    return 0


def main() -> int:
    quiet.path().parent.mkdir(parents=True, exist_ok=True)
    with quiet.path().with_suffix('.digest.lock').open('a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        return run()


if __name__ == '__main__':
    raise SystemExit(main())
