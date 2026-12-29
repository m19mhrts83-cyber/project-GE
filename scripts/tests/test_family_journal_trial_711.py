"""Fictional fixtures; external calls are forbidden in the trial."""
import contextlib
import fcntl
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_family_journal_trial_711 as trial


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        p = patch.object(Path, 'home', return_value=self.home)
        p.start()
        self.addCleanup(p.stop)
        for target in ['_req', 'pull_journal', 'save_state', 'upsert_week_page']:
            p = patch.object(trial.journal, target, side_effect=AssertionError('external side effect'))
            p.start()
            self.addCleanup(p.stop)
        self.end = datetime(2030, 1, 13, tzinfo=trial.journal.JST)

    def run_trial(self, source=None, sample=False):
        return trial.run_trial(end=self.end, source=source, sample=sample)

    def test_sample_success_private_artifacts_and_no_source_stdout(self):
        result = self.run_trial(sample=True)
        self.assertEqual(result['result'], 'success')
        self.assertEqual(result['period_start'], '2030-01-05')
        self.assertEqual(result['period_end'], '2030-01-11')
        out = Path(result['output_dir'])
        self.assertEqual(out.stat().st_mode & 0o777, 0o700)
        for f in out.iterdir():
            if f.is_file():
                self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        self.assertFalse(json.loads((out / 'run.json').read_text())['external_writes'])
        self.assertNotIn('公園', (out / 'report.txt').read_text())
        self.assertNotEqual(result['run_id'], self.run_trial(sample=True)['run_id'])

    def test_partial_preserves_source_and_empty_is_failed(self):
        source = self.home / 'snapshot'
        source.mkdir()
        p = source / '2030-01-11.md'
        body = '## 本日の生ログ\n架空の散歩記録。\n'
        p.write_text(body)
        result = self.run_trial(source)
        self.assertEqual(result['result'], 'partial')
        self.assertEqual(len(result['missing']), 6)
        self.assertEqual(p.read_text(), body)
        self.assertEqual(list(source.iterdir()), [p])
        empty = self.home / 'empty'
        empty.mkdir()
        (empty / '2030-01-11.md').write_text('   \n')
        self.assertEqual(self.run_trial(empty)['result'], 'failed')

    def test_missing_and_unreadable_sources_record_failure_without_error_values(self):
        result = self.run_trial(self.home / 'private-source')
        self.assertEqual(result['reason'], 'source_read_failed')
        self.assertNotIn('private-source', json.dumps(result))
        with patch.object(trial.journal, 'build_pack', side_effect=OSError('private payload')):
            result = self.run_trial(self.home)
        self.assertEqual(result['result'], 'failed')
        self.assertNotIn('private payload', json.dumps(result))

    def test_lock_blocks_second_run(self):
        state = self.home / '.jarvis_state' / '711'
        state.mkdir(parents=True)
        with (state / 'trial.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.run_trial(sample=True)

    def test_cli_rejects_apply_and_requires_explicit_source(self):
        for args in [[], ['--dry-run'], ['--dry-run', '--sample', '--apply']]:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trial.main(args)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(trial.main(['--dry-run', '--sample', '--end', '2030-01-11']), 0)
        self.assertNotIn('公園', out.getvalue())
        self.assertEqual(json.loads(out.getvalue())['result'], 'success')

    def test_legacy_default_path_contract(self):
        source = self.home / 'vault' / 'journal'
        source.mkdir(parents=True)
        (source / '2030-01-11.md').write_text('架空の記録')
        with patch.object(trial.journal, 'JOURNAL_ROOT', source):
            pack = trial.journal.build_pack(7, self.end)
        self.assertEqual(pack['day_rows'][0]['path'], 'vault/journal/2030-01-11.md')
