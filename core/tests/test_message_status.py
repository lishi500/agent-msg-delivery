"""Receipts distinguish queue admission, host admission, and explicit handling."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import health_watch
import relay_client
from inbox_store import Store, SUBMITTING_TTL


class MessageStatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'test-home'
        self.root = self.home / 'inbox'
        self.env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.home), AGENT_INBOX_RUNTIME=str(self.root),
                        AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', PYTHONDONTWRITEBYTECODE='1')

    def cli(self, module, *args):
        return subprocess.run([sys.executable, str(CORE / module), *args], env=self.env, encoding='utf-8',
                              capture_output=True, timeout=10)

    def setup_queue(self):
        s = Store(self.root)
        return s, s.register_named('demo-inbox', now=90)

    def add(self, store, target):
        return store.add('private-sender', 'secret 中文正文', to=target, now=100)['id']

    def test_queue_and_host_acceptance_are_independent_of_state_and_notifications(self):
        s, target = self.setup_queue()
        message_id = self.add(s, target)
        s.take_notifications(target, now=105)
        self.assertEqual(health_watch.message_status(self.root, message_id),
                         {'id': message_id, 'scope': 'local', 'status': 'queued', 'queuedAt': 100})
        s.reserve(message_id, target, 'manual', now=110)
        pending = health_watch.message_status(self.root, message_id, now=111)
        self.assertEqual((pending['status'], pending['reservationAt']), ('handoff_in_progress', 110))
        s.finish(message_id, 'submitted', now=120, thread_id=target)
        # The lookup remains useful when state is corrupt and must not repair it.
        broken = bytes(10270)
        s.state.write_bytes(broken)
        before = {p.name:(p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.iterdir() if p.is_file()}
        proc = self.cli('connector.py', 'message', message_id, '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual((out['status'], out['queuedAt'], out['hostAcceptedAt']), ('host_accepted', 100, 120))
        self.assertNotIn('secret', proc.stdout)
        self.assertNotIn('private-sender', proc.stdout)
        self.assertNotIn('notifiedAt', out)
        self.assertEqual({p.name:(p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.iterdir() if p.is_file()}, before)

    def test_handled_legacy_dismissed_and_unknown_are_not_host_acceptance(self):
        s, target = self.setup_queue()
        handled, old, expired, dismissed, finished_unknown = [self.add(s, target) for _ in range(5)]
        s.mark_read(handled, target, now=111)
        s.mark_read(old, target, now=112)
        s.reserve(expired, target, 'manual', now=113)
        s.dismiss(dismissed, target, now=114)
        s.reserve(finished_unknown, target, 'manual', now=115)
        s.finish(finished_unknown, 'unknown', now=116, thread_id=target, reason='never print this secret')
        rows = json.loads(s.inbox.read_text(encoding='utf-8'))
        next(r for r in rows if r['id'] == old).pop('completion')
        s.inbox.write_text(json.dumps(rows), encoding='utf-8')
        before = s.inbox.read_bytes()
        now = 113 + SUBMITTING_TTL
        for message_id, status, timestamp in [(handled, 'handled', ('handledAt', 111)),
                                               (old, 'submitted_unclassified', ('outcomeRecordedAt', 112)),
                                               (expired, 'unknown', ('reservationExpiresAt', now)),
                                               (dismissed, 'dismissed', ('dismissedAt', 114)),
                                               (finished_unknown, 'unknown', ('outcomeRecordedAt', 116))]:
            row = health_watch.message_status(self.root, message_id, now=now)
            self.assertEqual((row['status'], row[timestamp[0]]), (status, timestamp[1]))
            self.assertNotIn('hostAcceptedAt', row)
            self.assertNotIn('secret', json.dumps(row))
        self.assertEqual(s.inbox.read_bytes(), before)

    def test_missing_unreadable_and_ambiguous_never_claim_delivery(self):
        message_id = 'a' * 12
        missing = self.cli('connector.py', 'message', message_id, '--json')
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(json.loads(missing.stdout)['status'], 'not_found_locally')
        self.assertFalse(self.home.exists())
        invalid = self.cli('connector.py', 'message', 'not-an-id', '--json')
        self.assertEqual(invalid.returncode, 1)
        self.assertNotIn('not-an-id', invalid.stderr)
        s, target = self.setup_queue()
        local = self.add(s, target)
        rows = json.loads(s.inbox.read_text(encoding='utf-8'))
        s.inbox.write_text(json.dumps(rows + rows), encoding='utf-8')
        self.assertEqual(health_watch.message_status(self.root, local)['status'], 'ambiguous_local_id')
        s.inbox.write_bytes(b'broken-secret-inbox')
        report = self.cli('connector.py', 'message', local)
        self.assertEqual(report.returncode, 1)
        self.assertNotIn('broken-secret', report.stdout + report.stderr)
        self.assertIn('could not be read', report.stdout)

    def test_receipt_is_opt_in_reports_pending_and_does_not_print_attachments(self):
        s, target = self.setup_queue()
        self.add(s, target)
        attachment = self.home / 'private-attachment.md'
        attachment.write_text('private content', encoding='utf-8')
        old = self.cli('send.py', '--to', 'demo-inbox', 'sender', 'message')
        self.assertEqual(old.returncode, 0, old.stderr)
        first, *rest = old.stdout.splitlines()
        self.assertRegex(first, r'^[0-9a-f]{12} 2 demo-inbox no-notification$')  # scripts read this line
        self.assertIn('  target: auto=off consumer=none last poll never; 1 ahead of it', rest)
        self.assertTrue(any('command-line registration' in line for line in rest))
        current = self.cli('send.py', '--receipt', '--file', str(attachment), '--to', 'demo-inbox', 'sender', 'new secret')
        self.assertEqual(current.returncode, 0, current.stderr)
        self.assertIn('Queued in the local inbox for demo-inbox', current.stdout)
        self.assertIn('host acceptance and handling are not confirmed', current.stdout)
        self.assertIn('CLI session', current.stdout)
        self.assertIn('this inbox: 2', current.stdout)
        self.assertNotIn('private-attachment', current.stdout)
        self.assertNotIn('new secret', current.stdout)

    def test_local_receipt_preserves_commit_when_notification_status_cannot_be_read(self):
        store, _ = self.setup_queue()
        args = [str(CORE / 'send.py'), '--receipt', '--to', 'demo-inbox', 'sender', 'test payload']
        output = io.StringIO()
        with (patch.dict(os.environ, self.env), patch.object(sys, 'argv', args), contextlib.redirect_stdout(output),
              patch.object(Store, 'snapshot_auto', side_effect=OSError('private notification details'))):
            runpy.run_path(args[0], run_name='__main__')
        self.assertIn('Queued in the local inbox', output.getvalue())
        self.assertNotIn('private notification', output.getvalue())
        self.assertEqual(len(json.loads(store.inbox.read_text(encoding='utf-8'))), 1)

    def test_remote_receipt_uses_only_send_response_and_never_prints_raw_relay_error(self):
        request_id = '1' * 16
        cfg = {'space': 'test', 'device':'local-device', 'url':'https://isolated.invalid', 'token':'secret-token'}
        args = [str(CORE / 'send.py'), '--receipt', '--one-way', '--id', request_id, '--to', 'demo@other', 'sender', 'secret-body']
        for result, wording in [(dict(id=request_id), 'Accepted by the Relay'),
                                (dict(id=request_id, duplicate=True), 'current destination queue state is not known'),
                                (relay_client.RelayError('secret remote error', 500), 'Relay send not confirmed')]:
            output = io.StringIO()
            with (patch.dict(os.environ, self.env), patch.object(sys, 'argv', args),
                  patch.object(relay_client, 'load_spaces', return_value=[cfg]),
                  patch.object(relay_client.RelayClient, 'send') as send,
                  patch.object(relay_client.RelayClient, 'request', side_effect=AssertionError('no network lookup')),
                  contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exit_ctx):
                if isinstance(result, Exception):
                    send.side_effect = result
                else:
                    send.return_value = result
                runpy.run_path(args[0], run_name='__main__')
            text = output.getvalue() + str(exit_ctx.exception)
            self.assertIn(request_id, text)
            self.assertIn(wording, text)
            self.assertNotIn('secret', text)


if __name__ == '__main__':
    unittest.main()
