"""Codex MCP backend regression tests. No live profile, relay or message delivery."""
import importlib.util
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / 'hosts/codex/plugins/agent-inbox'
CORE = ROOT / 'core'
sys.path.insert(0, str(CORE))
import inbox_store
import relay_client


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='codex-inbox-test-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': str(self.home),
                                         'AGENT_MSG_DELIVERY_RELAY_CONFIG': '',
                                         'AGENT_INBOX_RUNTIME': str(self.home / 'inbox'),
                                         'AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS': '0',
                                         'AGENT_MSG_DELIVERY_NO_NOTIFY': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.impl = load(PLUGIN / 'inbox_impl.py', 'test_codex_inbox')
        self.impl.RUNTIME = self.home / 'inbox'
        self.store = self.impl.store()
        self.ctx = {'threadId': None, 'surface': None, 'elicitations': {}, 'next': 0}
        self.addCleanup(patch.stopall)
        # Any accidental real relay access is a test failure.
        patch.object(relay_client.RelayClient, 'for_space', side_effect=AssertionError('live relay forbidden')).start()

    def call(self, name, args=None, thread='thread-a', ctx=None):
        params = {'name': name, 'arguments': {} if args is None else args}
        if thread is not None:
            params['_meta'] = {'threadId': thread}
        return self.impl.dispatch('tools/call', params, self.ctx if ctx is None else ctx)

    def good(self, result):
        self.assertNotIn('isError', result, result)
        return result['structuredContent']

    def bad(self, result, text=None):
        self.assertTrue(result.get('isError'), result)
        if text:
            self.assertIn(text, result['content'][0]['text'])

    def configs(self):
        cfgs = [dict(space=s, url='https://%s.invalid' % s, device='mac', token='do-not-expose') for s in ('a', 'b')]
        patch.object(self.impl, 'spaces', return_value=cfgs).start()
        patch.object(relay_client, 'pick_space', side_effect=lambda space: next(c for c in cfgs if c['space'] == space)).start()
        return cfgs

    def test_public_entrypoints_and_app_only_tool_schemas(self):
        tools = {t['name']: t for t in self.impl.tools()}
        for name, mode in [('inbox_panel', 'thread'), ('inbox_home', 'global')]:
            self.assertEqual(tools[name]['_meta']['openai/ui']['entrypoints'], [{'type': mode}])
            self.assertEqual(tools[name]['inputSchema']['properties'], {})
        self.assertNotEqual(tools['inbox_panel']['_meta']['ui']['resourceUri'], tools['inbox_home']['_meta']['ui']['resourceUri'])
        for name in ('inbox_team', 'inbox_summary', 'inbox_share', 'inbox_front_desk', 'inbox_set_name'):
            self.assertEqual(tools[name]['_meta']['ui']['visibility'], ['app'])
            self.assertFalse(tools[name]['inputSchema']['additionalProperties'])
        self.assertEqual(self.good(self.call('inbox_panel'))['surface'], {'mode': 'thread', 'threadId': 'thread-a'})

    def test_global_with_host_thread_metadata_is_read_only(self):
        before = self.store.state.read_bytes() if self.store.state.exists() else None
        opened = self.good(self.call('inbox_home', thread='global-host-thread'))
        self.assertEqual(opened['surface'], {'mode': 'global', 'threadId': None})
        self.assertIsNone(self.ctx['threadId'])
        self.good(self.call('inbox_overview'))
        self.good(self.call('inbox_team'))
        for name, args in [('inbox_list', {}), ('auto_enable', {}), ('inbox_summary', {'text': 'x'}),
                           ('inbox_share', {'on': True}), ('inbox_front_desk', {'target': 'thread-a'}),
                           ('inbox_set_name', {'name': 'Mac'}), ('inbox_rename', {'name': 'new-name'})]:
            self.bad(self.call(name, args), 'read-only')
        self.assertEqual(before, self.store.state.read_bytes() if self.store.state.exists() else None)
        self.good(self.call('inbox_panel'))
        self.assertEqual(self.ctx['surface'], 'thread')
        self.good(self.call('inbox_list'))

    def test_shared_thread_entrypoints_and_resource_prefetch(self):
        self.good(self.call('inbox_panel'))
        self.good(self.call('inbox_list'))
        # Reading either variant does not revoke or grant the existing connection's authority.
        for mode in ('global', 'thread'):
            self.impl.dispatch('resources/read', {'uri': self.impl.resource_uri(mode)}, self.ctx)
        self.assertEqual(self.ctx['surface'], 'thread')
        self.good(self.call('inbox_home', thread='global-host-thread'))
        self.assertEqual(self.ctx['surface'], 'thread')
        self.good(self.call('inbox_summary', {'text': 'still this thread'}))
        self.bad(self.call('inbox_panel', thread='thread-b'), 'another Codex session')
        self.assertEqual(self.ctx['threadId'], 'thread-a')

    def test_missing_meta_thread_opener_can_authorize_later_host_thread(self):
        self.good(self.call('inbox_home', thread=None))
        for mode in ('thread', 'global'):
            self.impl.dispatch('resources/read', {'uri': self.impl.resource_uri(mode)}, self.ctx)
        self.bad(self.call('inbox_list', thread='thread-a'), 'read-only')
        self.good(self.call('inbox_panel', thread=None))
        self.assertEqual(self.ctx['surface'], 'global')
        self.good(self.call('inbox_list', thread='thread-a'))
        self.assertEqual(self.ctx['surface'], 'thread')
        self.bad(self.call('inbox_list', thread='thread-b'), 'another Codex session')

    def test_single_thread_binding_cannot_rebind_and_missing_metadata_refuses(self):
        self.good(self.call('inbox_list'))
        self.bad(self.call('inbox_summary', {'text': 'other'}, thread='thread-b'), 'another Codex session')
        self.bad(self.call('inbox_summary', {'text': 'missing'}, thread=None), 'No Codex session id')
        self.assertEqual(self.ctx['threadId'], 'thread-a')
        self.assertEqual(self.store.overview()['sessions'][0]['threadId'], 'thread-a')
        self.bad(self.impl.dispatch('tools/call', {'name': 'inbox_list', 'arguments': {},
                                                 '_meta': {'threadId': 'thread-a', 'thread_id': 'thread-b'}}, self.ctx))

    def test_invalid_arguments_refused_without_store_mutation(self):
        before = self.store.state.read_bytes() if self.store.state.exists() else None
        for name, args in [('inbox_share', {'on': 'false'}), ('inbox_share', {'on': True, 'target': 'thread-b'}),
                           ('inbox_summary', {'text': 'x' * 141}), ('inbox_summary', {'text': '\n'}),
                           ('inbox_set_name', {'name': 'x' * 65}), ('inbox_set_name', {'name': 'Mac', 'space': '../a'}),
                           ('inbox_finish', {'id': 'x', 'status': 'pending'}), ('inbox_attachment', {'id': 'x', 'index': True}),
                           ('inbox_reserve', {'id': 'x', 'mode': 'auto', 'epoch': -1}), ('inbox_team', {'extra': 1})]:
            self.bad(self.call(name, args))
        self.assertEqual(before, self.store.state.read_bytes() if self.store.state.exists() else None)

    def test_store_summary_share_and_front_desk_are_space_scoped(self):
        self.configs()
        patch.object(self.impl, 'publish_now', return_value=False).start()
        snap = self.good(self.call('inbox_list'))
        self.assertEqual(snap['session']['host'], 'codex')
        self.store.set_front_desk(None, by='person')
        self.assertFalse(self.good(self.call('inbox_summary', {'text': 'work'}))['published'])
        self.assertEqual(self.good(self.call('inbox_list'))['session']['summary'], 'work')
        self.bad(self.call('inbox_share', {'on': True}), 'several spaces')
        self.good(self.call('inbox_share', {'on': True, 'space': 'a'}))
        snap = self.good(self.call('inbox_list'))
        self.assertEqual(snap['session']['reach']['a'], 'shared')
        self.assertEqual(snap['session']['reach']['b'], 'local')
        self.good(self.call('inbox_front_desk', {'target': 'thread-a', 'space': 'b'}))
        self.assertEqual(self.good(self.call('inbox_list'))['desks']['b']['threadId'], 'thread-a')
        self.good(self.call('inbox_front_desk', {'target': 'none', 'space': 'b'}))
        self.assertEqual(self.good(self.call('inbox_list'))['desks']['b']['source'], 'none')
        self.good(self.call('inbox_front_desk', {'target': 'default', 'space': 'b'}))
        self.assertEqual(self.good(self.call('inbox_list'))['desks']['b']['source'], 'default')
        self.bad(self.call('inbox_front_desk', {'target': 'thread-b', 'space': 'a'}), 'must be this thread')
        self.bad(self.call('inbox_front_desk', {'target': 'default'}), 'several spaces')

    def test_team_parallel_partial_failure_read_only_and_no_tokens(self):
        self.configs()
        self.store.snapshot('thread-a', host='codex')
        before = self.store.state.read_bytes() if self.store.state.exists() else None
        barrier = threading.Barrier(2, timeout=2)
        class Fake:
            def __init__(self, cfg): self.cfg = cfg
            def me(self):
                barrier.wait()
                if self.cfg['space'] == 'b': raise relay_client.RelayError('offline')
                return dict(device='mac', role='member', displayName='Mac')
            def directory(self): return [dict(name='mac', sessions=[]), dict(name='win', role='member', sessions=[dict(name='review', summary='Reviewing', front=True)])]
        patch.object(self.impl, 'client_for', side_effect=Fake).start()
        data = self.good(self.call('inbox_team', thread=None))['team']
        self.assertEqual(set(data), {'local', 'spaces', 'desks', 'desk', 'frontDesk', 'joined', 'now'})
        self.assertEqual([v['space'] for v in data['spaces']], ['a', 'b'])
        self.assertEqual(data['spaces'][1]['relayError'], 'offline')
        self.assertTrue(data['spaces'][0]['machines'][0]['me'])
        self.assertNotIn('do-not-expose', json.dumps(data))
        self.assertEqual(before, self.store.state.read_bytes() if self.store.state.exists() else None)

    def test_set_name_checks_normalized_utf8_byte_length(self):
        self.configs()
        calls = []

        class Fake:
            def set_display_name(self, name):
                calls.append(name)
                return {'displayName': name}

        patch.object(self.impl, 'client_for', return_value=Fake()).start()
        for given, expected in [('a' * 64, 'a' * 64), ('界' * 21 + 'a', '界' * 21 + 'a'),
                                ('😀' * 16, '😀' * 16), ('  hello   world  ', 'hello world'), ('', '')]:
            self.assertEqual(self.good(self.call('inbox_set_name', {'name': given, 'space': 'a'})), {'displayName': expected})
        for name in ('a' * 65, '界' * 22, '😀' * 16 + 'a'):
            self.bad(self.call('inbox_set_name', {'name': name, 'space': 'a'}), '64 UTF-8 bytes')
        self.assertEqual(len(calls), 5)

    def test_set_name_targets_only_selected_space(self):
        self.configs()
        calls = []
        class Fake:
            def __init__(self, cfg): self.cfg = cfg
            def set_display_name(self, name):
                calls.append((self.cfg['space'], name)); return {'displayName': name}
        patch.object(self.impl, 'client_for', side_effect=Fake).start()
        self.assertEqual(self.good(self.call('inbox_set_name', {'name': 'My Mac', 'space': 'b'})), {'displayName': 'My Mac'})
        self.assertEqual(calls, [('b', 'My Mac')])

    def test_finish_requires_same_thread_reservation_even_unaddressed(self):
        self.good(self.call('inbox_list'))
        self.store.snapshot('thread-b', host='codex')
        other = self.store.add('other', 'body', to='thread-b')
        self.store.reserve(other['id'], 'thread-b', 'manual')
        self.bad(self.call('inbox_finish', {'id': other['id'], 'status': 'submitted'}), 'another session')
        un = self.store.add('other', 'body')
        self.store.reserve(un['id'], 'thread-b', 'manual')
        self.bad(self.call('inbox_finish', {'id': un['id'], 'status': 'submitted'}), 'another session')
        own = self.store.add('other', 'body', to='thread-a')
        self.good(self.call('inbox_reserve', {'id': own['id'], 'mode': 'manual'}))
        final = {'id': own['id'], 'status': 'submitted'}
        self.assertEqual(self.good(self.call('inbox_finish', final))['message']['status'], 'submitted')
        self.assertEqual(self.good(self.call('inbox_finish', final))['message']['status'], 'submitted')
        self.bad(self.call('inbox_finish', dict(final, status='unknown')))
        self.bad(self.call('inbox_reserve', {'id': own['id'], 'mode': 'manual'}), 'already submitted')

    def test_auto_restored_and_epoch_rules_preserved(self):
        self.good(self.call('inbox_list'))
        old = self.store.add('other', 'old', to='thread-a')
        restore = self.store.add('other', 'restore', to='thread-a')
        self.good(self.call('inbox_dismiss', {'id': restore['id']}))
        self.good(self.call('inbox_restore', {'id': restore['id']}))
        self.good(self.call('inbox_panel'))
        auto = self.good(self.call('auto_enable'))['auto']
        self.assertFalse(auto['consumerActive'])
        self.assertFalse(self.good(self.call('inbox_list'))['auto']['consumerActive'])
        auto = self.good(self.call('inbox_list', {'consumer': True}))['auto']
        self.assertTrue(auto['consumerActive'])
        self.assertEqual(auto['cutoff'], 0)
        self.bad(self.call('inbox_reserve', {'id': old['id'], 'mode': 'auto', 'epoch': auto['epoch'] - 1}), 'settings changed')
        self.bad(self.call('inbox_reserve', {'id': restore['id'], 'mode': 'auto', 'epoch': auto['epoch']}), 'restored')
        self.good(self.call('inbox_reserve', {'id': old['id'], 'mode': 'auto', 'epoch': auto['epoch']}))

    def test_an_open_panel_stays_the_consumer_when_this_server_restarts(self):
        """2026-12-25 (Mac): after an update the open panel said 'the delivery panel is not ready' for good."""
        self.good(self.call('inbox_panel'))
        self.good(self.call('auto_enable'))
        self.ctx.clear()
        self.ctx.update(threadId=None, surface=None, elicitations={}, next=0)       # a new process; the panel is still open
        self.assertFalse(self.good(self.call('inbox_list'))['auto']['consumerActive'])
        self.assertTrue(self.good(self.call('inbox_list', {'consumer': True}))['auto']['consumerActive'])
        self.ctx.update(threadId=None, surface='global', threadRequested=False)
        self.bad(self.call('inbox_list', {'consumer': True}))

    def test_resources_inject_surface_and_legacy_uris_fail_closed(self):
        template = self.home / 'panel.html'
        template.write_text("<script>const mode = /* AGENT_INBOX_SURFACE */ 'unknown';</script>")
        self.impl.PANEL = template
        for mode in ('global', 'thread'):
            ctx = {'threadId': None, 'surface': None, 'elicitations': {}, 'next': 0}
            result = self.impl.dispatch('resources/read', {'uri': self.impl.resource_uri(mode)}, ctx)['contents'][0]
            self.assertIn('/* AGENT_INBOX_SURFACE */ ' + json.dumps(mode), result['text'])
            self.assertEqual(result['_meta']['openai/ui']['availableDisplayModes'], ['fullscreen'] if mode == 'global' else ['inline', 'fullscreen'])
            self.assertIsNone(ctx['surface'])
        with self.assertRaises(ValueError):
            self.impl.dispatch('resources/read', {'uri': 'ui://desktop-inbox-probe/panel-deadbeef0123.html'}, self.ctx)
        self.ctx['surface'] = 'global'
        self.impl.dispatch('resources/read', {'uri': self.impl.resource_uri('thread')}, self.ctx)
        self.assertEqual(self.ctx['surface'], 'global')
        template.write_text('no marker')
        with self.assertRaises(ValueError): self.impl.panel_html('thread')

    def test_a_new_panel_keeps_the_uri_that_open_tabs_remember(self):
        # Codex shows a side tab again only while the tool still names the exact URI the tab was opened with.
        def named():
            tools = {t['name']: t['_meta'] for t in self.impl.dispatch('tools/list', {}, self.ctx)['tools']}
            return [(tools[n]['ui']['resourceUri'], tools[n]['openai/outputTemplate']) for n in ('inbox_panel', 'inbox_home')]
        template = self.home / 'panel.html'
        template.write_text("<script>const mode = /* AGENT_INBOX_SURFACE */ 'unknown'; // old</script>")
        self.impl.PANEL = template
        before, emitted = named(), []
        self.assertEqual(before[0][0], 'ui://desktop-inbox-probe/panel-thread-b3c39eb1d6dd.html')
        self.impl.tick(self.ctx, emitted.append)
        self.assertEqual(emitted, [])
        template.write_text("<script>const mode = /* AGENT_INBOX_SURFACE */ 'unknown'; // new</script>")
        self.impl.tick(self.ctx, emitted.append)
        self.assertEqual([m['method'] for m in emitted],
                         ['notifications/tools/list_changed', 'notifications/resources/list_changed'])
        self.assertEqual(named(), before)
        page = self.impl.dispatch('resources/read', {'uri': before[0][0]}, self.ctx)['contents'][0]
        self.assertIn('// new', page['text'])
        opened = self.impl.dispatch('tools/call', {'name': 'inbox_panel', 'arguments': {}, '_meta': {'threadId': 'thread-a'}}, self.ctx)
        self.assertEqual(opened['_meta']['ui']['resourceUri'], before[0][0])

    def test_native_notification_uses_display_name_without_changing_message(self):
        m = {'id': 'test', 'sender': 'agent@machine.space (Old Name)', 'displaySender': 'Friendly Name',
             'origin': {'sender': 'agent', 'displayName': 'Old Name'}, 'preview': 'hello'}
        self.ctx.update(threadId='thread-a', canElicit=True)
        with patch.object(self.impl, 'store') as store:
            store.return_value.take_notifications.return_value = [m]
            emitted = []
            self.impl.tick(self.ctx, emitted.append)
        notice = next(event for event in emitted if event['method'] == 'elicitation/create')
        self.assertEqual(notice['params']['message'], 'New message for this session from Friendly Name:\n\nhello')
        self.assertEqual(m['sender'], 'agent@machine.space (Old Name)')

    def test_diagnostics_are_off_by_default_and_never_touch_legacy_logs(self):
        legacy = self.impl.RUNTIME / 'events-100.jsonl'
        legacy.write_bytes(b'old diagnostics')
        with patch.dict(os.environ):
            os.environ.pop('AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS', None)
            self.good(self.call('inbox_panel'))
            self.impl.record('mcp_process_started')
        self.assertEqual(list(self.impl.RUNTIME.glob('*.jsonl')), [legacy])
        self.assertEqual(legacy.read_bytes(), b'old diagnostics')
        with patch.dict(os.environ, AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS='1'):
            self.impl.record('mcp_process_started')
        self.assertEqual(legacy.read_bytes(), b'old diagnostics')
        self.assertTrue((self.impl.RUNTIME / self.impl.DIAGNOSTICS_FILE).is_file())

    def test_opt_in_only_writes_allowlisted_metadata(self):
        marker = 'synthetic-secret-中文'
        with patch.dict(os.environ, AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS='1'):
            self.impl.dispatch('initialize', {
                'clientInfo': {'name': marker}, 'capabilities': {'elicitation': {'text': marker}},
            }, self.ctx)
            self.good(self.call('inbox_panel', thread=marker))
            self.impl.record('refused', tool='inbox_reserve', args={'id': marker}, error=marker)
            self.impl.record('finish', status=marker, threadId=marker)
            self.impl.record('notify_answer', action=['accept'], content={'nested': marker})
            self.impl.record(marker, note=marker)
        raw = (self.impl.RUNTIME / self.impl.DIAGNOSTICS_FILE).read_text(encoding='utf-8')
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([{k: v for k, v in row.items() if k != 'time'} for row in rows], [
            {'kind': 'mcp_initialize'}, {'kind': 'thread_bound'}, {'kind': 'entrypoint_called', 'tool': 'inbox_panel'},
            {'kind': 'refused', 'tool': 'inbox_reserve'}, {'kind': 'finish'}, {'kind': 'notify_answer'},
        ])
        self.assertTrue(all(type(row['time']) is int for row in rows))
        self.assertNotIn('synthetic-secret', raw)

    def test_diagnostics_never_break_tools_or_follow_unsafe_target(self):
        log = self.impl.RUNTIME / self.impl.DIAGNOSTICS_FILE
        log.mkdir()  # Non-regular entry at the exact diagnostic path.
        with patch.dict(os.environ, AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS='1'):
            self.good(self.call('inbox_panel'))
            self.assertTrue(log.is_dir())
            with patch.object(self.impl, '_append_diagnostic', side_effect=PermissionError('synthetic denial')):
                self.good(self.call('inbox_home'))
        self.assertEqual(list(log.iterdir()), [])

    @unittest.skipIf(os.name == 'nt', 'symlink creation may require Windows privileges')
    def test_diagnostics_do_not_append_to_symlinks_or_hardlinks(self):
        outside = self.home / 'outside.jsonl'
        outside.write_bytes(b'preserve')
        log = self.impl.RUNTIME / self.impl.DIAGNOSTICS_FILE
        self.assertEqual(log.resolve().parent, self.impl.RUNTIME.resolve())
        with patch.dict(os.environ, AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS='1'):
            log.symlink_to(outside)
            self.impl.record('mcp_process_started')
            self.assertTrue(log.is_symlink())
            self.assertEqual(outside.read_bytes(), b'preserve')
            second_runtime = self.home / 'hardlink-test'
            second_runtime.mkdir()
            hardlink = second_runtime / self.impl.DIAGNOSTICS_FILE
            os.link(outside, hardlink)
            with patch.object(self.impl, 'RUNTIME', second_runtime):
                self.impl.record('mcp_process_started')
        self.assertTrue(os.path.samefile(hardlink, outside))
        self.assertEqual(outside.read_bytes(), b'preserve')

    def test_diagnostics_cap_is_shared_by_concurrent_processes(self):
        limit = 1024
        script = ("import sys; sys.path[:0] = sys.argv[1:3]; import inbox_impl as impl; "
                  "impl.DIAGNOSTICS_MAX_BYTES = int(sys.argv[3]); "
                  "[impl.record('mcp_process_started') for _ in range(500)]")
        cmd = [sys.executable, '-c', script, str(PLUGIN), str(CORE), str(limit)]
        processes = []
        try:
            for _ in range(4):
                processes.append(subprocess.Popen(cmd, env={**os.environ, 'AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS': '1'},
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            for proc in processes:
                self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
        log = self.impl.RUNTIME / self.impl.DIAGNOSTICS_FILE
        raw = log.read_bytes()
        self.assertLessEqual(len(raw), limit)
        self.assertGreater(len(raw), limit - 100)
        self.assertTrue(raw.endswith(b'\n'))
        self.assertTrue(all(json.loads(line)['kind'] == 'mcp_process_started' for line in raw.splitlines()))
        self.assertEqual(list(self.impl.RUNTIME.glob('*.jsonl')), [log])

    def test_protocol_negotiation_notifications_and_tool_errors(self):
        for offered, chosen in [('2025-06-18', '2025-06-18'), ('2099-01-01', '2025-11-25')]:
            result = self.impl.dispatch('initialize', {'protocolVersion': offered, 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}, self.ctx)
            self.assertEqual(result['protocolVersion'], chosen)
            self.assertEqual(result['serverInfo']['version'], '0.7.3')
            self.assertTrue(result['capabilities']['tools']['listChanged'])
        response = self.impl.handle({'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call', 'params': {'name': 'missing', 'arguments': {}}}, self.ctx, lambda x: None)
        self.assertTrue(response['result']['isError'])
        self.assertIsNone(self.impl.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, self.ctx, lambda x: None))
        emitted = []
        self.ctx.update(surface='global', canElicit=True, threadId='global-host-thread')
        self.impl.tick(self.ctx, emitted.append)
        self.assertFalse(any(x.get('method') == 'elicitation/create' for x in emitted))


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='codex-stage-test-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.install = load(ROOT / 'hosts/codex/install.py', 'codex_install')

    def test_stage_includes_relay_core_and_preserves_inbox(self):
        inbox = self.home / 'inbox'
        inbox.mkdir()
        keep = inbox / 'keep.json'
        keep.write_text('untouched')
        dest = self.install.stage(self.home)
        plugin = dest / 'plugins/agent-inbox'
        for name in ('inbox_store.py', 'notify.py', 'relay_client.py'):
            self.assertEqual((plugin / name).read_bytes(), (CORE / name).read_bytes())
        config = json.loads((plugin / '.mcp.json').read_text())['mcpServers']['inbox_probe']
        self.assertEqual(Path(config['env']['AGENT_MSG_DELIVERY_HOME']), self.home.resolve())
        self.assertEqual(Path(config['env']['AGENT_INBOX_RUNTIME']), inbox.resolve())
        self.assertEqual(config['args'], ['./server.py', '--mcp'])
        self.assertEqual(keep.read_text(), 'untouched')
        self.install.stage(self.home)
        self.assertEqual(keep.read_text(), 'untouched')

    @unittest.skipIf(os.name == 'nt', 'symlink creation may require Windows privileges')
    def test_stage_refuses_symlink_destination(self):
        outside = self.home / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('keep')
        (self.home / 'codex-marketplace').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError): self.install.stage(self.home)
        self.assertEqual((outside / 'keep').read_text(), 'keep')

    def test_stage_cli_never_registers_without_flag(self):
        home = self.home / 'profile with spaces'
        result = subprocess.run([sys.executable, str(ROOT / 'hosts/codex/install.py'), '--home', str(home)],
                                env={**os.environ, 'AGENT_MSG_DELIVERY_HOME': str(home), 'AGENT_MSG_DELIVERY_NO_NOTIFY': '1'},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stdout.splitlines() if line.startswith('  codex ')]
        # cmd and PowerShell keep backslashes, and take double quotes around a path with spaces
        commands = [[part.strip('"') for part in shlex.split(line, posix=os.name != 'nt')] for line in lines]
        self.assertEqual(commands, [
            ['codex', 'plugin', 'marketplace', 'add', str(home.resolve() / 'codex-marketplace')],
            ['codex', 'plugin', 'add', 'agent-inbox@agent-msg-delivery'],
        ])

    def test_register_again_when_codex_lost_its_config_entry(self):
        """The plugin's files outlast config.toml: the installer runs the codex commands instead of refusing."""
        from unittest.mock import patch
        codex_home = self.home / 'codex'
        old = codex_home / 'plugins/cache/agent-msg-delivery/agent-inbox/0.6.1'
        old.mkdir(parents=True)
        (old / 'server.py').write_text('old')
        ran = []
        env = {'AGENT_MSG_DELIVERY_HOME': str(self.home / 'ac'), 'CODEX_HOME': str(codex_home)}
        with patch.dict(os.environ, env), patch('sys.argv', ['install.py', '--register']), patch('builtins.print'), \
                patch.object(self.install.subprocess, 'run', side_effect=lambda cmd, **_: ran.append(cmd[1:4])), \
                patch.object(self.install, 'plan_codex', side_effect=self.install.Skip('listed')) as plan:
            (codex_home / 'config.toml').write_text('model = "x"\n')
            self.assertEqual(self.install.main(), 0)
            self.assertEqual(ran, [['plugin', 'marketplace', 'add'], ['plugin', 'add', 'agent-inbox@agent-msg-delivery']])
            plan.assert_not_called()
            (codex_home / 'config.toml').write_text('[plugins."agent-inbox@agent-msg-delivery"]\nenabled = false\n')
            self.assertEqual(self.install.main(), 1)        # still listed, here turned off by its user: left alone
            plan.assert_called_once()
        self.assertEqual(len(ran), 2)

    def test_staged_stdio_mcp_tools_list_without_profile(self):
        dest = self.install.stage(self.home)
        plugin = dest / 'plugins/agent-inbox'
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
        uri = 'ui://desktop-inbox-probe/panel-thread-b3c39eb1d6dd.html'
        requests.append({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/read', 'params': {'uri': uri}})
        result = subprocess.run([sys.executable, str(plugin / 'server.py'), '--mcp'], input='\n'.join(json.dumps(r) for r in requests)+'\n',
                                env={**os.environ, 'AGENT_MSG_DELIVERY_HOME': str(self.home), 'AGENT_INBOX_RUNTIME': str(self.home / 'inbox'),
                                     'AGENT_MSG_DELIVERY_RELAY_CONFIG': '', 'AGENT_MSG_DELIVERY_NO_NOTIFY': '1',
                                     'AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS': '1',
                                     'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252'},
                                capture_output=True, text=True, encoding='utf-8', timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = {r['id']: r for r in map(json.loads, result.stdout.splitlines()) if 'id' in r}
        self.assertEqual(replies[1]['result']['serverInfo']['version'], '0.7.3')
        self.assertIn('inbox_team', [t['name'] for t in replies[2]['result']['tools']])
        self.assertIn('自动', replies[3]['result']['contents'][0]['text'])
        logs = list((self.home / 'inbox').glob('*.jsonl'))
        self.assertEqual([p.name for p in logs], ['codex-events-v1.jsonl'])
        rows = [json.loads(line) for line in logs[0].read_text(encoding='utf-8').splitlines()]
        self.assertIn({'kind': 'resource_read', 'surface': 'thread'},
                      [{k: v for k, v in row.items() if k != 'time'} for row in rows])


if __name__ == '__main__':
    unittest.main()
