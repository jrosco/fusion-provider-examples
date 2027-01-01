"""Run from the examples checkout with FUSION_BIN pointing at the reviewed CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
PROVIDER = ROOT/'providers/python/file.py'
CONFIG = ROOT/'configs/python/config.py'


class Example(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(PATH='/usr/bin:/bin', HOME=tmp.name, FUSION_DEMO_DIR=tmp.name)
        self.bin = shutil.which(os.environ.get('FUSION_BIN', 'fusion'))
        self.assertTrue(self.bin, 'Set FUSION_BIN to the Fusion executable')
        self.bin = Path(self.bin).resolve()

    def invoke(self, *args):
        return sp.check_output(args, cwd=self.root, env=self.env, timeout=8, text=True)

    def cli(self, *args):
        return self.invoke(self.bin,*args)

    def test_lifecycle(self):
        self.cli('config','validate',CONFIG)
        self.cli('plugin','test',PROVIDER)
        self.cli('plugin','install','example/file',PROVIDER)
        schema = json.loads(self.cli('plugin','schema','example/file'))
        self.assertEqual(schema,json.loads((ROOT/'schemas/file.schema.json').read_text()))
        Draft202012Validator.check_schema(schema)
        resource = json.loads(self.invoke(CONFIG))[0]['resources'][0]
        Draft202012Validator(schema).validate(json.loads(resource['config']))
        path = self.root/'hello.txt'
        self.assertEqual(json.loads(self.cli('plan','dev',CONFIG,'--json'))['summary']['create'],1)
        self.assertFalse(path.exists())
        self.cli('apply','dev',CONFIG,'--auto-apply')
        self.assertEqual(path.read_text(),'hello from Fusion')
        self.assertFalse(json.loads(self.cli('plan','dev',CONFIG,'--json'))['operations'])
        path.write_text('drift')
        self.assertIn('hello.txt', self.cli('plan','dev',CONFIG))
        self.cli('apply','dev',CONFIG,'--auto-apply')
        self.assertEqual(path.read_text(),'hello from Fusion')
        self.cli('destroy','dev','--auto-apply')
        self.assertFalse(path.exists())

    def test_invalid(self):
        for args in [('metadata','{"protocols":[1]}'), ('read','{}'), ('v2','plan','{'),
                     ('v2','apply','{"File":{"name":"../escape","content":"bad"}}')]:
            self.assertFalse(json.loads(self.invoke(PROVIDER,*args))['ok'])
        self.assertFalse(list(self.root.iterdir()))


unittest.main()
