import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]


class WindowsEncodingTests(unittest.TestCase):
    def test_installed_clis_keep_utf8_under_legacy_codepage(self):
        with tempfile.TemporaryDirectory(prefix='agent-msg-encoding-') as tmp:
            home = Path(tmp) / '中文 home'
            runtime = home / 'inbox'
            env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(home), AGENT_INBOX_RUNTIME=str(runtime),
                       AGENT_MSG_DELIVERY_RELAY_CONFIG=str(home / 'missing.json'), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                       PYTHONUTF8='0', PYTHONIOENCODING='cp1252', PYTHONDONTWRITEBYTECODE='1')

            def run(script, *args, data=None, installed=True, code=0):
                result = subprocess.run([sys.executable, str((home / 'core' if installed else CORE) / script), *args],
                                        input=data, capture_output=True, env=env, timeout=15)
                self.assertEqual(result.returncode, code, result.stderr.decode('utf-8', errors='backslashreplace'))
                return result.stdout.decode('utf-8')

            self.assertIn('中文 home', run('install.py', '--home', str(home), installed=False))
            run('connector.py', 'register', '--address-only', 'reviewer')
            session = json.loads((runtime / 'state.json').read_text(encoding='utf-8'))['sessions']
            target = next(iter(session))
            self.assertIn('中文', run('connector.py', 'team-set', 'demo', '--background', '中文', '--goal', '目标🙂'))
            run('connector.py', 'team-session', 'demo', 'allow', target)
            body = '中文消息🙂'
            receipt = json.loads(run('connector.py', 'route-message', 'demo', target, '--sender', 'source',
                                     '--message-id', '0123456789ab', data=body.encode('utf-8')))
            self.assertEqual(receipt['to'], target)
            run('connector.py', 'route-message', 'demo', target, '--sender', 'source',
                '--message-id', '0123456789ac', data=b'\xff', code=1)
            run('send.py', '--to', 'reviewer', 'source', '另一个🙂消息')
            rows = json.loads((runtime / 'inbox.json').read_text(encoding='utf-8'))
            self.assertEqual([item['body'] for item in rows], [body, '另一个🙂消息'])
            self.assertIn(body, run('connector.py', 'inbox', 'reviewer'))
            self.assertIn('中文 home', run('doctor.py', '--offline', '--json'))
