"""Regression coverage for reviewed routing, relay ingestion and recovery boundaries."""
import base64
import hashlib
import json
import os
import runpy
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import connector  # noqa: E402
import relay_client as relay  # noqa: E402
from inbox_store import Refused, Store, SUBMITTING_TTL  # noqa: E402


class ReviewCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.store = Store(self.home / 'inbox')
        env = patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': str(self.home), 'AGENT_INBOX_RUNTIME': str(self.store.root),
                                      'AGENT_MSG_DELIVERY_RELAY_CONFIG': '', 'AGENT_MSG_DELIVERY_NO_NOTIFY': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.a = {'space': 'a', 'url': 'https://relay-a.test', 'device': 'local-a', 'token': 'test-token-a', 'joinedAt': 1}
        self.b = {'space': 'b', 'url': 'https://relay-b.test', 'device': 'local-b', 'token': 'test-token-b', 'joinedAt': 2}
        self.store.snapshot('sender-a')
        self.store.snapshot('sender-b')
        self.store.snapshot('sender-c')

    def messages(self):
        return json.loads(self.store.inbox.read_text(encoding='utf-8')) if self.store.inbox.exists() else []

    def configure(self, configs):
        for cfg in configs:
            relay.save_space(cfg)
        self.store.set_spaces([c['space'] for c in configs])

    def send(self, to):
        with patch.object(sys, 'argv', ['send.py', '--to', to, 'writer', 'one message']):
            runpy.run_path(str(CORE / 'send.py'), run_name='__main__')

    def test_explicit_local_address_uses_the_selected_space_desk(self):
        self.configure([self.a, dict(self.b, device='local-a')])
        self.store.set_front_desk('sender-a', space='a')
        self.store.set_front_desk('sender-b', space='b')
        with patch.object(relay.RelayClient, 'for_space', side_effect=AssertionError('local route must not use network')):
            self.send('@local-a.b')
        self.assertEqual(self.messages()[-1]['to'], 'sender-b')
        self.assertEqual(self.messages()[-1]['body'], 'one message')
        with self.assertRaisesRegex(SystemExit, 'in several spaces'):
            self.send('@local-a')

    def test_local_and_remote_machine_ambiguity_refuses_send(self):
        self.configure([self.a, self.b])
        directory = Mock()
        directory.directory.return_value = [{'name': 'local-a'}]
        with patch.object(relay.RelayClient, 'for_space', return_value=directory):
            with self.assertRaisesRegex(SystemExit, 'in several spaces'):
                self.send('@local-a')
        self.assertEqual(self.messages(), [])

    def test_unavailable_space_cannot_silently_reroute_an_unqualified_send(self):
        self.configure([self.a, self.b])
        directory = Mock()
        directory.directory.side_effect = relay.RelayError('offline')
        with patch.object(relay.RelayClient, 'for_space', return_value=directory):
            with self.assertRaisesRegex(SystemExit, 'name the space explicitly'):
                self.send('@local-a')
        self.assertEqual(self.messages(), [])

    @staticmethod
    def attachment(name, content):
        return dict(name=name, data=base64.b64encode(content).decode(), sha256=hashlib.sha256(content).hexdigest(), size=len(content))

    @staticmethod
    def remote(**overrides):
        message = {'id': '0123456789ab', 'from': 'remote', 'sender': 'writer', 'to': '', 'body': 'hello'}
        message.update(overrides)
        return message

    def test_bad_attachment_does_not_lose_good_ones_or_block_next_message(self):
        self.configure([self.a])
        self.store.set_front_desk('sender-a', space='a')
        good = [self.attachment('notes.txt', b'left'), self.attachment('Notes.txt', b'right')]
        missing = {'name': 'missing.txt', 'size': 0}
        null = {'name': 'null.txt', 'size': 0, 'data': None}
        corrupt = {'name': 'corrupt.txt', 'size': 0, 'data': '?'}
        wire = self.remote(attachments=[good[0], missing, null, corrupt, good[1]])
        client = Mock()
        client.inbox.return_value = [wire, self.remote(id='0123456789cd', body='second message')]
        with patch.object(connector, 'announce'):
            self.assertEqual(connector.take(self.store, client, self.a, 0, False), 2)
        old, new = self.messages()
        self.assertEqual([Path(f['path']).read_bytes() for f in old['attachments']], [b'left', b'right'])
        self.assertEqual([f['sha256'] for f in old['attachments']], [f['sha256'] for f in good])
        self.assertEqual(len({f['name'].casefold() for f in old['attachments']}), 2)
        self.assertTrue(all(name in old['body'] for name in ('missing.txt', 'null.txt', 'corrupt.txt')))
        self.assertEqual(new['body'], 'second message')
        client.ack.assert_called_once_with([wire['id'], '0123456789cd'])

    def test_poll_return_discards_replaced_or_removed_binding_without_local_write_or_ack(self):
        for field, value in (('url', 'https://replacement.test'), ('device', 'different-device'),
                             ('token', 'different-token'), (None, None)):
            with self.subTest(field=field):
                self.configure([self.a])
                original = Mock()
                stopped = threading.Event()

                def poll(**kwargs):
                    # Simulate the local config writer or worker manager while the poll is pending.
                    self.assertTrue(connector.SPACE_TRANSITION_LOCK.acquire(blocking=False))
                    try:
                        if field is None:
                            relay.forget_space('a')
                        else:
                            relay.save_space(dict(self.a, **{field: value}))
                    finally:
                        connector.SPACE_TRANSITION_LOCK.release()
                    return [self.remote()]

                original.inbox.side_effect = poll
                self.assertEqual(connector.take(self.store, original, self.a, 1, False, stopped), 0)
                self.assertTrue(stopped.is_set())
                self.assertEqual(self.messages(), [])
                original.ack.assert_not_called()

    def test_revalidates_each_commit_and_ack_without_routing_rest_of_page(self):
        self.configure([self.a])
        self.store.set_front_desk('sender-a', space='a')
        client = Mock()
        first = self.remote()
        client.inbox.return_value = [first, self.remote(id='0123456789cd')]

        def replace_after_committed(_store, _message):
            relay.save_space(dict(self.a, url='https://replacement.test'))
            self.store.set_front_desk('sender-b', space='a')

        with patch.object(connector, 'announce', side_effect=replace_after_committed):
            self.assertEqual(connector.take(self.store, client, self.a, 1, False), 1)
        received = [entry for entry in self.messages() if (entry.get('origin') or {}).get('remoteId')]
        self.assertEqual([(entry['to'], entry['origin']['remoteId']) for entry in received], [('sender-a', first['id'])])
        client.ack.assert_not_called()

    def test_checks_binding_again_after_attachment_staging(self):
        self.configure([self.a])
        self.store.set_front_desk('sender-a', space='a')
        client = Mock()
        client.inbox.return_value = [self.remote(attachments=[self.attachment('notes.txt', b'abc')])]
        stage = connector.stage_relay_attachments

        def replaced_while_staging(*args):
            prepared = stage(*args)
            relay.save_space(dict(self.a, token='replacement-token'))
            return prepared

        with patch.object(connector, 'stage_relay_attachments', side_effect=replaced_while_staging):
            self.assertEqual(connector.take(self.store, client, self.a, 1, False), 0)
        self.assertEqual(self.messages(), [])
        client.ack.assert_not_called()

    def test_stopped_worker_cannot_commit_if_authoritative_binding_is_unchanged(self):
        self.configure([self.a])
        client = Mock()
        stopping = threading.Event()

        def poll(**kwargs):
            with connector.SPACE_TRANSITION_LOCK:
                stopping.set()
            return [self.remote()]

        client.inbox.side_effect = poll
        self.assertEqual(connector.take(self.store, client, self.a, 1, False, stopping), 0)
        self.assertEqual(self.messages(), [])
        client.ack.assert_not_called()

    def test_unchanged_relay_acknowledges_original_id_without_holding_transition_lock(self):
        self.configure([self.a])
        self.store.set_front_desk('sender-a', space='a')
        client = Mock()
        wire = self.remote()
        client.inbox.return_value = [wire]

        def ack(ids):
            self.assertTrue(connector.SPACE_TRANSITION_LOCK.acquire(blocking=False))
            connector.SPACE_TRANSITION_LOCK.release()
            self.assertEqual(ids, [wire['id']])

        client.ack.side_effect = ack
        with patch.object(connector, 'announce'):
            self.assertEqual(connector.take(self.store, client, self.a, 1, False), 1)
        client.ack.assert_called_once_with([wire['id']])
        self.assertEqual(self.messages()[0]['to'], 'sender-a')

    def test_same_wire_id_in_two_spaces_does_not_collapse_and_retry_acks_original_id(self):
        self.configure([self.a, self.b])
        self.store.set_front_desk('sender-a', space='a')
        self.store.set_front_desk('sender-b', space='b')
        clients = [Mock(), Mock()]
        for client, cfg in zip(clients, [self.a, self.b]):
            client.inbox.return_value = [self.remote(body=cfg['space'])]
        with patch.object(connector, 'announce'):
            for client, cfg in zip(clients, [self.a, self.b]):
                self.assertEqual(connector.take(self.store, client, cfg, 0, True), 1)
                self.assertEqual(connector.take(self.store, client, cfg, 0, True), 1)
        a, b = [m for m in self.messages() if m.get('origin')]
        self.assertNotEqual(a['id'], b['id'])
        self.assertEqual([m['origin']['remoteId'] for m in (a, b)], ['0123456789ab'] * 2)
        self.assertEqual([a['to'], b['to']], ['sender-a', 'sender-b'])
        for client in clients:
            self.assertEqual([call.args for call in client.ack.call_args_list], [(['0123456789ab'],)] * 2)

    def test_legacy_relay_record_is_adopted_lazily_without_changing_local_id(self):
        self.configure([self.a, self.b])
        self.store.set_front_desk('sender-a', space='a')
        wire = self.remote()
        old = self.store.add('writer@remote', 'hello', to='sender-a', msg_id=wire['id'],
                             origin={'device': 'remote', 'sender': 'writer', 'to': '@local-a', 'space': 'a'})
        self.store.rename_configured_space('a', 'renamed')
        retry = connector.deliver(self.store, wire, 'local-a', 'renamed', True, 'https://RELAY-A.test:443/')
        self.assertTrue(retry['duplicate'])
        self.assertEqual(retry['id'], old['id'])
        self.assertEqual(self.messages()[0]['origin']['remoteId'], wire['id'])
        unrelated = connector.deliver(self.store, self.remote(), 'local-b', 'b', True, self.b['url'])
        self.assertNotEqual(unrelated['id'], old['id'])
        self.assertEqual(len(self.messages()), 2)

    def test_space_rename_recovers_after_publication_and_ignores_stale_name_list(self):
        self.configure([self.a, self.b])
        self.store.set_profile('sender-b', shared=True, space='a')
        name = self.store.snapshot('sender-c')['session']['name']
        self.store.set_profile('sender-c', shared=False, space='a')
        self.store.mark_replies(name, space='a')
        self.store.set_front_desk('sender-a', space='a')
        rename = relay.rename_space

        def interrupted(old, new):
            rename(old, new)
            raise OSError('interrupted after config rename')

        with patch.object(relay, 'rename_space', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                self.store.rename_configured_space('a', 'renamed')
        self.assertEqual(self.store.spaces(), ['a', 'b'])
        reopened = Store(self.store.root)
        self.assertEqual(reopened.set_spaces(['a', 'b']), ['renamed', 'b'])
        self.assertEqual(reopened.set_spaces(['a', 'b']), ['renamed', 'b'])  # another previously captured read
        self.assertEqual(reopened.route('', space='renamed')[0], 'sender-a')
        self.assertEqual(reopened.snapshot('sender-b')['session']['reach']['renamed'], 'shared')
        self.assertEqual(reopened.snapshot('sender-c')['session']['reach']['renamed'], 'reply')
        self.assertNotIn('spaceRename', json.loads(reopened.state.read_text(encoding='utf-8')))

    def test_leaving_last_space_clears_old_grants_but_allows_new_explicit_choice(self):
        self.store.set_spaces(['a'])
        self.store.set_profile('sender-b', shared=True, space='a')
        self.store.set_profile('sender-c', shared=True, space='a')
        self.store.set_spaces([])
        self.assertEqual(self.store.snapshot('sender-b')['session']['visibility'], 'local')
        self.assertEqual(self.store.set_profile('sender-b', shared=True)['visibility'], 'shared')
        self.store.set_spaces(['b'])
        self.assertEqual(self.store.snapshot('sender-b')['session']['reach']['b'], 'shared')
        self.assertEqual(self.store.snapshot('sender-c')['session']['reach']['b'], 'local')

    def test_expired_attempt_is_terminal_unknown_never_requeued(self):
        msg = self.store.add('writer', 'one message', to='sender-a')
        self.store.reserve(msg['id'], 'sender-a', 'manual', now=100)
        deadline = 100 + SUBMITTING_TTL
        self.assertEqual(self.store.resume_reservation(msg['id'], 'sender-a', now=deadline - 1)['status'], 'submitting')
        reopened = Store(self.store.root)
        outcome = reopened.snapshot('sender-a', now=deadline)['messages'][0]
        self.assertEqual((outcome['status'], outcome['outcomeReason']), ('unknown', 'reservation-expired'))
        for callback in (lambda: reopened.reserve(msg['id'], 'sender-a', 'manual', now=deadline),
                         lambda: reopened.resume_reservation(msg['id'], 'sender-a', now=deadline),
                         lambda: reopened.finish(msg['id'], 'submitted', now=deadline, thread_id='sender-a')):
            with self.assertRaises(Refused):
                callback()
        self.assertEqual(reopened.overview()['waiting'], 0)

    def test_legacy_attempt_and_owned_idempotent_finalization(self):
        msg = self.store.add('writer', 'legacy', to='sender-a')
        reserved = self.store.reserve(msg['id'], 'sender-a', 'manual', now=10)
        self.assertIn('expiresAt', reserved['attempt'])
        raw = self.messages()
        raw[0]['attempt'].pop('expiresAt')
        self.store.inbox.write_text(json.dumps(raw), encoding='utf-8')
        with self.assertRaisesRegex(Refused, 'another session'):
            self.store.finish(msg['id'], 'submitted', now=11, thread_id='sender-b')
        self.assertEqual(self.store.snapshot('sender-a', now=10 + SUBMITTING_TTL)['messages'][0]['status'], 'unknown')
        other = self.store.add('writer', 'new', to='sender-a')
        self.store.reserve(other['id'], 'sender-a', 'manual', now=100 + SUBMITTING_TTL)
        final = self.store.finish(other['id'], 'unknown', now=101 + SUBMITTING_TTL, thread_id='sender-a', reason='handoff-unknown')
        self.assertEqual(final['outcomeReason'], 'handoff-unknown')
        self.assertEqual(self.store.finish(other['id'], 'unknown', now=102 + SUBMITTING_TTL, thread_id='sender-a'), final)
