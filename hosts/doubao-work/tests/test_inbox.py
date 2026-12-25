import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / 'hosts' / 'doubao-work' / 'inbox.py'
sys.path.insert(0, str(ROOT / 'core'))
from inbox_store import Store  # noqa: E402


class ManualMailboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='doubao-work-test-')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.runtime = self.home / 'inbox'
        self.store = Store(self.runtime)
        self.env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.home), AGENT_INBOX_RUNTIME=str(self.runtime),
                        AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', PYTHONDONTWRITEBYTECODE='1')

    def call(self, *args, success=True, mailbox=None, runtime=None):
        command = [sys.executable, str(CLI)]
        if mailbox is not None:
            command += ['--mailbox', mailbox]
        if runtime is not None:
            command += ['--runtime', str(runtime)]
        reply = subprocess.run(command + list(args), env=self.env, capture_output=True, encoding='utf-8', timeout=5)
        self.assertEqual(reply.returncode == 0, success, reply.stderr)
        return reply

    def test_registration_is_idempotent_while_local_only(self):
        self.assertIsNone(self.store.overview()['frontDesk'])
        self.call('register')
        first = self.store.find('doubao-work')
        self.call('register', mailbox=' DOUBAO-WORK ')
        self.assertEqual(self.store.find('doubao-work'), first)
        view = self.store.overview()
        self.assertIsNone(view['frontDesk'])
        self.assertEqual(len(view['sessions']), 1)
        session = view['sessions'][0]
        self.assertEqual((session['host'], session['visibility']), ('doubao-work', 'local'))
        self.assertIsNone(session['link'])
        self.assertEqual(self.store.published(), [])

    def test_refuses_to_adopt_an_existing_session(self):
        self.store.register_named('doubao-work', host='claude')
        existing = self.store.find('doubao-work')
        self.assertIn('already in use', self.call('register', success=False).stderr)
        self.assertEqual(self.store.find('doubao-work'), existing)
        self.assertIn('not registered', self.call('list', success=False).stderr)

    def test_list_read_and_done_are_limited_to_the_selected_mailbox(self):
        self.call('register')
        self.call('register', mailbox='work-two')
        other = self.store.add('colleague', 'private text', to='work-two')
        unaddressed = self.store.add('someone', 'unaddressed text')
        own = self.store.add('agent', 'first line\nsecond line', to='doubao-work', msg_id='abcdef1234567890')
        report = self.call('list').stdout
        self.assertIn(own['id'], report)
        self.assertNotIn(other['id'], report)
        self.assertNotIn(unaddressed['id'], report)
        self.assertNotIn('second line', report)
        for msg in (other, unaddressed, {'id': own['id'][:12]}):
            self.assertIn('no pending message', self.call('read', msg['id'], success=False).stderr)
            self.assertIn('no pending message', self.call('done', msg['id'], success=False).stderr)
        self.assertIn('first line\nsecond line', self.call('read', own['id']).stdout)
        self.assertIn(own['id'], self.call('list').stdout)  # preview is not acknowledgement
        self.assertIn('no message was sent', self.call('done', own['id']).stdout)
        self.assertIn('No messages waiting', self.call('list').stdout)
        self.assertIn(other['id'], self.call('list', mailbox='work-two').stdout)
        self.assertIn(unaddressed['id'], [m['id'] for m in self.store.waiting(self.store.find('doubao-work'))])

    def test_standard_sender_and_attachment_copy(self):
        self.call('register')
        file = self.home / 'notes.txt'
        file.write_text('test attachment', encoding='utf-8')
        subprocess.run([sys.executable, str(ROOT / 'core' / 'send.py'), '--to', 'doubao-work', '--file', str(file),
                        'claude-local', 'Hello from claude'], check=True, env=self.env, capture_output=True, timeout=5)
        thread = self.store.find('doubao-work')
        msg = self.store.pull_waiting(thread, 'doubao-work')[1][0]
        printable = self.call('read', msg['id']).stdout
        self.assertIn('Message from claude-local', printable)
        self.assertIn('Hello from claude', printable)
        self.assertIn('notes.txt', printable)
        self.assertIn(msg['attachments'][0]['sha256'], printable)

    def test_explicit_runtime_overrides_environment(self):
        other = self.home / 'independent'
        self.call('register', runtime=other)
        self.assertIsNotNone(Store(other).find('doubao-work'))
        self.assertIsNone(self.store.find('doubao-work'))
        self.assertIn('not registered', self.call('list', success=False).stderr)

    def test_doubao_stdio_fields_open_only_the_existing_mailbox(self):
        runtime = self.home / 'inbox with spaces 收件箱'
        self.call('register', runtime=runtime)
        connector = CLI.with_name('connector_config.py')
        store = Store(runtime)
        own = store.add('tester', 'Doubao fixture', to='doubao-work')
        store.add('tester', 'Unaddressed fixture')
        before = store.state.read_bytes(), store.inbox.read_bytes()
        command = [sys.executable, str(connector), '--runtime', str(runtime)]
        c = json.loads(subprocess.check_output(command + ['--json'], env=self.env, encoding='utf-8', timeout=5))
        labels = subprocess.check_output(command, env=self.env, encoding='utf-8', timeout=5)
        args = next(line.split('：', 1)[1] for line in labels.splitlines() if line.startswith('参数：'))
        expected = subprocess.list2cmdline(c['args']) if os.name == 'nt' else shlex.join(c['args'])
        self.assertEqual(args, expected)
        self.assertEqual(c['command'], sys.executable)
        self.assertIn(str(runtime.resolve()), c['args'])
        if os.name == 'nt':
            # Exercise CPython's real Windows argv parser without involving cmd.exe
            # or making assumptions about Doubao's own form parser.
            printable = 'import json, sys; print(json.dumps(sys.argv[1:]))'
            probe = subprocess.list2cmdline([c['command'], '-c', printable]) + ' ' + args
            decoded = subprocess.check_output(probe, executable=c['command'], env=self.env,
                                              encoding='utf-8', timeout=5)
            self.assertEqual(json.loads(decoded), c['args'])
        reqs = [
            ('initialize', {'protocolVersion': '2025-11-25', 'capabilities': {
                'extensions': {'io.modelcontextprotocol/ui': {'mimeTypes': ['text/html;profile=mcp-app']}}}}),
            ('tools/list', {}), ('tools/call', {'name': 'agent_msg_list'}),
            ('tools/call', {'name': 'agent_msg_open'}),
        ]
        wire = ''.join(json.dumps(dict(jsonrpc='2.0', id=i, method=method, params=params)) + '\n'
                       for i, (method, params) in enumerate(reqs))
        p = subprocess.run([c['command'], *c['args']], env=self.env, input=wire, text=True,
                           capture_output=True, check=True, timeout=5)
        hello, tools, listing, opener = [json.loads(line)['result'] for line in p.stdout.splitlines()]
        self.assertEqual(hello['serverInfo']['name'], 'agent-msg-doubao-work')
        open_tool = next(t for t in tools['tools'] if t['name'] == 'agent_msg_open')
        self.assertTrue(open_tool['_meta']['ui']['resourceUri'].startswith('ui://'))
        self.assertEqual([m['id'] for m in json.loads(listing['content'][0]['text'])['messages']], [own['id']])
        self.assertNotIn('Doubao fixture', str(opener))
        self.assertEqual((store.state.read_bytes(), store.inbox.read_bytes()), before)

    def test_connector_config_does_not_register_or_create_missing_runtime(self):
        missing = self.home / 'absent'
        p = subprocess.run([sys.executable, str(CLI.with_name('connector_config.py')), '--runtime', str(missing)],
                           env=self.env, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(missing.exists())

    def test_single_field_launcher_is_posix_only_and_preserves_existing_files(self):
        runtime = self.home / 'inbox with spaces 收件箱'
        launcher = self.home / 'bin with spaces' / 'doubao-mcp'
        self.call('register', runtime=runtime)
        generator = [sys.executable, str(CLI.with_name('connector_config.py')), '--runtime', str(runtime),
                     '--launcher', str(launcher), '--json']
        if os.name == 'nt':
            failed = subprocess.run(generator, env=self.env, capture_output=True, encoding='utf-8', timeout=5)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('use --json', failed.stderr)
            self.assertFalse(launcher.parent.exists())
            return
        config = json.loads(subprocess.check_output(generator, env=self.env, encoding='utf-8', timeout=5))
        self.assertEqual(config['command'], str(launcher))
        self.assertEqual(config['args'], [])
        self.assertTrue(os.access(launcher, os.X_OK))
        inode = launcher.stat().st_ino
        subprocess.check_output(generator, env=self.env, text=True, timeout=5)
        self.assertEqual(launcher.stat().st_ino, inode)
        payload = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}}
        result = subprocess.run([str(launcher)], cwd=self.home, env={'PATH': '/usr/bin:/bin'},
                                input=json.dumps(payload) + '\n', text=True, capture_output=True, check=True, timeout=5)
        self.assertEqual(json.loads(result.stdout)['result']['serverInfo']['name'], 'agent-msg-doubao-work')
        self.assertEqual(result.stderr, '')
        launcher.write_text('unrelated existing file')
        failed = subprocess.run(generator, env=self.env, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(launcher.read_text(), 'unrelated existing file')

    def test_list_does_not_emit_terminal_control_codes(self):
        self.call('register')
        msg = self.store.add('worker\x1b[31m', 'preview\x1b[31m', to='doubao-work')
        view = self.call('list').stdout
        self.assertIn(msg['id'], view)
        self.assertNotIn('\x1b', view)
