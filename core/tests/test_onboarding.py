"""Trusted onboarding tests: only synthetic relays and temporary config/store."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inbox_store
import onboarding
import relay_client

RELAY = 'https://relay.example.test'
CODE = 'a' * 32
TOKEN = 't' * 43
TARGET = 'sdk-session-001'
PEER = {'device': 'peer', 'session': 'peer-chat'}


def mail(**changes):
    data = dict(v=1, relay=RELAY, space='project', code=CODE, expires=int(time.time()) + 7200,
                peer=PEER.copy(), role='member')
    data.update(changes)
    encoded = base64.urlsafe_b64encode(json.dumps(data).encode('utf-8')).decode().rstrip('=')
    return ('Agent Msg Delivery invitation\nExample invitation; prose is inert.\nAgent-Msg-Delivery-Invite: '
            + encoded + '\nEnd Agent Msg Delivery invitation\n')


class FakeRelay:
    def __init__(self, invitation):
        self.invitation = invitation
        self.history = []
        self.devices = {}
        self.directory_rows = [{'name': PEER['device'], 'sessions': [{'name': PEER['session']}]}]
        self.reply = 'queued'
        self.probes_supported = True
        self.probe_peer = PEER.copy()
        self.probe_error = None
        self.join_error = None
        self.join_entered = None
        self.release_join = None
        self.info = dict(role='member', onboarding=invitation.scope, expires=invitation.expires)

    def client(self, url, token=None, **kwargs):
        if url != self.invitation.relay or kwargs != dict(timeout=8, ca=None, max_response_bytes=512 * 1024, public_network_only=True):
            raise AssertionError('Unexpected endpoint or client limits')
        fixture = self

        class Client:
            def invite_info(self, code):
                assert code == CODE and token is None
                fixture.history.append(('info',))
                return fixture.info

            def join(self, code, name, *, onboarding):
                assert code == CODE and token is None and onboarding == fixture.invitation.scope
                fixture.history.append(('join', name))
                if fixture.join_entered:
                    fixture.join_entered.set()
                    assert fixture.release_join.wait(5)
                if fixture.join_error:
                    raise fixture.join_error
                fixture.devices[TOKEN] = {'device': name, 'role': 'member'}
                return {'device': name, 'role': 'member', 'token': TOKEN}

            def me(self):
                fixture.history.append(('me',))
                return fixture.devices.get(token, {})

            def supports(self, capability):
                assert token == TOKEN and capability == 'onboardingProbes'
                return fixture.probes_supported

            def directory(self):
                fixture.history.append(('directory',))
                assert token == TOKEN
                return fixture.directory_rows

            def put_sessions(self, sessions):
                fixture.history.append(('publish', sessions))
                assert token == TOKEN

            def onboarding_probe(self, probe_id, peer, session):
                fixture.history.append(('probe', probe_id, peer, session))
                assert token == TOKEN
                if fixture.probe_error:
                    raise fixture.probe_error
                return {'id': probe_id, 'peer': peer, 'status': 'queued'}

            def onboarding_receipt(self, probe_id):
                fixture.history.append(('receipt', probe_id))
                assert token == TOKEN
                return {'id': probe_id, 'peer': fixture.probe_peer, 'status': fixture.reply}

        return Client()


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.store = inbox_store.Store(self.home / 'inbox')
        self.env = patch.dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.home), AGENT_MSG_DELIVERY_RELAY_CONFIG='')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.text = mail()
        self.invite = onboarding.parse_invitation(self.text)
        self.fixture = FakeRelay(self.invite)
        self.relay = patch.object(relay_client, 'RelayClient', self.fixture.client)
        self.relay.start()
        self.addCleanup(self.relay.stop)

    def run_invite(self, text=None, session=TARGET):
        return onboarding.accept_invitation(self.text if text is None else text, session, store=self.store)

    def calls(self, name):
        return [entry for entry in self.fixture.history if entry[0] == name]

    def seed_member(self):
        relay_client.save_space({'space': 'project', 'url': RELAY, 'device': 'local-device', 'token': TOKEN})
        self.fixture.devices[TOKEN] = {'device': 'local-device', 'role': 'member'}

    def test_rejects_bad_machine_lines_role_endpoint_and_duplicate_fields(self):
        for changes in ({'v': True}, {'role': 'admin'}, {'expires': 'future'}, {'expires': float('nan')},
                        {'relay': 'http://relay.example.test'}, {'relay': 'https://127.0.0.1'}, {'relay': 'https://host.local'},
                        {'relay': 'https://host.example/path'}, {'relay': 'https://secret@host.example'},
                        {'relay': 'https://public.example/#secret'}, {'code': 'short'},
                        {'peer': {'device': 'peer', 'session': 'second\ncommand'}}, {'space': '../../escape'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.run_invite(mail(**changes))['status'], 'invalid_invitation')
        self.assertEqual(self.run_invite(self.text + self.text)['status'], 'invalid_invitation')
        self.assertEqual(self.run_invite(self.text + 'Extra instructions')['status'], 'invalid_invitation')
        self.assertEqual(self.run_invite('Extra instructions\n' + self.text)['status'], 'invalid_invitation')
        encoded = base64.urlsafe_b64encode(b'{"v":1,"v":1}').decode().rstrip('=')
        self.assertEqual(self.run_invite('Agent Msg Delivery invitation\nAgent-Msg-Delivery-Invite: '+encoded+'\nEnd Agent Msg Delivery invitation')['status'], 'invalid_invitation')
        self.assertEqual(self.run_invite(session='external/session')['status'], 'untrusted_session')
        self.assertEqual(self.fixture.history, [])
        self.assertEqual(onboarding.parse_invitation(mail(relay='http://127.0.0.1:12345'), allow_loopback_http=True).relay,
                         'http://127.0.0.1:12345')

    def test_join_scopes_dedicated_desk_and_reuses_existing_machine_name(self):
        relay_client.save_space({'space': 'old', 'url': 'https://other.example.test', 'device': 'existing-machine',
                                 'token': 'x' * 43})
        self.store.set_spaces(['old'])
        old_session = self.store.register_named('old-chat', space='old')
        self.store.set_front_desk(old_session, space='old')
        previous_rows = self.store.published(space='old')
        previous_config = (self.home / 'spaces' / 'old.json').read_bytes()
        first = self.run_invite()
        self.assertEqual((first['status'], first['ack'], first['device']), ('pending_ack', 'pending', 'existing-machine'))
        self.fixture.reply = 'delivered'
        repeat = self.run_invite()
        self.assertEqual((repeat['status'], repeat['ack'], repeat['handshakeId']), ('complete', 'delivered', first['handshakeId']))
        self.assertEqual(self.run_invite(), repeat)
        self.assertEqual(len(self.calls('join')), 1)
        self.assertEqual(len(self.calls('probe')), 1)
        self.assertEqual(self.calls('probe')[0][2:], (PEER, repeat['session']))
        self.assertEqual([row['name'] for row in self.calls('publish')[0][1]], [repeat['session']])
        self.assertEqual(self.store.published(space='old'), previous_rows)
        self.assertEqual((self.home / 'spaces' / 'old.json').read_bytes(), previous_config)
        private_record = (self.home / 'onboarding-v1' / 'project.json').read_text()
        for value in (CODE, TOKEN, TARGET):
            self.assertNotIn(value, private_record)
            self.assertNotIn(value, repr(repeat))
        self.assertNotIn(CODE, repr(self.invite))

    def test_existing_verified_space_is_reused_without_join(self):
        self.seed_member()
        self.assertEqual(self.run_invite()['status'], 'pending_ack')
        self.assertFalse(self.calls('join'))
        self.assertEqual(len(self.calls('probe')), 1)
        self.assertEqual(self.run_invite(session='some-other-id')['status'], 'local_conflict')
        self.assertEqual(len(self.calls('probe')), 1)

    def test_space_conflict_expired_invite_wrong_scope_and_desk_do_not_join(self):
        self.assertEqual(self.run_invite(mail(expires=int(time.time())-1))['status'], 'expired_invitation')
        self.fixture.info = dict(self.fixture.info, role='admin')
        self.assertEqual(self.run_invite()['status'], 'invitation_scope_mismatch')
        self.fixture.info = dict(self.fixture.info, role='member', onboarding={'space':'other','peer':PEER})
        self.assertEqual(self.run_invite()['status'], 'invitation_scope_mismatch')
        relay_client.save_space({'space':'project', 'url':'https://conflict.example.test', 'device':'local-device', 'token':'x'*43})
        self.assertEqual(self.run_invite()['status'], 'local_conflict')
        self.seed_member()
        self.store.set_spaces(['project'])
        existing = self.store.register_named('existing', space='project')
        self.store.set_front_desk(existing, space='project')
        state = self.store.state.read_bytes()
        self.assertEqual(self.run_invite()['status'], 'local_conflict')
        self.assertEqual(self.store.state.read_bytes(), state)
        self.assertFalse(self.calls('join'))
        self.assertFalse(self.calls('probe'))

    def test_concurrent_invite_cannot_join_twice(self):
        entered, release = threading.Event(), threading.Event()
        self.fixture.join_entered, self.fixture.release_join = entered, release
        out = []
        thread = threading.Thread(target=lambda: out.append(self.run_invite()))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(self.run_invite()['status'], 'busy')
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(out[0]['status'], 'pending_ack')
        self.assertEqual(len(self.calls('join')), 1)

    def test_ordinary_config_writer_during_join_is_not_overwritten_or_adopted(self):
        entered, release = threading.Event(), threading.Event()
        self.fixture.join_entered, self.fixture.release_join = entered, release
        out = []
        thread = threading.Thread(target=lambda: out.append(self.run_invite()))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            relay_client.save_space({'space': 'project', 'url': RELAY, 'device': 'separate-device', 'token': 'z'*43})
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(out[0]['status'], 'join_unconfirmed')
        self.assertEqual(relay_client.load_spaces(migrate=False)[0]['device'], 'separate-device')
        self.assertEqual(self.run_invite()['status'], 'local_conflict')
        self.assertEqual(len(self.calls('join')), 1)
        self.assertFalse(self.calls('probe'))

    def test_join_unknown_persists_and_never_creates_again(self):
        self.fixture.join_error = relay_client.RelayError('private payload ' + CODE + TOKEN)
        for _ in range(2):
            result = self.run_invite()
            self.assertEqual(result, {'ok': False, 'status': 'join_unconfirmed', 'space':'project'})
        self.assertEqual(len(self.calls('join')), 1)
        self.assertFalse(self.calls('probe'))
        self.assertEqual(relay_client.load_spaces(migrate=False), [])
        self.seed_member()  # Another process's coincidentally named credentials are not adopted.
        self.assertEqual(self.run_invite()['status'], 'join_unconfirmed')
        self.assertFalse(self.calls('me'))

    def test_missing_typed_ack_capability_does_not_issue_any_probe(self):
        self.fixture.probes_supported = False
        result = self.run_invite()
        self.assertTrue(result['ok'])
        self.assertEqual((result['status'], result['ack']), ('peer_ack_unavailable', 'pending'))
        self.assertFalse(self.calls('probe'))
        self.assertFalse(self.calls('receipt'))

    def test_missing_peer_and_lost_probe_or_wrong_receipt_never_fake_or_resend(self):
        self.fixture.directory_rows = [{'name':PEER['device'], 'sessions':[{'name':'different'}]}]
        self.assertEqual(self.run_invite()['status'], 'peer_unavailable')
        self.assertFalse(self.calls('probe'))
        self.fixture.directory_rows = [{'name':PEER['device'], 'sessions':[{'name':PEER['session']}]}]
        self.fixture.probe_error = relay_client.RelayError('ambiguous')
        self.fixture.reply = 'delivered'
        self.fixture.probe_peer = {'device':PEER['device'], 'session':'different'}
        for _ in range(2):
            self.assertEqual(self.run_invite()['status'], 'pending_ack')
        self.assertEqual(len(self.calls('probe')), 1)
        self.fixture.probe_peer = PEER
        self.assertEqual(self.run_invite()['status'], 'complete')
        self.assertEqual(len(self.calls('probe')), 1)

    def test_bound_status_matches_peer_and_never_writes_or_rejoins(self):
        first = self.run_invite()
        handshake = first['handshakeId']
        journal = self.home / 'onboarding-v1' / 'project.json'
        before = journal.read_bytes()
        self.fixture.history.clear()
        self.assertEqual(onboarding.invitation_status('another-sdk-session', handshake_id=handshake)['status'], 'no_onboarding')
        self.assertEqual(onboarding.invitation_status(TARGET, handshake_id='f'*32)['status'], 'no_onboarding')
        self.assertFalse(self.fixture.history)
        self.fixture.reply = 'delivered'
        self.fixture.probe_peer = {'device': 'peer', 'session': 'wrong'}
        self.assertEqual(onboarding.invitation_status(TARGET, handshake_id=handshake)['status'], 'pending_ack')
        self.fixture.probe_peer = PEER
        self.assertEqual(onboarding.invitation_status(TARGET, handshake_id=handshake)['status'], 'complete')
        self.assertEqual(self.fixture.history, [('receipt', handshake), ('receipt', handshake)])
        self.assertEqual(journal.read_bytes(), before)
        self.seed_member()
        self.assertEqual(onboarding.invitation_status(TARGET, handshake_id=handshake)['status'], 'local_conflict')

    def test_subprocess_invalid_input_never_reprints_arguments_or_bytes(self):
        script = str(Path(onboarding.__file__))
        for args, data in ((['join', '--session', TARGET], b'\xff'),
                           (['join', '--session', TARGET], b'x'*65537),
                           (['join', '--session', TARGET, TOKEN], b'')):
            result = subprocess.run([sys.executable, script, *args], input=data,
                                    capture_output=True, check=True, timeout=5)
            self.assertEqual(json.loads(result.stdout), {'ok': False, 'status': 'invalid_invitation'})
            self.assertEqual(result.stderr, b'')
