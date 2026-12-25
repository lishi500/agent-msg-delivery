import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'hosts/opencode'))
spec=importlib.util.spec_from_file_location('opencode_gui_installer',ROOT/'hosts/opencode/install_gui.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
sys.path.insert(0,str(ROOT/'core'))
from inbox_store import Store


class GuiInstallTest(unittest.TestCase):
    def test_preserves_other_config_and_original_mailbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); path=root/'opencode.json';runtime=root/'inbox';plugin=root/'gui'
            (plugin/'dist').mkdir(parents=True);(plugin/'dist/gui-experimental.cjs').write_text('fixture')
            store=Store(runtime);mid='pull-opencode-'+'a'*32;store.register_pull('opencode','opencode',mid)
            old={'plugins':['another-plugin'],'mcp':{'servers':{'existing':{'type':'remote','url':'https://example.test'}}},'other':True}
            path.write_text(json.dumps(old));raw=path.read_bytes();state=store.state.read_bytes()
            with patch.object(installer,'PLUGIN',plugin):
                entry=installer.configure(path,runtime)
                self.assertEqual(path.read_bytes(),raw)
                installer.configure(path,runtime,apply=True)
                actual=json.loads(path.read_text());self.assertEqual(actual['plugins'],['another-plugin',entry])
                self.assertEqual(actual['mcp'],old['mcp']);self.assertTrue(actual['other'])
                self.assertEqual(entry['options']['mailboxId'],mid);before=path.read_bytes()
                installer.configure(path,runtime,apply=True);self.assertEqual(before,path.read_bytes())
            self.assertEqual(store.state.read_bytes(),state)

    def test_apply_report_does_not_fail_after_committing_under_legacy_codepage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / '中文'
            root.mkdir()
            runtime = root / 'inbox'
            Store(runtime).register_pull('opencode', 'opencode', 'pull-opencode-'+'c'*32)
            config = root / 'opencode.json'
            result = subprocess.run([sys.executable, str(ROOT / 'hosts/opencode/install_gui.py'),
                                     '--runtime', str(runtime), '--config', str(config), '--apply'],
                                    env={**os.environ, 'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252', 'PYTHONDONTWRITEBYTECODE': '1'},
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='backslashreplace'))
            self.assertIn('中文', result.stdout.decode('utf-8'))
            self.assertIn('Settings → Extensions', result.stdout.decode('utf-8'))
            self.assertEqual(json.loads(config.read_text(encoding='utf-8'))['plugins'][0]['options']['runtime'], str(runtime))

    def test_refuses_to_enable_disabled_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();path=root/'opencode.json';runtime=root/'inbox';plugin=root/'gui'
            (plugin/'dist').mkdir(parents=True);(plugin/'dist/gui-experimental.cjs').write_text('fixture')
            Store(runtime).register_pull('opencode','opencode','pull-opencode-'+'b'*32)
            path.write_text('{"plugins":["-agent-msg-opencode-inbox"]}');before=path.read_bytes()
            with patch.object(installer,'PLUGIN',plugin),self.assertRaisesRegex(ValueError,'disabled'):
                installer.configure(path,runtime,apply=True)
            self.assertEqual(before,path.read_bytes())
