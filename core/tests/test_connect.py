"""connector.py connect, as an invited agent runs it: a relay, two machines, real connectors, real commands.
An agent once followed eight unchecked steps, reported "connected", and four answers waited unseen (2026-12-26)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart  # noqa: E402
import connect  # noqa: E402
from inbox_store import Store  # noqa: E402
from test_relay_e2e import RELAY, free_port  # noqa: E402

THREAD = '01a1a4a2-0000-7000-8000-0000000c0dee'


class Connect(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db, port = self.root / 'relay.db', free_port()
        self.url = 'http://127.0.0.1:%d' % port
        self.start('relay', None, str(RELAY), 'serve', '--db', str(self.db), '--port', str(port))
        for _ in range(200):
            if subprocess.run([sys.executable, '-c', 'import urllib.request,sys;urllib.request.urlopen(sys.argv[1],timeout=1)',
                               self.url + '/v1/health'], capture_output=True).returncode == 0:
                break
        self.run_core('old', 'connector.py', 'join', '--relay', self.url, '--invite', self.invite(), '--name', 'old')
        lead = self.store('old')
        lead.set_spaces([self.space('old')])
        lead.snapshot('lead-thread', host='claude')
        lead.bind('lead', 'lead-thread', host='claude')
        for name in ('old', 'new'):
            self.start(name, name, str(CORE / 'connector.py'), 'run')

    # --- helpers ----------------------------------------------------------------------------------------------
    def env(self, name, **more):
        home = self.root / name
        env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(home), AGENT_INBOX_RUNTIME=str(home / 'inbox'), HOME=str(home),
                   USERPROFILE=str(home), APPDATA=str(home / 'appdata'), XDG_CONFIG_HOME=str(home / 'config'),
                   AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_NO_CODEX_HEADLESS='1', POC_RUNTIME_DIR='',
                   AGENT_MSG_DELIVERY_RELAY_CONFIG='', CLAUDE_CODE_SESSION_ID='', CODEX_THREAD_ID='',
                   PERPLEXITY_TASK_ID='')
        # A login item that is already there, so that nothing here installs a real one.
        path = subprocess.run([sys.executable, '-c', 'import sys;sys.path.insert(0,sys.argv[1]);import autostart;'
                               'print(autostart.target_path())', str(CORE)], env=env, capture_output=True, encoding='utf-8').stdout.strip()
        self.assertTrue(path.startswith(str(home)), path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).touch()
        return dict(env, **more)

    def start(self, label, name, *argv):
        log = open(self.root / (label + '.log'), 'w', encoding='utf-8')
        self.addCleanup(log.close)
        proc = subprocess.Popen([sys.executable, '-u', *argv], stdout=log, stderr=log, env=self.env(name) if name else None)
        self.addCleanup(proc.wait, 20)
        self.addCleanup(proc.terminate)
        if name:
            end = time.time() + 20
            while autostart.running(self.root / name) is None:
                self.assertLess(time.time(), end, 'connector did not start')
                time.sleep(0.05)

    def invite(self):
        return subprocess.run([sys.executable, str(RELAY), 'invite', '--db', str(self.db)], capture_output=True,
                              encoding='utf-8', check=True).stdout.strip()

    def store(self, name):
        return Store(str(self.root / name / 'inbox'))

    def space(self, name):
        out = self.run_core(name, 'connector.py', 'spaces')
        return out.stdout.split()[0]

    def run_core(self, name, script, *args, **env):
        return subprocess.run([sys.executable, str(CORE / script), *args], env=self.env(name, **env), capture_output=True,
                              encoding='utf-8', timeout=90)

    def agent(self, script, *args):
        """A command run by the agent of the new machine's Codex conversation."""
        out = self.run_core('new', script, *args, CODEX_THREAD_ID=THREAD)
        return out.returncode, out.stdout + out.stderr

    def stops(self, step, *args):
        code, out = self.agent('connector.py', 'connect', *args)
        self.assertEqual(code, 1, out)
        self.assertIn('STOP %d/4' % step, out)
        self.assertIn('NOT CONNECTED', out)
        self.assertNotIn('\nCONNECTED', out)
        return out

    def deliver(self, name, thread, message):
        store = self.store(name)
        store.reserve(message['id'], thread, 'manual')
        store.finish(message['id'], 'submitted', thread_id=thread)

    def waiting(self, name, thread, seconds=20):
        end = time.time() + seconds
        while True:
            rows = [m for m in self.store(name).snapshot(thread)['messages'] if m['status'] == 'pending']
            if rows or time.time() > end:
                return rows
            time.sleep(0.1)

    # --- tests ------------------------------------------------------------------------------------------------
    def test_an_invited_conversation_is_connected_only_after_a_message_entered_it(self):
        self.assertIn('--machine <name>', self.stops(1, 'painter', '--relay', self.url, '--invite', 'x'))
        self.assertIn('new invitation', self.stops(1, 'painter', '--relay', self.url, '--invite', 'wrong' * 6, '--machine', 'new'))
        # Joined now, but the conversation has no inbox; the short way out, an address, is closed.
        self.assertIn('inbox_panel', self.stops(3, 'painter', '--relay', self.url, '--invite', self.invite(), '--machine', 'new'))
        code, out = self.agent('connector.py', 'register', 'painter')
        self.assertEqual((code, 'nothing was registered' in out, 'connect painter' in out), (1, True, True), out)
        code, out = self.agent('send.py', '--to', 'lead@old', 'painter', 'I am here')
        self.assertNotEqual(code, 0)
        self.assertIn('NOT CONNECTED, nothing was sent', out)

        self.store('new').snapshot(THREAD, host='codex')  # its inbox was opened
        self.assertIn('press Deliver', self.stops(4, 'painter'))
        self.stops(4, 'painter')  # again: no second check message
        check, = self.waiting('new', THREAD)
        code, out = self.agent('connector.py', 'inbox', 'painter')
        self.assertIn('counts only when it enters the conversation', out)
        self.assertNotIn('is connected', out)
        code, out = self.agent('send.py', '--to', 'lead@old', 'painter', 'I am here')
        self.assertNotEqual(code, 0)
        self.assertIn('check message has not entered', out)

        self.deliver('new', THREAD, check)
        code, out = self.agent('connector.py', 'connect', 'painter')
        self.assertEqual(code, 0, out)
        self.assertIn('\nCONNECTED. Other machines reach this conversation as painter@new.', out)
        # Both directions, for real.
        code, out = self.agent('send.py', '--to', 'lead@old', 'painter', 'I am here')
        self.assertEqual(code, 0, out)
        self.assertEqual([m['body'] for m in self.waiting('old', 'lead-thread')], ['I am here'])
        answer = self.run_core('old', 'send.py', '--to', 'painter@new', 'lead', 'welcome')
        self.assertEqual(answer.returncode, 0, answer.stdout + answer.stderr)
        self.assertEqual([m['body'] for m in self.waiting('new', THREAD)], ['welcome'])

    def test_an_address_is_taken_over_with_its_messages_and_a_check_read_by_hand_proves_nothing(self):
        store = self.store('new')
        store.snapshot(THREAD, host='codex')
        self.assertEqual(self.agent('connector.py', 'register', 'painter', '--address-only')[0], 0)
        store.add('lead@old', 'waits unseen', to='painter')
        doctor = lambda: self.run_core('new', 'doctor.py', '--offline').stdout  # noqa: E731
        self.assertRegex(doctor(), 'WARN not connected +painter is only an address: 1 message')
        self.assertIn('--take-over', self.stops(3, 'painter'))
        self.stops(4, 'painter', '--take-over')
        self.assertRegex(doctor(), 'WARN not connected +the check message has not entered the conversation painter')
        waiting, check = self.waiting('new', THREAD)
        self.assertEqual(waiting['body'], 'waits unseen')
        store.mark_read(check['id'], THREAD)
        self.stops(4, 'painter')
        self.assertEqual(store.connection(THREAD)['state'], 'checking')
        self.assertIn('already called painter', self.stops(3, 'other-name'))

    def test_a_command_that_runs_in_no_known_conversation_does_not_guess(self):
        store = self.store('new')
        store.snapshot('01a1a4a2-0000-7000-8000-000000ab0123', host='cursor')
        name = store.sessions()[0]['name']
        out = self.run_core('new', 'connector.py', 'connect', 'painter')
        self.assertIn('STOP 3/4', out.stdout)
        out = self.run_core('new', 'connector.py', 'connect', 'painter', '--session', name, '--auto')
        self.assertIn('STOP 4/4', out.stdout)
        self.assertIn('Auto lets the check message in', out.stdout)
        both = self.run_core('new', 'connector.py', 'connect', 'painter', CODEX_THREAD_ID=THREAD, CLAUDE_CODE_SESSION_ID='c-1')
        self.assertIn('one agent started another', both.stdout)

    def test_nothing_is_sent_without_a_connector(self):
        store = self.store('old')
        self.assertIn('not running', connect.why_not(store, 'lead', None, self.root / 'nowhere')[0])
        self.assertEqual(connect.why_not(store, 'lead', None, self.root / 'old'), (None, None))


if __name__ == '__main__':
    unittest.main()
