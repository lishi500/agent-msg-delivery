import concurrent.futures
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inbox_store import Refused, Store, StoreError  # noqa: E402
from local_forward import forward_local  # noqa: E402


def _forward_in_process(root, source, destination, message):
    return forward_local(Store(root), source, destination, message)


class LocalForward(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='agent-msg-forward-test-')
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.source = self.store.register_named('source-session')
        self.destination = self.store.register_named('dest-session')
        self.other = self.store.register_named('other-session')

    def rows(self):
        return json.loads(self.store.inbox.read_text(encoding='utf-8'))

    def test_single_commit_preserves_provenance_without_copying_relay_identity(self):
        original = self.store.add_relay('relay-peer@device', '中文原文\nLine two', self.source, [],
                                        '0123456789ab', 'a' * 64,
                                        {'sender': 'relay-peer', 'device': 'device'})
        old_state = self.store.state.read_bytes()
        with patch.object(self.store, '_write', wraps=self.store._write) as write:
            done = forward_local(self.store, self.source, self.destination, original['id'], now=1234)
            write.assert_called_once()
            self.assertEqual(write.call_args.args[0], self.store.inbox)
            replay = forward_local(self.store, self.source, self.destination, original['id'])
            write.assert_called_once()
        self.assertEqual(replay, dict(done, duplicate=True))
        self.assertFalse(done['duplicate'])
        self.assertEqual(self.store.state.read_bytes(), old_state)
        handled, pending = self.rows()
        self.assertEqual(handled['status'], 'submitted')
        self.assertIn('queued only', handled['outcomeReason'])
        self.assertEqual(handled['updatedAt'], 1234)
        self.assertEqual(handled['forwardedTo'], {'destinationId': self.destination, 'messageId': pending['id']})
        self.assertEqual(pending['id'], done['forwardedId'])
        self.assertEqual(pending['seq'], handled['seq'] + 1)
        self.assertEqual(pending['body'], original['body'])
        self.assertEqual(pending['sender'], 'source-session')
        self.assertEqual(pending['forwardedFrom'], {'messageId': original['id'], 'sourceId': self.source,
                                                    'sender': original['sender']})
        self.assertNotIn('origin', pending)
        self.assertEqual(self.store.waiting(self.source), [])
        self.assertEqual(self.store.waiting(self.destination), [pending])
        # A Relay retransmit deduplicates against the original, not its local copy.
        relayed = self.store.add_relay(original['sender'], original['body'], self.source, [],
                                       '0123456789ab', 'a' * 64, {'sender': 'relay-peer', 'device': 'device'})
        self.assertTrue(relayed['duplicate'])
        self.assertEqual(relayed['id'], handled['id'])
        self.assertEqual(len(self.rows()), 2)

    def test_rejects_remote_self_unknown_alias_and_unaddressed_without_writes(self):
        addressed = self.store.add('alice', 'test', to=self.source)
        unaddressed = self.store.add('alice', 'test')
        attempts = (
            (self.source, 'dest-session@machine', addressed['id']),
            (self.source, 'dest-session', addressed['id']),  # exact ID only, not alias
            ('source-session', self.destination, addressed['id']),
            (self.source, 'unknown-id', addressed['id']),
            (self.source, self.source, addressed['id']),
            (self.other, self.destination, addressed['id']),
            (self.source, self.destination, unaddressed['id']),
            (self.source, self.destination, 'ffffffffffff\n'),
        )
        before = self.store.inbox.read_bytes()
        for source, destination, mid in attempts:
            with self.subTest(source=source, destination=destination, mid=mid), self.assertRaises(Refused):
                forward_local(self.store, source, destination, mid)
            self.assertEqual(self.store.inbox.read_bytes(), before)

    def test_repeated_forward_cannot_change_destination_even_after_manual_delivery(self):
        original = self.store.add('alice', 'test', to=self.source)
        first = forward_local(self.store, self.source, self.destination, original['id'])
        self.store.reserve(first['forwardedId'], self.destination, 'manual')
        self.store.finish(first['forwardedId'], 'submitted', thread_id=self.destination)
        self.assertEqual(forward_local(self.store, self.source, self.destination, original['id']),
                         dict(first, duplicate=True))
        with self.assertRaisesRegex(Refused, 'different destination'):
            forward_local(self.store, self.source, self.other, original['id'])
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.store.waiting(self.other), [])

    def test_source_auto_or_reservation_refused_and_destination_requires_manual(self):
        initial = self.store.add('alice', 'test', to=self.source)
        self.store.enable_auto(self.source)
        with self.assertRaisesRegex(Refused, 'Manual'):
            forward_local(self.store, self.source, self.destination, initial['id'])
        self.store.disable_auto(self.source)
        auto = self.store.enable_auto(self.destination)
        out = forward_local(self.store, self.source, self.destination, initial['id'])
        with self.assertRaisesRegex(Refused, 'by hand'):
            self.store.reserve(out['forwardedId'], self.destination, 'auto', epoch=auto['epoch'])
        self.assertEqual(self.store.waiting(self.destination)[0]['status'], 'pending')
        reserved = self.store.add('alice', 'another', to=self.source)
        self.store.reserve(reserved['id'], self.source, 'manual')
        with self.assertRaisesRegex(Refused, 'unreserved'):
            forward_local(self.store, self.source, self.destination, reserved['id'])
        self.assertEqual(self.rows()[-1]['status'], 'submitting')
        self.assertEqual(len(self.rows()), 3)

    def test_attachments_and_team_scope_cannot_be_bypassed(self):
        path = self.store.root / 'synthetic.txt'
        path.write_text('attachment', encoding='utf-8')
        original = self.store.add('alice', 'test', to=self.source, files=[path])
        before = self.store.inbox.read_bytes()
        with self.assertRaisesRegex(Refused, 'attachments'):
            forward_local(self.store, self.source, self.destination, original['id'])
        self.assertEqual(self.store.inbox.read_bytes(), before)
        self.store.set_team('demo-team', 'Synthetic project', 'Local routing test', actor='local-owner')
        self.store.set_team_session('demo-team', self.source, True, actor='local-owner')
        routed = self.store.route_message('demo-team', self.source, 'alice', 'restricted')
        before = self.store.inbox.read_bytes()
        with self.assertRaisesRegex(Refused, 'delivery scope'):
            forward_local(self.store, self.source, self.destination, routed['id'])
        self.assertEqual(self.store.inbox.read_bytes(), before)

    def test_pre_replace_failure_leaves_both_sides_unchanged_and_retry_is_safe(self):
        item = self.store.add('alice', 'synthetic', to=self.source)
        before = self.store.inbox.read_bytes()
        replace = os.replace

        def fail_publish(src, dst):
            if Path(dst) == self.store.inbox:
                raise OSError('synthetic failure before inbox replace')
            return replace(src, dst)

        with patch('inbox_store.os.replace', side_effect=fail_publish), self.assertRaises((StoreError, OSError)):
            forward_local(self.store, self.source, self.destination, item['id'])
        self.assertEqual(self.store.inbox.read_bytes(), before)
        self.assertEqual(self.store.waiting(self.source)[0]['id'], item['id'])
        self.assertEqual(self.store.waiting(self.destination), [])
        out = forward_local(self.store, self.source, self.destination, item['id'])
        self.assertFalse(out['duplicate'])
        self.assertEqual(len(self.rows()), 2)

    def test_lost_success_after_replace_returns_original_receipt_without_writes(self):
        item = self.store.add('alice', 'synthetic', to=self.source)
        write = self.store._write

        def lost_reply(path, rows):
            write(path, rows)
            raise OSError('synthetic failure after replace')

        with patch.object(self.store, '_write', side_effect=lost_reply), self.assertRaises(OSError):
            forward_local(self.store, self.source, self.destination, item['id'])
        with patch.object(self.store, '_write', wraps=write) as writes:
            receipt = forward_local(self.store, self.source, self.destination, item['id'])
            writes.assert_not_called()
        self.assertTrue(receipt['duplicate'])
        self.assertEqual(receipt['forwardedId'], self.store.waiting(self.destination)[0]['id'])
        self.assertEqual(self.store.waiting(self.source), [])
        self.assertEqual(len(self.rows()), 2)

    def test_cli_exact_selection_emits_receipt_not_message_body(self):
        original = self.store.add('alice', 'synthetic payload not for the receipt', to=self.source)
        core = Path(__file__).resolve().parents[1]
        env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.store.root), AGENT_INBOX_RUNTIME=str(self.store.root),
                   AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', PYTHONDONTWRITEBYTECODE='1')

        def run(dest):
            return subprocess.run([sys.executable, str(core / 'connector.py'), 'forward-local',
                                   '--source', self.source, '--to', dest, '--id', original['id']],
                                  env=env, capture_output=True, encoding='utf-8', timeout=15)

        denied = run('dest-session@machine')
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(self.store.waiting(self.destination), [])
        result = run(self.destination)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertNotIn(original['body'], result.stdout)
        self.assertEqual(receipt['forwardedId'], self.store.waiting(self.destination)[0]['id'])
        self.assertEqual(self.store.waiting(self.source), [])
        replay = run(self.destination)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout), dict(receipt, duplicate=True))

    def test_process_race_only_commits_one_copy(self):
        original = self.store.add('alice', 'race', to=self.source)
        context = multiprocessing.get_context('spawn')
        with concurrent.futures.ProcessPoolExecutor(max_workers=3, mp_context=context) as pool:
            args = (str(self.store.root), self.source, self.destination, original['id'])
            futures = [pool.submit(_forward_in_process, *args) for _ in range(6)]
            receipts = [f.result(timeout=20) for f in futures]
        self.assertEqual(len({r['forwardedId'] for r in receipts}), 1)
        self.assertEqual(sum(not r['duplicate'] for r in receipts), 1)
        self.assertEqual([r['status'] for r in self.rows()], ['submitted', 'pending'])


if __name__ == '__main__':
    unittest.main()
