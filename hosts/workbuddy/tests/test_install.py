import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('workbuddy_installer', HERE / 'install.py')
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class WorkBuddyInstallTest(unittest.TestCase):
    def test_generated_argv_launches_from_unrelated_directory_with_unicode_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            config = root / '项目 with spaces' / '.workbuddy' / 'mcp.json'
            runtime = root / '收件箱 with spaces'
            installer.install(config, runtime)
            entry = json.loads(config.read_bytes())['mcpServers'][installer.KEY]
            request = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                       'params': {'protocolVersion': '2025-11-25'}}
            proc = subprocess.run([entry['command'], *entry['args']], input=json.dumps(request) + '\n',
                                  cwd=root, capture_output=True, encoding='utf-8', timeout=5, check=True)
            self.assertEqual(json.loads(proc.stdout)['result']['serverInfo']['name'], 'agent-msg-workbuddy')
            self.assertEqual(proc.stderr, '')

    def test_ai_profile_reuses_mailbox_without_copying_other_servers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / '.workbuddy' / 'mcp.json'
            target = root / '.workbuddy-ai' / 'mcp.json'
            runtime = root / 'inbox'
            installer.install(original, runtime)
            source = json.loads(original.read_bytes())
            expected = source['mcpServers'][installer.KEY]
            source['mcpServers']['old-only'] = {'command': 'other'}
            original.write_text(json.dumps(source), encoding='utf-8')
            target.parent.mkdir()
            (target.parent / 'mcp-tool-list.json').write_text('{}', encoding='utf-8')
            self.assertEqual(installer.user_profile(root), target.parent)
            target.write_text('{"mcpServers":{"keep":{"command":"keep"}}}', encoding='utf-8')
            installer.install(target, runtime, reuse_from=original)
            self.assertEqual(json.loads(target.read_bytes())['mcpServers'], {
                'keep': {'command': 'keep'}, installer.KEY: expected})
            self.assertEqual(json.loads(original.read_bytes()), source)
            state = json.loads((runtime / 'state.json').read_bytes())
            self.assertEqual(len(state['sessions']), 1)

    def test_preserves_other_servers_and_reuses_mailbox_without_sharing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / '.workbuddy' / 'mcp.json'
            runtime = root / 'inbox'
            config.parent.mkdir()
            existing = {'mcpServers': {'other': {'command': 'other'}}, 'existing': True}
            config.write_text(json.dumps(existing), encoding='utf-8')
            installer.install(config, runtime)
            before = config.read_bytes()
            result = json.loads(before)
            entry = result['mcpServers'][installer.KEY]
            mailbox = entry['args'][-1]
            self.assertTrue(mailbox.startswith('pull-workbuddy-'))
            self.assertEqual(result['mcpServers']['other'], existing['mcpServers']['other'])
            self.assertTrue(result['existing'])
            self.assertEqual(entry['command'], sys.executable)
            state = json.loads((runtime / 'state.json').read_text(encoding='utf-8'))
            self.assertNotIn('frontDesk', state)
            session = state['sessions'][mailbox]
            self.assertFalse(session['shared'])
            self.assertEqual(session['sharedIn'], [])
            self.assertEqual(session['host'], 'workbuddy')
            installer.install(config, runtime)
            self.assertEqual(before, config.read_bytes())
            with self.assertRaisesRegex(ValueError, 'another command or inbox'):
                installer.install(config, root / 'different-inbox')
            self.assertFalse((root / 'different-inbox').exists())

    def test_refuses_conflicting_registration_before_state_change(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'mcp.json'
            path.write_text(json.dumps({'mcpServers': {installer.KEY: {'command': 'other'}}}), encoding='utf-8')
            original = path.read_bytes()
            with self.assertRaises(ValueError):
                installer.install(path, root / 'inbox')
            self.assertEqual(original, path.read_bytes())
            self.assertFalse((root / 'inbox').exists())
