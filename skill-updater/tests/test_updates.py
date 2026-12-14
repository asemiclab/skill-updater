from pathlib import Path
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import manage as m

class Sources(unittest.TestCase):
    def test_windows_newlines_and_changed_auxiliary_file(self):
        skill = b'---\nname: demo\ndescription: Check demo.\n---\n'
        current = {'SKILL.md': skill.replace(b'\n', b'\r\n'), 'notes.txt': b'old'}
        tree = [dict(type='blob', mode='100644', path='pkg/'+p, size=len(b), sha=m.blob(b))
                for p,b in [('SKILL.md',skill),('notes.txt',b'new')]]
        src = dict(repo='owner/repo',path='pkg')
        with patch.object(m,'tree',return_value=tree), patch.object(m,'get',return_value=b'new') as read:
            result = m.fetch('demo',src,'a'*40,current,Path('demo'))
            self.assertEqual(read.call_count,1)
            self.assertEqual(result,dict(current,**{'notes.txt':b'new'}))
        with patch.object(m,'tree',return_value=tree), patch.object(m,'get',return_value=b'wrong'):
            with self.assertRaisesRegex(ValueError,'Blob mismatch'):
                m.fetch('demo',src,'a'*40,current,Path('demo'))

    def test_missing_empty_file_is_downloaded_and_validated(self):
        skill=b'---\nname: demo\ndescription: Check demo.\n---\n'
        tree=[dict(type='blob',mode='100644',path='pkg/'+p,size=len(b),sha=m.blob(b))
              for p,b in [('SKILL.md',skill),('empty.txt',b'')]]
        with patch.object(m,'tree',return_value=tree), patch.object(m,'get',return_value=b'') as read:
            result=m.fetch('demo',dict(repo='owner/repo',path='pkg'),'a'*40,{'SKILL.md':skill},Path('demo'))
            self.assertEqual(read.call_count,1)
            self.assertIn('empty.txt',result)


class Updates(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home=Path(self.temp.name)
        self.root=home/'skills'
        self.agents=home/'other'
        self.agents.mkdir()
        self.dir=self.root/'demo'
        self.dir.mkdir(parents=True)
        self.old={'SKILL.md':b'---\nname: demo\ndescription: Check demo.\n---\n# Demo\n','refs/old.md':b'old'}
        self.new={'SKILL.md':self.old['SKILL.md'],'refs/new.md':b'new'}
        for p,b in self.old.items():
            f=self.dir/p
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b)
        src=dict(repo='owner/repo',path='skills/demo',commit='a'*40,digest=m.digest(self.old))
        ctx=patch.multiple(m,HOME=home,ROOT=self.root,HISTORY=home/'history',AGENTS=self.agents,
                           SOURCES={'demo':src})
        ctx.start()
        self.addCleanup(ctx.stop)
        for k,v in [('revision',lambda *a:'b'*40),('fetch',lambda *a:self.new),('api',lambda *a:{'status':'ahead'})]:
            q=patch.object(m,k,v); q.start(); self.addCleanup(q.stop)

    def cli(self,*args):
        buf=io.StringIO()
        with patch.object(sys,'argv',['manager',*args]),contextlib.redirect_stdout(buf):
            code=m.main()
        return code,json.loads(buf.getvalue())

    def update(self):
        return self.cli('update','demo','--revision','b'*40)

    def test_check_full_tree_without_writes(self):
        code,r=self.cli('check','demo')
        self.assertEqual((code,r['status'],r['removed'],r['changed']),(0,'available',['refs/old.md'],['refs/new.md']))
        self.assertFalse(m.HISTORY.exists())
        self.assertEqual(m.snapshot(self.dir),self.old)

    def test_install_backup_rollback(self):
        code,r=self.update()
        self.assertEqual((code,r['status']),(0,'updated'))
        backup=Path(r['backup'])
        self.assertEqual(m.snapshot(backup/'before'),self.old)
        self.assertEqual(m.snapshot(self.dir),self.new)
        code,r=self.cli('rollback','demo','--backup',backup.name)
        self.assertEqual((code,r['status']),(0,'restored'))
        self.assertEqual(m.snapshot(self.dir),self.old)
        self.assertEqual(m.snapshot(Path(r['backup'])/'before'),self.new)

    def test_stale_review_local_edits_and_outage(self):
        self.assertEqual(self.cli('update','demo','--revision','c'*40)[0],1)
        with patch.object(m,'revision',side_effect=OSError('offline')):
            self.assertEqual(self.cli('check')[1]['status'],'error')
        (self.dir/'mine.txt').write_text('keep')
        self.assertEqual(self.update()[1]['status'],'local_changes')
        self.assertFalse(m.HISTORY.exists())
        self.assertTrue((self.dir/'mine.txt').is_file())

    def test_failure_after_swap_restores_original(self):
        original=m.snapshot
        def fail_final(path):
            result=original(path)
            if path==self.dir and result==self.new:
                raise ValueError('simulated verification failure')
            return result
        with patch.object(m,'snapshot',side_effect=fail_final):
            self.assertEqual(self.update()[1]['status'],'error')
        self.assertEqual(m.snapshot(self.dir), self.old)
        self.assertIsNone(m.history('demo'))
        self.assertFalse((m.HISTORY/'demo'/'updating.lock').exists())

    def test_rollback_protects_later_edits_and_bad_backup(self):
        _,r=self.update()
        ident=Path(r['backup']).name
        (self.dir/'private.md').write_text('keep')
        self.assertEqual(self.cli('rollback','demo','--backup',ident)[1]['status'],'local_changes')
        (self.dir/'private.md').unlink()
        (Path(r['backup'])/'before'/'SKILL.md').write_text('damaged')
        self.assertEqual(self.cli('rollback','demo','--backup',ident)[1]['status'],'error')
        self.assertEqual(m.snapshot(self.dir),self.new)

    def test_external_manager_disabled_and_duplicates(self):
        (m.HOME/'config.toml').write_text('[[skills.config]]\npath = '+json.dumps(str(self.dir/'SKILL.md'))+'\nenabled = false\n')
        self.assertEqual(self.update()[1]['status'],'disabled')
        (m.HOME/'config.toml').unlink()
        self.dir.rename(self.agents/'demo')
        self.assertEqual(self.cli('check')[1]['status'],'external_update')
        self.assertEqual(self.update()[1]['status'],'external_manager')
        self.dir.mkdir();(self.dir/'SKILL.md').write_bytes(self.old['SKILL.md'])
        self.assertEqual(self.update()[1]['status'],'duplicate')

    def test_no_write_on_diverged_or_unknown(self):
        with patch.object(m,'api',return_value={'status':'diverged'}):
            self.assertEqual(self.update()[1]['status'],'diverged')
        self.dir.rename(self.root/'new-skill')
        self.assertEqual(self.cli('check','new-skill')[1]['status'],'untracked')
        self.assertFalse(m.HISTORY.exists())

    def test_path_safety(self):
        for s in ('../q','/abs','a/b.','CON.txt','a:x','a\\b','test/.git/config','../'):
            with self.assertRaises(ValueError): m.safe_path(s)


if __name__=='__main__':
    unittest.main()
