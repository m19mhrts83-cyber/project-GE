#!/usr/bin/env python3
"""711 local-only trial. Reuses the existing Friday pack; never calls its main/apply.

python3 scripts/jarvis_family_journal_trial_711.py --dry-run --sample --end 2030-01-11
Real input requires an explicit local snapshot root; OGD freshness is unverified.
Only stdout metadata and private files under ~/.jarvis_state/711 are produced.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jarvis_family_journal_weekly as journal


def write_private(path: Path, text: str) -> None:
    # Exclusive creation prevents overwriting any existing artifact or symlink.
    with open(path, 'x', encoding='utf-8', opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(text)


def run_trial(*, end: datetime, source: Path | None, sample: bool) -> dict:
    state = Path.home() / '.jarvis_state' / '711'
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    state.chmod(0o700)
    with open(state / 'trial.lock', 'a', opener=lambda p, flags: os.open(p, flags, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_id = datetime.now(journal.JST).strftime('%Y%m%dT%H%M%S') + '-' + uuid4().hex[:12]
        out = state / run_id
        out.mkdir(mode=0o700)
        result = {'agent_id': '711', 'run_id': run_id, 'mode': 'dry-run',
                  'input_kind': 'sample' if sample else 'explicit_local_snapshot',
                  'result': 'failed', 'days_found': 0, 'output_dir': str(out),
                  'source_freshness': 'unverified', 'external_writes': False,
                  'owner_review': 'pending', 'next_node': 'n06'}
        try:
            if sample:
                source = out / 'sample'
                source.mkdir(mode=0o700)
                friday = journal.friday_on_or_before(end)
                for offset in range(7):
                    day = friday - timedelta(days=offset)
                    write_private(source / (day.strftime('%Y-%m-%d') + '.md'),
                                  '## 本日の生ログ\n架空の記録。公園を散歩した。\n')
            if source is None or not source.is_dir():
                raise ValueError('source_unavailable')
            pack = journal.build_pack(7, end, journal_root=source)
            result.update(days_found=pack['days_found'], missing=pack['missing'],
                          period_start=pack['start'], period_end=pack['end'])
            result['result'] = ('success' if pack['days_found'] == 7 else
                                'partial' if pack['days_found'] else 'failed')
            result['reason'] = 'unreviewed_pack' if pack['days_found'] else 'no_material'
            if not pack['days_found']:
                result['next_node'] = 'n02'
            write_private(out / 'materials.md', pack['markdown'])
            write_private(out / 'pack.json', json.dumps(pack, ensure_ascii=False, indent=2) + '\n')
        except (OSError, ValueError):
            # Exception strings can contain private source paths or source contents.
            result['reason'] = 'source_read_failed'
            result['next_node'] = 'n02'
        label = {'success': '成功', 'partial': '部分成功', 'failed': '失敗'}[result['result']]
        write_private(out / 'report.txt',
                      f'【報告】711 Journal材料・試運転\n結果: {label}（人の確認は未了）\n'
                      f'run_id: {run_id}\n取得: {result["days_found"]}/7日\n'
                      '次: 材料と構成を非公開経路で確認。外部投稿なし。\n')
        write_private(out / 'run.json', json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run', action='store_true', required=True)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--sample', action='store_true')
    group.add_argument('--journal-root', type=Path, help='Explicit local snapshot; no automatic OGD Pull')
    ap.add_argument('--end', type=lambda s: datetime.strptime(s, '%Y-%m-%d').replace(tzinfo=journal.JST),
                    default=journal.now_jst())
    args = ap.parse_args(argv)
    try:
        result = run_trial(end=args.end, source=args.journal_root, sample=args.sample)
    except BlockingIOError:
        print(json.dumps({'agent_id': '711', 'result': 'failed', 'reason': 'already_running'}))
        return 2
    except OSError:
        print(json.dumps({'agent_id': '711', 'result': 'failed', 'reason': 'artifact_write_failed'}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result['result'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())
