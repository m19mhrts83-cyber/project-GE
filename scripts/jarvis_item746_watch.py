#!/usr/bin/env python3
"""746 independent GHA watch: only public, non-sensitive heartbeat metadata."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))


def healthy_run(runs, now):
    dispatches = sorted((r for r in runs if r.get('event') == 'workflow_dispatch'),
                        key=lambda r: r['createdAt'], reverse=True)
    if not dispatches:
        return False
    run = dispatches[0]
    if run.get('conclusion') != 'success' or run.get('displayTitle') != 'item746 heartbeat ok':
        return False
    at = datetime.fromisoformat(run['createdAt'].replace('Z', '+00:00'))
    return (timedelta(0) <= now - at <= timedelta(minutes=100)
            and at.astimezone(JST).date() == now.astimezone(JST).date())



def main():
    now = datetime.now(JST)
    if not '2027-01-05' <= now.date().isoformat() <= '2027-01-18':
        print('746: outside shadow period')
        return 0
    try:
        result = subprocess.run(['gh', 'run', 'list', '--repo', 'm19mhrts83-cyber/project-GE',
                                 '--workflow', 'item746-shadow-watch.yml', '--limit', '100',
                                 '--json', 'event,conclusion,displayTitle,createdAt'],
                                capture_output=True, text=True, check=True, timeout=45)
        ok = healthy_run(json.loads(result.stdout), now)
    except Exception:
        ok = False
    print('746: heartbeat verified' if ok else '::error::746 heartbeat missing, stale, or failed; inspect private Mac evidence')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
