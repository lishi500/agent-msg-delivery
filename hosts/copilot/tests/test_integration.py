import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('copilot_install', HERE / 'install.py')
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class CopilotIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.runtime = self.root / 'inbox'
        self.path, self.field = installer.destination(self.root, False)

    def test_documented_destination_shapes(self):
        with patch.dict(os.environ, {'COPILOT_HOME': str(self.root / 'copilot-home')}):
            self.assertEqual(installer.destination(None, False), (self.root / 'copilot-home/mcp-config.json', 'mcpServers'))
        self.assertEqual((self.path, self.field), (self.root / '.mcp.json', 'mcpServers'))
        self.assertEqual(installer.destination(self.root, True), (self.root / '.vscode/mcp.json', 'servers'))
        with self.assertRaises(ValueError):
            installer.destination(None, True)

    def test_preview_writes_nothing_and_apply_preserves_existing_entries(self):
        old = {'mcpServers': {'other': {'type': 'stdio', 'command': 'other'}}, 'extra': True}
        self.path.write_text(json.dumps(old), encoding='utf-8')
        raw = self.path.read_bytes()
        plan = installer.configure(self.path, self.field, self.runtime)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(self.runtime.exists())
        self.assertEqual(plan[self.field][installer.KEY]['tools'], installer.TOOLS)
        self.assertEqual(installer.configure(self.path, self.field, self.runtime, apply=True), plan)
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result['mcpServers']['other'], old['mcpServers']['other'])
        self.assertTrue(result['extra'])
        raw = self.path.read_bytes()
        installer.configure(self.path, self.field, self.runtime, apply=True)
        self.assertEqual(self.path.read_bytes(), raw)
        state = json.loads((self.runtime / 'state.json').read_bytes())
        mailbox = plan[self.field][installer.KEY]['args'][-1]
        self.assertEqual(state['sessions'][mailbox]['host'], 'copilot')
        self.assertFalse(state['sessions'][mailbox]['shared'])
        self.assertEqual(state['sessions'][mailbox]['sharedIn'], [])
        self.assertNotIn('frontDesk', state)

    def test_upgrades_only_the_exact_old_allowlist(self):
        native = installer.configure(self.path, self.field, self.runtime)
        entry = native[self.field][installer.KEY]
        old = dict(entry, tools=['agent_msg_list', 'agent_msg_read'])
        other = {'command': 'other'}
        self.path.write_text(json.dumps({self.field: {installer.KEY: old, 'other': other}}), encoding='utf-8')
        before = self.path.read_bytes()
        installer.configure(self.path, self.field, self.runtime)
        self.assertEqual(before, self.path.read_bytes())
        installer.configure(self.path, self.field, self.runtime, apply=True)
        migrated = json.loads(self.path.read_bytes())
        self.assertEqual(migrated[self.field], {installer.KEY: entry, 'other': other})
        self.path.write_text(json.dumps({self.field: {installer.KEY: dict(old, tools=['agent_msg_read'])}}), encoding='utf-8')
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            installer.configure(self.path, self.field, self.runtime, apply=True)
        self.assertEqual(before, self.path.read_bytes())

    def test_refuses_bare_map_conflicting_config_and_symlink(self):
        for original in (b'{"another":{"command":"already configured"}}',
                         b'{"mcpServers":{"agent-msg-inbox":{"command":"unrelated"}}}',
                         b'{"mcpServers":{},"mcpServers":{}}'):
            with self.subTest(original=original):
                self.path.write_bytes(original)
                with self.assertRaises(ValueError):
                    installer.configure(self.path, self.field, self.runtime, apply=True)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertFalse(self.runtime.exists())
        link = self.root / 'link.json'
        link.symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            installer.configure(link, self.field, self.runtime, apply=True)

    def test_generated_command_handshakes_and_reads_only_copilot_mail(self):
        legacy, field = installer.destination(self.root, True)
        entry = installer.configure(legacy, field, self.runtime, apply=True)[field][installer.KEY]
        self.assertNotIn('tools', entry)  # editor-managed format has no Copilot CLI allowlist
        mailbox = entry['args'][-1]
        core = installer.load_core()
        store = core.Store(self.runtime)
        other = 'pull-workbuddy-' + 'f' * 32
        store.register_pull('workbuddy', 'workbuddy', other)
        message = store.add('reviewer', 'synthetic Copilot fixture', to=mailbox)
        private = store.add('reviewer', 'synthetic non-Copilot fixture', to=other)
        store.add('reviewer', 'synthetic unaddressed fixture')
        before = (store.inbox.read_bytes(), store.state.read_bytes())
        requests = [
            {'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25', 'capabilities': {},
                                                       'clientInfo': {'name': 'fixture', 'version': '1'}}},
            {'method': 'notifications/initialized'},
            {'id': 2, 'method': 'tools/list'},
            {'id': 3, 'method': 'tools/call', 'params': {'name': 'agent_msg_list'}},
            {'id': 4, 'method': 'tools/call', 'params': {'name': 'agent_msg_read', 'arguments': {'id': message['id']}}},
            {'id': 5, 'method': 'tools/call', 'params': {'name': 'agent_msg_read', 'arguments': {'id': private['id']}}},
        ]
        wire = '\n'.join(json.dumps(dict(r, jsonrpc='2.0')) for r in requests) + '\n'
        done = subprocess.run([entry['command'], *entry['args']], input=wire, text=True, check=True,
                              capture_output=True, timeout=10)
        responses = {r['id']: r['result'] for r in map(json.loads, done.stdout.splitlines())}
        self.assertEqual(responses[1]['serverInfo']['name'], 'agent-msg-copilot')
        self.assertEqual({t['name'] for t in responses[2]['tools']}, set(installer.TOOLS))
        self.assertEqual(len(responses[2]['tools']), len(installer.TOOLS))
        messages = json.loads(responses[3]['content'][0]['text'])['messages']
        self.assertEqual([m['id'] for m in messages], [message['id']])
        self.assertIn('synthetic Copilot fixture', responses[4]['content'][0]['text'])
        self.assertTrue(responses[5]['isError'])
        self.assertEqual((store.inbox.read_bytes(), store.state.read_bytes()), before)


if __name__ == '__main__':
    unittest.main()
