#!/usr/bin/env python3
"""Install only four new item746 launchd labels. Default: render plists; --install to enable."""
import argparse
import os
import plistlib
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PREFIX = 'com.matsunoma.jarvis.item746'


def plans():
    return {
        'weather': ([str(REPO / 'launchd/item746_shadow_runner.sh'), 'weather'], [dict(Hour=6, Minute=0)]),
        'rakumachi': ([str(REPO / 'launchd/item746_shadow_runner.sh'), 'rakumachi'],
                      [dict(Weekday=d, Hour=h, Minute=31) for d in range(1, 6) for h in (9, 11, 13, 15, 17)]),
        'ledger': ([str(REPO / 'launchd/item746_shadow_runner.sh'), 'ledger'], [dict(Hour=22, Minute=0)]),
        'watch': ([str(REPO / 'launchd/item746_watch_runner.sh')], [dict(Hour=h, Minute=45) for h in range(6, 24)]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--output', type=Path, default=Path.home() / '.jarvis_state/item746/plists')
    args = parser.parse_args()
    log = Path.home() / 'Library/Logs/jarvis_item746'
    log.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for suffix, (argv, schedule) in plans().items():
        label = PREFIX + '.' + suffix
        # /bin/bash avoids executable bit mutation in this installer.
        data = dict(Label=label, ProgramArguments=['/bin/bash'] + argv, StartCalendarInterval=schedule,
                    StandardOutPath=str(log / (suffix + '.out.log')), StandardErrorPath=str(log / (suffix + '.err.log')))
        out = args.output / (label + '.plist')
        out.write_bytes(plistlib.dumps(data))
        out.chmod(0o600)
        if args.install:
            installed = Path.home() / 'Library/LaunchAgents' / out.name
            if installed.exists():
                raise SystemExit('item746 label already exists; inspect before replacing')
            installed.write_bytes(out.read_bytes())
            installed.chmod(0o600)
            subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(installed)], check=True)
    print('746: four plists ' + ('installed' if args.install else 'rendered (not enabled)'))


if __name__ == '__main__':
    main()
