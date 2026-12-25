import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class InstallUpgradeTest(unittest.TestCase):
    def test_repeat_install_keeps_paths_and_inbox_data(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='antigravity-upgrade-') as temp:
            temp = Path(temp).resolve()
            dest = temp / 'plugin'
            runtime = temp / 'custom-inbox'
            runtime.mkdir()
            marker = runtime / 'keep.txt'
            marker.write_text('not changed', encoding='utf-8')
            core = root.parent.parent / 'core'
            command = [sys.executable, str(root / 'install.py'), '--dest', str(dest)]
            subprocess.run(command + ['--store-code', str(core), '--runtime', str(runtime)], check=True, capture_output=True, timeout=10)
            known = dest / 'panel.html'
            known.write_text('old panel', encoding='utf-8')
            subprocess.run(command, check=True, capture_output=True, timeout=10)
            config = json.loads((dest / 'config.json').read_text(encoding='utf-8'))
            self.assertEqual(config, {'storeCode': str(core), 'runtime': str(runtime)})
            self.assertEqual(known.read_bytes(), (root / 'panel.html').read_bytes())
            self.assertEqual(marker.read_text(encoding='utf-8'), 'not changed')
