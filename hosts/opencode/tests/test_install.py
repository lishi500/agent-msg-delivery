import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('agent_msg_opencode_install', HERE / 'install.py')
installer = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = installer
SPEC.loader.exec_module(installer)


class OpenCodeInstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='agent-msg-opencode-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.runtime = self.root / 'shared inbox'

    def test_preview_only_and_idempotent_apply(self):
        plan = installer.plan(self.project, self.runtime)
        self.assertFalse(plan.path.exists())
        self.assertFalse(self.runtime.exists())
        installer.apply_plan(plan)
        before = plan.path.read_bytes()
        entry = json.loads(before)['mcp']['servers'][installer.SERVER_KEY]
        self.assertEqual(entry['type'], 'local')
        self.assertEqual(entry['protocol'], 'legacy')
        self.assertEqual(entry['codemode'], False)
        self.assertEqual(entry['command'], [sys.executable, str(installer.SERVER), '--host', 'opencode',
                                           '--store-code', str(installer.CORE), '--runtime', str(self.runtime),
                                           '--mailbox-id', plan.mailbox])
        state = json.loads((self.runtime / 'state.json').read_text(encoding='utf-8'))
        session = state['sessions'][plan.mailbox]
        self.assertNotIn('frontDesk', state)
        self.assertTrue(session['pullMailbox'])
        self.assertFalse(session['shared'])
        self.assertEqual(session['sharedIn'], [])
        other = installer.plan(self.project, self.runtime)
        self.assertFalse(other.new_entry)
        self.assertEqual(other.mailbox, plan.mailbox)
        installer.apply_plan(other)
        self.assertEqual(plan.path.read_bytes(), before)

    def test_preserve_project_configuration_and_mcp_neighbors(self):
        nested = self.project / '.opencode'
        nested.mkdir()
        path = nested / 'opencode.jsonc'
        existing = {'mcp': {'timeout': {'startup': 20000}, 'servers': {'other': {'type': 'local', 'command': ['existing']}}},
                    'model': 'unchanged', 'permissions': [{'action': '*', 'resource': '*', 'effect': 'ask'}]}
        path.write_text(json.dumps(existing), encoding='utf-8')
        plan = installer.plan(self.project, self.runtime)
        self.assertEqual(plan.path, path)
        installer.apply_plan(plan)
        updated = json.loads(path.read_text(encoding='utf-8'))
        del updated['mcp']['servers'][installer.SERVER_KEY]
        self.assertEqual(updated, existing)
        self.assertFalse((self.project / 'opencode.json').exists())

    def test_refuse_comments_ambiguous_configs_legacy_layout_and_conflicting_server(self):
        path = self.project / 'opencode.json'
        for raw in ('{// keep my comment\n}', '{"mcp": 1}', '{"mcp": {}, "mcp": {}}',
                    '{"mcp": {"old": {"type": "remote"}}}',
                    '{"mcp": {"servers": {"agent-msg-inbox": {"command": ["different"]}}}}'):
            path.write_text(raw, encoding='utf-8')
            with self.assertRaises(ValueError):
                installer.plan(self.project, self.runtime)
            self.assertEqual(path.read_text(encoding='utf-8'), raw)
            self.assertFalse(self.runtime.exists())
        path.write_text('{}', encoding='utf-8')
        (self.project / 'opencode.jsonc').write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'multiple'):
            installer.plan(self.project, self.runtime)

    def test_refuse_runtime_rebind_and_concurrent_config_change(self):
        plan = installer.plan(self.project, self.runtime)
        plan.path.write_text('{"model":"someone-added-this"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'changed'):
            installer.apply_plan(plan)
        self.assertFalse(self.runtime.exists())
        installer.apply_plan(installer.plan(self.project, self.runtime))
        replacement = self.root / 'wrong inbox'
        with self.assertRaisesRegex(ValueError, 'different'):
            installer.plan(self.project, replacement)
        self.assertFalse(replacement.exists())

    def test_missing_transport_is_clear_while_previewing(self):
        with patch.object(installer, 'SERVER', self.root / 'nonexistent.py'):
            with self.assertRaisesRegex(ValueError, 'server is missing'):
                installer.plan(self.project, self.runtime)
        self.assertFalse(self.runtime.exists())

    def test_mailbox_name_cannot_adopt_existing_open_code_or_other_session(self):
        store = installer.Store(self.runtime)
        store.snapshot('some-session', host='codex')
        store.rename('some-session', 'opencode')
        plan = installer.plan(self.project, self.runtime)
        with self.assertRaisesRegex(installer.Refused, 'already in use'):
            installer.apply_plan(plan)
        self.assertFalse(plan.path.exists())
        self.assertEqual(store.find('opencode'), 'some-session')


if __name__ == '__main__':
    unittest.main()
