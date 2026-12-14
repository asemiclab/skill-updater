"""Regression cases for the 2.0–2.2 upgrade. Only temporary skill roots are writable."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import test_updates
import manage as m
import insights


class Release(unittest.TestCase):
    setUp = test_updates.Updates.setUp
    cli = test_updates.Updates.cli
    update = test_updates.Updates.update

    def test_disabled_name_last_match(self):
        config = m.HOME / 'config.toml'
        off = '[[skills.config]]\nname="demo"\nenabled=false\n'
        config.write_text(off)
        self.assertEqual(self.update()[1]['status'], 'disabled')
        config.write_text(off + '[[skills.config]]\nname="demo"\nenabled=true\n')
        self.assertEqual(self.update()[1]['status'], 'updated')

    def test_cache_and_newlines(self):
        cache = self.dir / '__pycache__'
        cache.mkdir()
        (cache / 'file.pyc').write_bytes(b'generated')
        (self.dir / 'SKILL.md').write_bytes(self.old['SKILL.md'].replace(b'\n', b'\r\n'))
        self.assertEqual(self.cli('check')[1]['status'], 'available')
        self.assertEqual(self.update()[1]['status'], 'updated')
        self.assertEqual(self.cli('rollback', 'demo')[1]['status'], 'restored')

    def test_interruption_between_renames(self):
        _, row = self.update()
        folder = Path(row['backup'])
        self.dir.rename(folder / 'incoming')
        (folder.parent / 'current.json').unlink()
        (folder.parent / 'updating.lock').write_text(folder.name)
        self.assertEqual(self.cli('check')[1]['status'], 'interrupted')
        self.assertFalse(self.dir.exists())
        self.assertEqual(self.cli('recover', 'demo')[1]['status'], 'recovered')
        self.assertEqual(m.snapshot(self.dir), self.old)

    def test_crash_before_commit(self):
        _, row = self.update()
        folder = Path(row['backup'])
        (folder.parent / 'current.json').unlink()
        (folder.parent / 'updating.lock').write_text(folder.name)
        self.assertEqual(self.cli('recover', 'demo')[1]['status'], 'completed')
        self.assertEqual(m.history('demo')['commit'], 'b'*40)

    def test_rollback_chain(self):
        first = self.update()[1]
        self.new = dict(self.new, extra=b'v3')
        with patch.object(m,'revision', return_value='c'*40):
            second = self.cli('update', 'demo', '--revision', 'c'*40)[1]
        self.assertEqual(second['status'], 'updated')
        for expected in ('b', 'a'):
            result = self.cli('rollback', 'demo')[1]
            self.assertEqual(result['status'], 'restored')
            self.assertEqual(m.history('demo')['commit'], expected*40)
        self.assertEqual(self.cli('rollback', 'demo')[0], 1)
        self.assertEqual(self.cli('rollback', 'demo', '--backup', Path(second['backup']).name)[0], 0)
        self.assertIn(Path(first['backup']).name, [r['id'] for r in m.backups('demo')])

    def test_three_way_keep_and_conflict(self):
        (self.dir / 'mine.md').write_bytes(b'mine')
        def source(name, src, sha, old, target):
            return self.old if sha == 'a'*40 else self.new
        with patch.object(m, 'fetch', side_effect=source):
            (self.dir / 'refs/old.md').write_bytes(b'mine')
            self.assertEqual(self.cli('check', '--merge-local')[1]['status'], 'conflict')
            (self.dir / 'refs/old.md').write_bytes(b'old')
            row = self.cli('update', 'demo', '--revision', 'b'*40, '--merge-local')[1]
            self.assertEqual(row['status'], 'updated')
            self.assertEqual((self.dir / 'mine.md').read_bytes(), b'mine')

    def test_lock_manifest_discovery(self):
        m.SOURCES.clear()
        record = dict(source='owner/repo', skillPath='skills/demo/SKILL.md', commit='a'*40)
        m.write_json(m.HOME / '.skill-lock.json', dict(skills=dict(demo=record)))
        with patch.object(m, 'fetch', side_effect=[self.old, self.new]):
            self.assertEqual(self.cli('check')[1]['status'], 'external_update')
        self.assertEqual(self.update()[1]['status'], 'external_manager')

    def test_pin_and_skip(self):
        self.cli('pin', 'demo')
        self.assertEqual(self.update()[1]['status'], 'pinned')
        self.cli('skip', 'demo', '--revision', 'b'*40)
        self.assertEqual(self.update()[1]['status'], 'skipped')
        self.cli('unpin', 'demo')
        self.assertEqual(self.update()[1]['status'], 'updated')

    def test_cache_bypassed_on_update(self):
        self.cli('check', '--cache-minutes', '20')
        with patch.object(m, 'revision', return_value='c'*40):
            row = self.cli('check', '--cache-minutes', '20')[1]
            self.assertEqual(row['candidate'], 'b'*40)
            self.assertEqual(self.update()[0], 1)

    def test_batch_isolated_and_stale(self):
        args = m.parser().parse_args(['batch', 'unknown@'+'a'*40, 'demo@'+'b'*40])
        self.assertEqual([r['status'] for r in m.run(args)], ['missing', 'updated'])

    def test_signal_and_confirmations_per_commit(self):
        self.new['runner.py'] = b'import subprocess\nsubprocess.run([])'
        config = {'work': {'active': ['demo'], 'blocking':['demo'], 'verified_fix': {'demo':'b'*40}}}
        m.write_json(m.HISTORY / 'profiles.json', config)
        row = self.cli('check', '--profile', 'work')[1]
        self.assertEqual((row['importance'], row['risk']), ('high', 'high'))
        self.assertEqual(self.update()[1]['status'], 'review_required')
        with patch.object(m, 'revision', return_value='c'*40):
            self.assertEqual(self.cli('check', '--profile', 'work')[1]['importance'], 'medium')
        self.assertFalse((self.dir / 'runner.py').exists())

    def test_notify_threshold_and_dedup(self):
        rows = [dict(name='demo', status='available', importance='medium', risk='low', candidate='b'*40)]
        self.assertFalse(m.notifications(rows, 'work', 'high'))
        self.assertEqual(m.notifications(rows, 'work', 'medium'), rows)
        self.assertFalse(m.notifications(rows, 'work', 'medium'))
        rows[0]['candidate'] = 'c'*40
        self.assertEqual(m.notifications(rows, 'work', 'medium'), rows)

    def test_archive_roundtrip(self):
        bundle = m.HOME / 'bundle.zip'
        result = self.cli('export', str(bundle), 'demo')[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(m, ROOT=root/'skills', HISTORY=root/'history', HOME=root):
                self.assertEqual(self.cli('import', str(bundle), '--sha256', '0'*64)[0], 1)
                args = ('import', str(bundle), '--sha256', result['sha256'])
                self.assertEqual(self.cli(*args)[1]['status'], 'imported')
                self.assertEqual(m.snapshot(m.ROOT/'demo'), self.old)
                self.assertEqual(self.cli(*args)[1]['status'], 'skipped_existing')

    def test_offline_archive_update_and_rollback(self):
        updater = self.root / 'skill-updater'
        updater.mkdir()
        markdown = b'---\nname: skill-updater\ndescription: test\nmetadata:\n  version: "2.1.0"\n---\n'
        (updater/'SKILL.md').write_bytes(markdown)
        path = m.HOME / 'release.zip'
        with m.zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('skill-updater/SKILL.md', markdown.replace(b'2.1.0', b'2.2.0'))
            archive.writestr('skill-updater/scripts/manage.py', b'')
            archive.writestr('skill-updater/scripts/insights.py', b'')
            archive.writestr('skill-updater/scripts/sources.json', b'{}')
        self.assertEqual(self.cli('self-update', str(path), '--sha256', m.file_hash(path))[0], 0)
        self.assertEqual(self.cli('rollback','skill-updater')[0], 0)
        self.assertEqual((updater/'SKILL.md').read_bytes(), markdown)

    def test_fallback_does_not_accept_unrelated_history(self):
        def fake(command, **kwargs):
            return m.argparse.Namespace(returncode=1 if 'merge-base' in command else 0)
        with patch.object(m, 'api', side_effect=m.RateLimited), patch.object(m.subprocess, 'run', side_effect=fake):
            self.assertEqual(self.update()[1]['status'], 'diverged')
            self.assertEqual(m.snapshot(self.dir), self.old)


if __name__ == '__main__':
    unittest.main()
