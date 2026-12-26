"""Two simulated machines ("mac" and "win", each its own AGENT_MSG_DELIVERY_HOME) talking through a real relay process.
Everything runs as the user would run it: relay.py serve, connector.py join/run, send.py. Run from core/:
    python3 -m unittest tests.test_relay_e2e
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
RELAY = CORE.parent / 'server' / 'relay' / 'relay.py'
sys.path.insert(0, str(CORE))
from inbox_store import Store  # noqa: E402

MAC_THREAD = '01a1a4a2-0000-7000-8000-0000004a6b8c'
WIN_THREAD = '01a1a4a2-0000-7000-8000-0000000f12ab'


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class TwoMachines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = root / 'relay.db'
        self.port = free_port()
        self.url = 'http://127.0.0.1:%d' % self.port
        self.relay = None
        self.start_relay()
        self.homes = {'mac': root / 'mac', 'win': root / 'win'}
        for name, thread, session in (('mac', MAC_THREAD, 'claude-4a6b8c'), ('win', WIN_THREAD, 'codex-0f12ab')):
            store = self.store(name)
            store.snapshot(thread, host='claude' if name == 'mac' else 'codex')
            store.rename(thread, session)
            self.ok(self.connector(name, 'join', '--relay', self.url, '--invite', self.invite(), '--name', name))
            self.ok(self.connector(name, 'share', session))  # an automatic name is local only until shared
            self.ok(self.connector(name, 'run', '--once'))  # publishes its sessions

    def tearDown(self):
        self.stop_relay()
        self.tmp.cleanup()

    # --- helpers -----------------------------------------------------------------------------------------------
    def start_relay(self):
        self.relay = subprocess.Popen([sys.executable, str(RELAY), 'serve', '--db', str(self.db), '--port', str(self.port)],
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.url + '/v1/health', timeout=1).read()
                return
            except OSError:
                time.sleep(0.05)
        raise AssertionError('relay did not start')

    def stop_relay(self):
        if self.relay and self.relay.poll() is None:
            self.relay.terminate()
            self.relay.wait(10)
        if self.relay:
            self.relay.stdout.close()

    def invite(self):
        return subprocess.run([sys.executable, str(RELAY), 'invite', '--db', str(self.db)], capture_output=True,
                              encoding='utf-8', check=True).stdout.strip()

    def env(self, name):
        return dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.homes[name]), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                    AGENT_INBOX_RUNTIME=str(self.homes[name] / 'inbox'), POC_RUNTIME_DIR='', AGENT_MSG_DELIVERY_RELAY_CONFIG='')

    def store(self, name):
        return Store(str(self.homes[name] / 'inbox'))

    def run_py(self, name, script, *args):
        return subprocess.run([sys.executable, str(CORE / script), *args], env=self.env(name), capture_output=True,
                              encoding='utf-8', timeout=60)

    def connector(self, name, *args):
        return self.run_py(name, 'connector.py', *args)

    def send(self, name, *args):
        return self.run_py(name, 'send.py', '--one-way', *args)  # no connector runs here

    def ok(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def messages(self, name):
        store = self.store(name)
        with store._locked():
            return store._load()[0]

    # --- tests -------------------------------------------------------------------------------------------------
    def test_join_keeps_the_token_private(self):
        cfg = self.homes['mac'] / 'relay.json'
        self.assertEqual(json.loads(cfg.read_text())['device'], 'mac')
        if sys.platform != 'win32':
            self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
        out = self.connector('mac', 'join', '--relay', self.url, '--invite', self.invite(), '--name', 'mac2')
        self.assertEqual(out.returncode, 1)  # already joined; needs --force

    def test_directory_and_list_all_show_the_other_machine(self):
        out = self.ok(self.connector('mac', 'directory'))
        self.assertIn('claude-4a6b8c@mac', out)
        self.assertIn('codex-0f12ab@win', out)
        out = self.ok(self.send('mac', '--list', '--all'))
        self.assertIn('codex-0f12ab@win (other machine)', out)
        self.assertNotIn('claude-4a6b8c@mac', out)

    def test_message_with_attachment_arrives_in_the_right_session_once(self):
        note = Path(self.tmp.name) / 'notes.md'
        note.write_text('review 中文 notes\n', encoding='utf-8')
        out = self.ok(self.send('mac', '--to', 'codex-0f12ab@win', '--file', str(note), 'claude-review', 'please look'))
        msg_id = out.split()[0]
        self.assertEqual(self.messages('win'), [])  # nothing until win's connector takes it
        self.assertIn('took 1 message', self.ok(self.connector('win', 'run', '--once')))
        msgs = self.messages('win')
        self.assertEqual(len(msgs), 1)
        m = msgs[0]
        self.assertEqual((m['origin']['remoteId'], m['sender'], m['to'], m['body']), (msg_id, 'claude-review@mac', WIN_THREAD, 'please look'))
        self.assertNotEqual(m['id'], msg_id)
        self.assertEqual(m['origin']['device'], 'mac')
        att = m['attachments'][0]
        self.assertEqual(att['name'], 'notes.md')
        data = Path(att['path']).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), hashlib.sha256(note.read_bytes()).hexdigest())
        # The relay deleted it after the ack, so a second run takes nothing.
        self.assertIn('took 0 message', self.ok(self.connector('win', 'run', '--once')))
        self.assertEqual(len(self.messages('win')), 1)
        self.assertEqual(self.messages('mac'), [])

    def test_a_retry_after_a_lost_ack_adds_nothing(self):
        self.ok(self.send('win', '--to', 'claude-4a6b8c@mac', 'codex', 'done'))
        kept = [json.loads(line) for line in (self.homes['win'] / 'sent.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(m['sender'], m['to'], m['body']) for m in kept], [('codex', 'claude-4a6b8c@mac', 'done')])
        self.assertTrue(kept[0]['relay'] and kept[0]['space'], 'which space it went through')
        sys.path.insert(0, str(CORE))
        import connector
        import relay_client
        # Take the message into mac's inbox without acknowledging it, as if the connector died before the ack.
        client = relay_client.RelayClient(self.url, json.loads((self.homes['mac'] / 'relay.json').read_text())['token'])
        pending = client.inbox()
        self.assertEqual(len(pending), 1)
        first = connector.deliver(self.store('mac'), pending[0], 'mac')
        self.assertFalse(first.get('duplicate'))
        self.assertIn('took 1 message', self.ok(self.connector('mac', 'run', '--once')))  # relay sends it again
        self.assertEqual(len(self.messages('mac')), 1)
        self.assertEqual(client.inbox(), [])

    def test_sending_to_this_machine_by_its_name_stays_local(self):
        out = self.ok(self.send('mac', '--to', 'claude-4a6b8c@mac', 'me', 'note to self'))
        self.assertNotIn('relayed', out)
        self.assertEqual(self.messages('mac')[0]['body'], 'note to self')

    def test_unknown_targets_are_refused_with_the_known_names(self):
        out = self.send('mac', '--to', 'nope@win', 'x', 'y')
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('known: codex-0f12ab', out.stderr)
        out = self.send('mac', '--to', 'codex-0f12ab@nowhere', 'x', 'y')
        self.assertIn("no device named 'nowhere'", out.stderr)

    def test_messages_wait_on_the_relay_while_a_machine_is_away_and_survive_a_relay_restart(self):
        self.ok(self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'while you were away'))
        self.stop_relay()
        out = self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'relay down')
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('cannot reach the relay', out.stderr)
        self.start_relay()
        self.ok(self.connector('win', 'run', '--once'))
        self.assertEqual([m['body'] for m in self.messages('win')], ['while you were away'])

    def test_running_connector_picks_up_a_message_within_seconds(self):
        proc = subprocess.Popen([sys.executable, str(CORE / 'connector.py'), 'run', '--wait', '10'], env=self.env('win'),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8')
        try:
            time.sleep(1.0)
            t = time.time()
            self.ok(self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'live'))
            while time.time() - t < 15 and not self.messages('win'):
                time.sleep(0.1)
            self.assertEqual([m['body'] for m in self.messages('win')], ['live'])
            self.assertLess(time.time() - t, 8)
        finally:
            proc.terminate()
            proc.wait(10)
            proc.stdout.close()

    def test_service_mode_runs_once_per_machine_survives_the_relay_going_away_and_stops_when_asked(self):
        proc = subprocess.Popen([sys.executable, str(CORE / 'connector.py'), 'run', '--service', '--wait', '1'],
                                env=self.env('win'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 10
            while time.time() < deadline and not self.connector('win', 'autostart', 'status').stdout.startswith('connector: running'):
                time.sleep(0.1)
            second = self.connector('win', 'run')
            self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
            self.assertIn('another connector is already running', second.stderr)
            self.ok(self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'while serviced'))
            deadline = time.time() + 10
            while time.time() < deadline and not self.messages('win'):
                time.sleep(0.1)
            self.assertEqual([m['body'] for m in self.messages('win')], ['while serviced'])
            # The relay goes away and comes back (a reboot on that side): the connector keeps trying, then carries on.
            self.stop_relay()
            time.sleep(2)
            self.start_relay()
            self.ok(self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'after the relay restart'))
            deadline = time.time() + 40
            while time.time() < deadline and len(self.messages('win')) < 2:
                time.sleep(0.2)
            self.assertEqual(len(self.messages('win')), 2)
            self.assertIn('asked the connector to stop', self.connector('win', 'stop').stdout)
            self.assertEqual(proc.wait(30), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        logged = (self.homes['win'] / 'connector.log').read_text()
        self.assertIn('connector for win', logged)
        self.assertIn('stopped (connector.py stop)', logged)

    def test_a_revoked_machine_is_cut_off(self):
        subprocess.run([sys.executable, str(RELAY), 'revoke', '--db', str(self.db), 'win'], check=True, capture_output=True)
        out = self.send('win', '--to', 'claude-4a6b8c@mac', 'codex', 'hi')
        self.assertIn('401', out.stderr)
        out = self.send('mac', '--to', 'codex-0f12ab@win', 'claude', 'hi')
        self.assertIn("no device named 'win'", out.stderr)

    def test_display_name_is_shown_next_to_the_machine_and_replies_still_work(self):
        out = self.ok(self.connector('win', 'set-name', "Alex's PC"))
        self.assertIn("is now shown as: Alex's PC", out)
        self.assertIn("device:  win (Alex's PC)", self.ok(self.connector('win', 'status')))
        self.assertIn('"Alex\'s PC"', self.ok(self.connector('mac', 'directory')))
        self.assertIn('codex-0f12ab@win (other machine "Alex\'s PC")', self.ok(self.send('mac', '--list', '--all')))
        self.ok(self.send('win', '--to', 'claude-4a6b8c@mac', 'codex-0f12ab', 'hi'))
        self.ok(self.connector('mac', 'run', '--once'))
        m = self.messages('mac')[0]
        self.assertEqual(m['sender'], "codex-0f12ab@win (Alex's PC)")
        self.assertEqual(m['origin']['displayName'], "Alex's PC")
        # Replying to the sender exactly as shown works: the label is dropped from the address.
        self.ok(self.send('mac', '--to', m['sender'], 'claude', 'reply'))
        self.ok(self.connector('win', 'run', '--once'))
        self.assertEqual([x['body'] for x in self.messages('win')], ['reply'])

    def test_leave_forgets_the_token_and_the_next_machine_becomes_admin(self):
        self.assertIn('role:    admin', self.ok(self.connector('mac', 'status')))  # relay.py before roles: oldest = admin
        self.assertIn('role:    member', self.ok(self.connector('win', 'status')))
        self.assertIn('[admin]', self.ok(self.connector('win', 'directory')).split('claude-4a6b8c@mac')[1].split('\n')[0])
        out = self.connector('win', 'kick', 'mac')
        self.assertEqual(out.returncode, 1)
        self.assertIn('only the relay', out.stderr)
        self.ok(self.send('win', '--to', 'claude-4a6b8c@mac', 'codex', 'you will not read this'))
        self.assertIn('mac left', self.ok(self.connector('mac', 'leave')))
        self.assertFalse((self.homes['mac'] / 'relay.json').exists())
        self.assertIn('not joined a relay', self.connector('mac', 'status').stderr)
        self.assertIn('role:    admin', self.ok(self.connector('win', 'status')))
        self.assertIn("no device named 'mac'", self.send('win', '--to', 'claude-4a6b8c@mac', 'codex', 'hi').stderr)

    def test_the_admin_machine_can_kick_another(self):
        self.assertIn('win was removed', self.ok(self.connector('mac', 'kick', 'win')))
        out = self.connector('win', 'run', '--once')
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('401', out.stderr)
        self.assertNotIn('@win', self.ok(self.connector('mac', 'directory')))

    def test_a_damaged_attachment_still_delivers_the_text(self):
        import connector
        bad = {'id': 'e1e2e3e4e5e6', 'from': 'win', 'to': 'claude-4a6b8c', 'sender': 'codex', 'body': 'see file',
               'attachments': [{'name': 'a.md', 'data': 'aGk=', 'sha256': '0' * 64}]}
        stored = connector.deliver(self.store('mac'), bad, 'mac')
        self.assertEqual(stored['attachments'] if 'attachments' in stored else [], [])
        self.assertIn('could not keep some attached files', stored['body'])
        self.assertEqual(stored['to'], MAC_THREAD)

    def test_plain_http_is_refused_for_remote_relays(self):
        out = self.connector('win', 'join', '--force', '--relay', 'http://relay.example.com', '--invite', 'x', '--name', 'w')
        self.assertEqual(out.returncode, 1)
        self.assertIn('must be https', out.stderr)



@unittest.skipUnless(shutil.which('openssl'), 'needs the openssl command to make a test certificate')
class PinnedTLS(unittest.TestCase):
    """The relay serving HTTPS itself with a self-signed certificate, which clients pin by fingerprint."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cert, key = root / 'cert.pem', root / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=localhost',
                        '-keyout', str(key), '-out', str(self.cert), '-extensions', 'san', '-config', str(self._conf(root))],
                       check=True, capture_output=True)
        self.db, self.port = root / 'relay.db', free_port()
        self.url = 'https://localhost:%d' % self.port
        self.proc = subprocess.Popen([sys.executable, str(RELAY), 'serve', '--db', str(self.db), '--port', str(self.port),
                                      '--tls-cert', str(self.cert), '--tls-key', str(key)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.home = root / 'mac'
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', self.port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)

    @staticmethod
    def _conf(root):
        conf = root / 'openssl.cnf'
        conf.write_text('[req]\ndistinguished_name=dn\n[dn]\n[san]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n')
        return conf

    def tearDown(self):
        self.proc.terminate()
        self.proc.wait(10)
        self.tmp.cleanup()

    def connector(self, *args):
        env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.home), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                   AGENT_INBOX_RUNTIME=str(self.home / 'inbox'), AGENT_MSG_DELIVERY_RELAY_CONFIG='')
        return subprocess.run([sys.executable, str(CORE / 'connector.py'), *args], env=env, capture_output=True,
                              encoding='utf-8', timeout=60)

    def invite_line(self):
        return subprocess.run([sys.executable, str(RELAY), 'invite', '--db', str(self.db), '--url', self.url,
                               '--cert', str(self.cert)], capture_output=True, encoding='utf-8', check=True).stdout.split()

    def test_join_pins_the_certificate_and_later_calls_use_it(self):
        line = self.invite_line()
        code, fp = line[line.index('--invite') + 1], line[line.index('--cert-sha256') + 1]
        out = self.connector('join', '--relay', self.url, '--invite', code, '--cert-sha256', fp, '--name', 'mac')
        self.assertEqual(out.returncode, 0, out.stderr)
        cfg = json.loads((self.home / 'relay.json').read_text())
        self.assertIn('BEGIN CERTIFICATE', cfg['ca'])
        out = self.connector('status')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('device:  mac', out.stdout)

    def test_a_wrong_fingerprint_is_refused_before_sending_the_invite(self):
        line = self.invite_line()
        code = line[line.index('--invite') + 1]
        out = self.connector('join', '--relay', self.url, '--invite', code, '--cert-sha256', 'ab' * 32, '--name', 'mac')
        self.assertEqual(out.returncode, 1)
        self.assertIn('does not match', out.stderr)
        self.assertFalse((self.home / 'relay.json').exists())

    def test_without_a_pin_the_self_signed_certificate_is_not_trusted(self):
        line = self.invite_line()
        code = line[line.index('--invite') + 1]
        out = self.connector('join', '--relay', self.url, '--invite', code, '--name', 'mac')
        self.assertEqual(out.returncode, 1)
        self.assertIn('CERTIFICATE_VERIFY_FAILED', out.stderr)


