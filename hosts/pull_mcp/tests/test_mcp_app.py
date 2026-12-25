"""Synthetic-only tests for MCP Apps opt-in and stable resource plumbing."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'core'))
import inbox_store  # noqa: E402

spec = importlib.util.spec_from_file_location('pull_mcp_core', HERE / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class MCPInboxViewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runtime = Path(tmp.name)
        self.store = inbox_store.Store(self.runtime)

    def session(self, host, ext=None):
        mailbox = 'pull-' + host + '-' + 'a' * 32
        self.store.register_pull(host, host, mailbox)
        self.store.add('fixture', 'Synthetic private body for ' + host, to=mailbox)
        rpc = server.MCPServer(server.InboxTools(inbox_store, self.runtime, mailbox, host))
        capabilities = {'extensions': {server.UI_EXTENSION: ext}} if ext is not None else {}
        hello = rpc.dispatch('initialize', {'protocolVersion': '2025-11-25', 'capabilities': capabilities})
        return rpc, hello['capabilities']

    def test_declared_app_mime_enables_exact_resource_on_all_hosts(self):
        for host in server.HOSTS:
            with self.subTest(host=host):
                rpc, capabilities = self.session(host, {'mimeTypes': [server.UI_MIME]})
                self.assertIn('resources', capabilities)
                self.assertIn(server.UI_EXTENSION, capabilities['extensions'])
                tool = rpc.dispatch('tools/list', {})['tools'][-1]
                self.assertEqual(tool['name'], 'agent_msg_open')
                self.assertTrue(tool['annotations']['readOnlyHint'])
                uri = tool['_meta']['ui']['resourceUri']
                self.assertTrue(uri.startswith('ui://agent-msg-inbox/'))
                self.assertEqual(rpc.dispatch('resources/list', {})['resources'][0]['uri'], uri)
                data = rpc.dispatch('resources/read', {'uri': uri})['contents'][0]
                self.assertEqual(data['mimeType'], server.UI_MIME)
                self.assertIn('const SURFACE =', data['text'])
                placement = server.DOUBAO_PLACEMENT_MARKER
                self.assertEqual(data['text'].count(placement.replace('false', 'true') if host == 'doubao-work' else placement), 1)
                self.assertEqual(data['text'].count('/* INBOX_PLACEMENT */'), 1)
                for forbidden in ('Synthetic private body', 'pull-' + host + '-' + 'a' * 32):
                    self.assertNotIn(forbidden, data['text'])
                with self.assertRaisesRegex(server.RpcError, 'not found'):
                    rpc.dispatch('resources/read', {'uri': 'file:///etc/hosts'})
                with self.assertRaisesRegex(server.RpcError, 'no arguments'):
                    rpc.dispatch('tools/call', {'name': 'agent_msg_open', 'arguments': {'mailbox': 'other'}})
                before = self.store.inbox.read_bytes()
                open_result = rpc.dispatch('tools/call', {'name': 'agent_msg_open'})
                self.assertNotIn('Synthetic private body', str(open_result))
                self.assertEqual(before, self.store.inbox.read_bytes())

    def test_workbuddy_discovers_widget_from_metadata_without_negotiation(self):
        rpc, caps = self.session('workbuddy')
        self.assertEqual(caps, {'tools': {}, 'resources': {}})
        open_tool = rpc.dispatch('tools/list', {})['tools'][-1]
        uri = open_tool['_meta']['ui']['resourceUri']
        result = rpc.dispatch('tools/call', {'name': 'agent_msg_open'})
        self.assertEqual(result['_meta']['ui']['resourceUri'], uri)
        self.assertEqual(result['structuredContent'], {'view': 'inbox', 'readOnly': True})
        self.assertEqual(rpc.dispatch('resources/read', {'uri': uri})['contents'][0]['mimeType'], server.UI_MIME)
        self.assertNotIn('Synthetic private body', str(result))

    def test_text_fallback_for_legacy_clients_and_missing_ui(self):
        for ext in (None, {}, {'mimeTypes': ['text/plain']}, {'mimeTypes': 'not-a-list'}):
            rpc, caps = self.session('opencode', ext)
            self.assertEqual(caps, {'tools': {}})
            self.assertNotIn('_meta', rpc.dispatch('tools/list', {})['tools'][-1])
            self.assertIn('does not advertise', str(rpc.dispatch('tools/call', {'name': 'agent_msg_open'})))
            self.assertIn('Synthetic private body', str(rpc.dispatch('tools/call', {'name': 'agent_msg_list'})))
        with patch.object(server, 'UI_TEMPLATE', self.runtime / 'missing.html'):
            _, caps = self.session('workbuddy', {'mimeTypes': [server.UI_MIME]})
            self.assertEqual(caps, {'tools': {}})
