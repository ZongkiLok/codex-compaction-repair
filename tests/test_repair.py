from unittest.mock import patch
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/codex-provider-repair/scripts'))
from diagnose import inspect_thread
from repair_inline_history import repair, inline_history


class TestRepair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tid = str(uuid.uuid4())
        self.file = self.root/'sessions'/('rollout-'+self.tid+'.jsonl')
        self.file.parent.mkdir()
        self.raw = self.line('session_meta', id=self.tid, model_provider='custom')
        self.raw += self.line('response_item', type='custom_tool_call', id='fc_old', call_id='keep', input='private')
        self.raw += self.line('response_item', type='function_call', id='fc_ok', call_id='keep2', arguments='{}')
        self.raw += self.line('event_msg', type='task_complete', error={'message':'403 Forbidden 预扣费额度失败'})
        self.file.write_bytes(self.raw)

    def test_redacted_upstream_error(self):
        error = {'message': 'Upstream encrypted content error (details redacted) (request id: private)',
                 'type': 'invalid_request_error'}
        self.file.write_bytes(self.raw + self.line('event_msg', type='task_complete', error=error))
        report = inspect_thread(self.root, self.tid)
        self.assertEqual(report['last_completion'], 'encrypted_redacted')
        self.assertNotIn('private', json.dumps(report))

    @staticmethod
    def line(kind, **p):
        return (json.dumps(dict(type=kind,payload=p))+'\n').encode()

    def test_scope(self):
        d = inspect_thread(self.root,self.tid)
        self.assertEqual(d['prefix_flags'], {'custom_tool_call':1})
        self.assertEqual(d['last_completion'],'billing')
        self.assertNotIn('private',json.dumps(d))
        self.assertEqual(self.file.read_bytes(),self.raw)

    def test_no_partial_write(self):
        self.file.write_bytes(self.raw+self.line('response_item',type='item_reference',id='item_old'))
        before=self.file.read_bytes()
        with self.assertRaises(ValueError):
            repair(self.root,self.tid,apply=True)
        self.assertEqual(self.file.read_bytes(),before)

    def test_incomplete(self):
        for kind in ('message','function_call','reasoning','custom_tool_call_output'):
            with self.assertRaises(ValueError):
                inline_history(self.line('response_item',type=kind,id='remote'))

    def test_wrong_identity(self):
        self.file.write_bytes(self.line('session_meta',id=str(uuid.uuid4())))
        with self.assertRaises(ValueError):
            repair(self.root,self.tid,apply=True)

    def test_zstd(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest('optional zstandard unavailable')
        z=self.file.with_suffix('.jsonl.zst')
        z.write_bytes(zstandard.ZstdCompressor().compress(self.raw))
        self.assertEqual(inspect_thread(self.root,self.tid)['compressed'],1)
        with self.assertRaises(ValueError):
            repair(self.root,self.tid,apply=True)
        self.assertEqual(self.file.read_bytes(),self.raw)

    def test_holder(self):
        with patch('repair_inline_history.holders',return_value=['busy']):
            with self.assertRaises(RuntimeError):
                repair(self.root,self.tid,apply=True)
        self.assertEqual(self.file.read_bytes(),self.raw)

    def test_changed_during_backup(self):
        def append(root, files, thread):
            self.file.write_bytes(self.raw+b'\n')
            return root
        with patch('repair_inline_history.holders',return_value=[]), patch('repair_inline_history.backup',side_effect=append):
            with self.assertRaises(RuntimeError):
                repair(self.root,self.tid,apply=True)
        self.assertEqual(self.file.read_bytes(),self.raw+b'\n')

    def test_backup(self):
        import hashlib
        d=Path(repair(self.root,self.tid,backup_only=True)['backup_dir'])
        self.assertEqual((d/self.file.name).read_bytes(),self.raw)
        self.assertIn(hashlib.sha256(self.raw).hexdigest(),(d/'SHA256SUMS').read_text())

    def test_stale_index(self):
        import sqlite3
        db=sqlite3.connect(str(self.root/'state_5.sqlite'))
        db.execute('create table threads (id text,rollout_path text)')
        db.execute('insert into threads values (?,?)',(self.tid,str(self.root/'missing.jsonl')))
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            repair(self.root,self.tid,apply=True)
        self.assertEqual(self.file.read_bytes(),self.raw)