class TwoSpaces(unittest.TestCase):
    """mac is in two spaces (two relays): "a" with win, and "b" with another machine that is also called win.
    Each space sees only what mac shares there, and its messages land and are answered in that space."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.relays = {}
        for space in ('a', 'b'):
            port = free_port()
            db = root / ('%s.db' % space)
            proc = subprocess.Popen([sys.executable, str(RELAY), 'serve', '--db', str(db), '--port', str(port)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            url = 'http://127.0.0.1:%d' % port
            for _ in range(100):
                try:
                    urllib.request.urlopen(url + '/v1/health', timeout=1).read()
                    break
                except OSError:
                    time.sleep(0.05)
            self.relays[space] = (proc, url, db)
        self.homes = {n: root / n for n in ('mac', 'wina', 'winb')}
        mac = self.store('mac')
        mac.snapshot(MAC_THREAD, host='claude')
        mac.rename(MAC_THREAD, 'claude-4a6b8c')
        mac.snapshot('01a1a4a2-0000-7000-8000-0000000b0b0b', host='codex')
        mac.rename('01a1a4a2-0000-7000-8000-0000000b0b0b', 'review')
        for home, space, thread, session in (('wina', 'a', WIN_THREAD, 'codex-0f12ab'),
                                             ('winb', 'b', '01a1a4a2-0000-7000-8000-0000000c0c0c', 'agy-ext')):
            store = self.store(home)
            store.snapshot(thread, host='codex')
            store.rename(thread, session)
            self.ok(self.connector(home, 'join', '--relay', self.relays[space][1], '--invite', self.invite(space), '--name', 'win'))
            self.ok(self.connector(home, 'share', session))
            self.ok(self.connector(home, 'run', '--once'))
        for space in ('a', 'b'):
            self.ok(self.connector('mac', 'join', '--relay', self.relays[space][1], '--invite', self.invite(space),
                                   '--name', 'mac', '--space', space))
        self.ok(self.connector('mac', 'share', 'claude-4a6b8c', '--space', 'a'))
        self.ok(self.connector('mac', 'describe', 'claude-4a6b8c', 'works on project a'))
        self.ok(self.connector('mac', 'share', 'review', '--space', 'b'))
        self.ok(self.connector('mac', 'run', '--once'))

    def tearDown(self):
        for proc, _, _ in self.relays.values():
            proc.terminate()
            proc.wait(10)
        self.tmp.cleanup()

    def invite(self, space):
        return subprocess.run([sys.executable, str(RELAY), 'invite', '--db', str(self.relays[space][2])],
                              capture_output=True, encoding='utf-8', check=True).stdout.strip()

    def env(self, name):
        return dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.homes[name]), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                    AGENT_INBOX_RUNTIME=str(self.homes[name] / 'inbox'), POC_RUNTIME_DIR='', AGENT_MSG_DELIVERY_RELAY_CONFIG='')

    def store(self, name):
        return Store(str(self.homes[name] / 'inbox'))

    def run_py(self, name, script, *args):
        return subprocess.run([sys.executable, str(CORE / script), *args], env=self.env(name), capture_output=True,
                              encoding='utf-8', timeout=60)

    def connector(self, name, *args):
        return self.run_py(name, 'connector.py', *args)

    def send(self, name, *args):
        return self.run_py(name, 'send.py', '--one-way', *args)  # no connector runs here

    def ok(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def messages(self, name):
        store = self.store(name)
        with store._locked():
            return store._load()[0]

    def test_each_space_sees_only_what_is_shared_there(self):
        self.assertIn('claude-4a6b8c@mac', self.ok(self.send('wina', '--list', '--all')))
        self.assertNotIn('review@mac', self.ok(self.send('wina', '--list', '--all')))
        out = self.ok(self.send('winb', '--list', '--all'))
        self.assertIn('review@mac', out)
        self.assertNotIn('codex-0f12ab', out)  # the other space's machine
        # (b also lists claude-4a6b8c: it is the machine's front desk, which b borrows; see the store tests)
        spaces = self.ok(self.connector('mac', 'spaces'))
        self.assertIn('a ', spaces)
        self.assertIn('b ', spaces)
        self.assertTrue((self.homes['mac'] / 'relay.json').exists())  # the first space, for older code

    def test_messages_land_per_space_and_replies_go_back_the_same_way(self):
        self.ok(self.send('wina', '--to', 'claude-4a6b8c@mac', 'codex-0f12ab', 'from a'))
        self.ok(self.send('winb', '--to', 'review@mac', 'agy-ext', 'from b'))
        self.ok(self.connector('mac', 'run', '--once'))
        got = {m['body']: m for m in self.messages('mac')}
        self.assertEqual(got['from a']['sender'], 'codex-0f12ab@win.a')
        self.assertEqual(got['from a']['origin']['space'], 'a')
        self.assertEqual((got['from b']['sender'], got['from b']['toName']), ('agy-ext@win.b', 'review'))
        # "win" is a machine in both spaces: the address must say which.
        out = self.send('mac', '--to', 'codex-0f12ab@win', 'claude-4a6b8c', 'which one?')
        self.assertIn('codex-0f12ab@win.a or codex-0f12ab@win.b', out.stderr)
        self.ok(self.send('mac', '--to', got['from a']['sender'], 'claude-4a6b8c', 'answer through a'))
        self.ok(self.connector('wina', 'run', '--once'))
        self.assertEqual([m['body'] for m in self.messages('wina')], ['answer through a'])
        self.assertEqual(self.messages('winb'), [])

    def test_a_space_can_have_its_own_front_desk_and_leaving_one_keeps_the_other(self):
        self.ok(self.connector('mac', 'front-desk', 'review', '--space', 'b'))
        self.ok(self.connector('mac', 'run', '--once'))
        out = self.ok(self.send('winb', '--list', '--all'))
        self.assertIn('review@mac', out)
        self.assertNotIn('claude-4a6b8c', out)  # b has its own desk now: the machine's default is not there
        self.assertIn('in b: review', self.ok(self.connector('mac', 'sessions')))
        self.assertIn('several spaces', self.connector('mac', 'share', 'review').stderr)  # which space?
        self.assertIn('left', self.ok(self.connector('mac', 'leave', '--space', 'a')))
        self.assertEqual(self.ok(self.connector('mac', 'spaces')).split()[0], 'b')
        self.assertEqual(json.loads((self.homes['mac'] / 'relay.json').read_text())['space'], 'b')
        self.ok(self.send('winb', '--to', 'review@mac', 'agy-ext', 'still here'))
        self.ok(self.connector('mac', 'run', '--once'))
        self.assertEqual(self.messages('mac')[-1]['sender'], 'agy-ext@win')  # one space again: no space part


if __name__ == '__main__':
    unittest.main()
