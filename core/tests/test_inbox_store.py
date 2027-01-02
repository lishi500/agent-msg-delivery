import errno
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inbox_store  # noqa: E402
from inbox_store import OLD_PAUSE_NOTE, Refused, Store, StoreError, delivery_text  # noqa: E402

A = '01a1a4a2-0000-7000-8000-00000000000a'
B = '01a1a4a2-0000-7000-8000-00000000000b'


def _race(root, mid, n, out):
    try:
        Store(root).reserve(mid, A, 'manual')
        out.put('won')
    except Refused:
        out.put('refused')


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.s.snapshot(A, now=1)
        self.s.snapshot(B, now=1)
        self.s.rename(A, 'frontend')
        self.s.rename(B, 'backend')

    def tearDown(self):
        self.dir.cleanup()

    def test_windows_lock_reports_non_contention_and_bounds_contention(self):
        locking = Mock()
        crt = SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0)
        with patch('inbox_store.fcntl', None), patch('inbox_store.msvcrt', crt, create=True):
            locking.side_effect = OSError(errno.EBADF, 'invalid handle')
            with self.assertRaisesRegex(StoreError, 'could not acquire'):
                with self.s._locked():
                    self.fail('unlocked')
            locking.assert_called_once()
            locking.reset_mock()
            locking.side_effect = OSError(errno.EACCES, 'locked by another process')
            with patch('inbox_store.time.monotonic', side_effect=[0, 11]), self.assertRaisesRegex(StoreError, 'is busy'):
                with self.s._locked():
                    self.fail('unlocked')
            locking.assert_called_once()

    def test_a_long_history_does_not_make_the_view_too_large_to_read(self):
        # 2027-01-02: 2447 delivered messages, the view passed 4 MiB, and nothing came into that session any more
        long = '\u4fe1' * 3000
        with self.s._locked():
            msgs, state = self.s._load()
            for n in range(900):
                status = 'pending' if n in (0, 1) or n >= 700 else 'submitted'
                msgs.append({'id': '%024x' % n, 'seq': n + 1, 'sender': 'x', 'to': A, 'toName': 'frontend', 'preview': 'start', 'body': long,
                             'receivedAt': 10 + n, 'status': status})
            self.s._write(self.s.inbox, msgs)
        self.s.reserve('%024x' % 0, A, 'manual', now=5000)
        self.s.finish('%024x' % 0, 'submitted', now=5001)
        seen = self.s.snapshot(A, now=5002)['messages']
        self.assertLess(len(json.dumps(seen)), 2 << 20)
        waiting = [m for m in seen if m['status'] == 'pending']
        self.assertEqual(len(waiting), 201)
        self.assertEqual((waiting[0]['body'], waiting[-1]['body'], waiting[-1]['bodyCut']), (long, 'start', True))
        self.assertEqual([m['seq'] for m in seen], sorted(m['seq'] for m in seen))
        with self.s._locked():
            self.assertEqual([m['body'] == long for m in self.s._load()[0]], [True] * 900)
        self.assertIn(long, self.s.reserve(waiting[-1]['id'], A, 'manual', now=5003)['deliveryText'])

    def test_the_view_keeps_the_newest_of_what_is_done(self):
        for n in range(6):
            self.s.add('x', 'm%d' % n, to=A, now=10 + n)
        ids = [m['id'] for m in self.s.snapshot(A, now=20)['messages']]
        for at, mid in ((30, ids[1]), (31, ids[2]), (32, ids[0])):      # the oldest one goes in last
            self.s.reserve(mid, A, 'manual', now=at)
            self.s.finish(mid, 'submitted', now=at)
        with patch.object(inbox_store, 'VIEW_DONE', 2):
            self.assertEqual([m['id'] for m in self.s.snapshot(A, now=40)['messages']], [ids[0], *ids[2:]])

    def test_legacy_auto_handoff_and_failure_stop_are_fenced_by_epoch(self):
        auto = self.s.enable_auto(A)
        first = self.s.add('source', 'body', to=A)
        self.s.reserve(first['id'], A, 'auto', epoch=auto['epoch'])
        self.assertEqual(self.s.resume_reservation(first['id'], A, check_auto=True)['id'], first['id'])
        self.s.disable_auto(A)
        replacement = self.s.enable_auto(A)
        with self.assertRaisesRegex(Refused, 'before handoff'):
            self.s.resume_reservation(first['id'], A, check_auto=True)
        with self.assertRaisesRegex(Refused, 'replacement grant'):
            self.s.disable_auto(A, expected_epoch=auto['epoch'])
        self.assertEqual(self.s.disable_auto(A, expected_epoch=replacement['epoch'])['state'], 'off')
        self.s.finish(first['id'], 'unknown', thread_id=A)
        with self.assertRaisesRegex(Refused, 'no retry'):
            self.s.reserve(first['id'], A, 'manual')

    def test_display_sender_is_only_a_panel_label_and_applies_to_existing_history(self):
        origin = {'sender': 'studio-app', 'device': 'workstation', 'space': 'studio',
                  'displayName': '研发工作站', 'to': 'frontend@mac.studio'}
        sender = 'studio-app@workstation.studio (研发工作站)'
        msg = self.s.add(sender, 'hello', to=A, origin=origin)
        self.assertNotIn('displaySender', msg)
        shown = self.s.snapshot(A)['messages'][0]
        self.assertEqual(shown['displaySender'], '研发工作站')
        self.assertEqual(shown['origin'], origin)
        self.assertEqual(shown['sender'], sender)
        self.assertEqual(self.s.take_notifications(A)[0]['displaySender'], '研发工作站')
        reserved = self.s.reserve(msg['id'], A, 'manual')
        self.assertIn('Message from ' + sender, reserved['deliveryText'])
        self.s.finish(msg['id'], 'submitted')
        self.assertEqual(self.s.snapshot(A)['messages'][0]['displaySender'], '研发工作站')
        self.assertNotIn('displaySender', json.loads(self.s.inbox.read_text(encoding='utf-8'))[0])

    def test_display_sender_falls_back_and_clips_unicode_without_breaking_codepoints(self):
        self.s.add('agent@machine.space', 'fallback', to=A,
                   origin={'sender': 'agent', 'device': 'machine', 'displayName': '  '})
        self.s.add('测' * 39, 'old local name')
        snapshot = self.s.snapshot(A)
        self.assertEqual(snapshot['messages'][0]['displaySender'], 'agent')
        label = snapshot['unaddressed'][0]['displaySender']
        self.assertEqual(label, '测' * 20 + '…')
        self.assertLessEqual(len(label.encode('utf-8')), 64)
        self.assertEqual(snapshot['unaddressed'][0]['sender'], '测' * 39)

    # routing ---------------------------------------------------------------------
    def test_sessions_register_with_unique_default_names(self):
        names = {x['name'] for x in self.s.sessions()}
        self.assertEqual(names, {'frontend', 'backend'})
        C = '01a1a4a2-0000-7000-8000-00000000000c'
        self.assertTrue(self.s.snapshot(C)['session']['name'].startswith('codex-'))

    def test_rename_rules(self):
        with self.assertRaises(Refused):
            self.s.rename(B, 'frontend')
        with self.assertRaises(Refused):
            self.s.rename(B, 'Bad Name!')
        self.assertEqual(self.s.rename(B, 'api-2')['name'], 'api-2')

    def test_unknown_recipient_rejected_at_send(self):
        with self.assertRaises(Refused):
            self.s.add('X', 'hi', to='nobody')

    def test_each_session_sees_only_its_own(self):
        self.s.add('X', 'for frontend', to='frontend')
        self.s.add('Y', 'for backend', to='backend')
        self.s.add('Z', 'for anyone')
        a = self.s.snapshot(A)
        self.assertEqual([m['body'] for m in a['messages']], ['for frontend'])
        self.assertEqual([m['body'] for m in a['unaddressed']], ['for anyone'])
        self.assertEqual([(o['name'], o['pending']) for o in a['otherSessions']], [('backend', 1)])

    def test_cannot_deliver_another_sessions_message(self):
        m = self.s.add('Y', 'for backend', to='backend')
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'manual')
        self.s.reserve(m['id'], B, 'manual')

    def test_unaddressed_manual_only_once(self):
        v = self.s.enable_auto(A, now=100)
        m = self.s.add('Z', 'for anyone', now=101)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'auto', v['epoch'], now=102)
        self.s.reserve(m['id'], A, 'manual')
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], B, 'manual')

    def test_routing_survives_rename(self):
        m = self.s.add('X', 'hi', to='frontend')
        self.s.rename(A, 'web')
        self.assertEqual(self.s.snapshot(A)['messages'][0]['id'], m['id'])

    # per-session Auto ----------------------------------------------------------------
    def test_auto_is_per_session(self):
        old = self.s.add('X', 'before', to='frontend')
        va = self.s.enable_auto(A, now=100)
        new_a = self.s.add('X', 'after', to='frontend', now=101)
        new_b = self.s.add('X', 'after', to='backend', now=101)
        self.s.reserve(old['id'], A, 'auto', va['epoch'], now=102)  # Auto takes what was already waiting, too
        with self.assertRaises(Refused):  # B's Auto is off
            self.s.reserve(new_b['id'], B, 'auto', 1, now=102)
        self.s.reserve(new_a['id'], A, 'auto', va['epoch'], now=102)
        vb = self.s.enable_auto(B, now=103)
        self.assertEqual(self.s.snapshot(A, now=104)['auto']['state'], 'active')
        self.s.reserve(new_b['id'], B, 'auto', vb['epoch'], now=104)

    def test_epoch_change_blocks_stale_auto(self):
        v = self.s.enable_auto(A, now=100)
        m = self.s.add('X', 'after', to='frontend', now=101)
        self.s.disable_auto(A, now=102)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'auto', v['epoch'], now=103)
        v2 = self.s.enable_auto(A, now=104)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'auto', v['epoch'], now=105)
        self.s.reserve(m['id'], A, 'auto', v2['epoch'], now=105)  # with the current epoch it goes

    def test_auto_stays_on_with_no_panel_open_and_delivers_when_the_session_is_back(self):
        v = self.s.enable_auto(A, now=100)
        m = self.s.add('X', 'while away', to='frontend', now=101)
        later = 100 + 24 * 3600  # a day with nothing open (laptop asleep, app closed)
        self.assertEqual(self.s.snapshot(B, now=later)['auto']['state'], 'off')
        snap_a = self.s.snapshot(A, now=later)
        self.assertEqual(snap_a['auto']['state'], 'active')
        self.assertIsNone(snap_a['auto']['pausedReason'])
        self.s.reserve(m['id'], A, 'auto', v['epoch'], now=later + 1)
        with self.assertRaises(Refused):  # and never into another session
            self.s.reserve(m['id'], B, 'manual', now=later + 1)

    def test_auto_never_takes_unaddressed_messages(self):
        v = self.s.enable_auto(A, now=100)
        m = self.s.add('X', 'anyone', now=101)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'auto', v['epoch'], now=102)

    def test_an_auto_paused_by_the_old_rule_reads_as_off_and_stays_off(self):
        state = json.loads((Path(self.dir.name) / 'state.json').read_text())
        state['auto'][A] = {'state': 'paused', 'enabledAt': 1, 'heartbeat': 1, 'cutoff': 5, 'epoch': 3,
                            'pausedReason': 'No inbox panel was open'}
        (Path(self.dir.name) / 'state.json').write_text(json.dumps(state))
        m = self.s.add('X', 'old test', to='frontend', now=200)
        snap = self.s.snapshot(A, now=201)
        self.assertEqual(snap['auto']['state'], 'off')
        self.assertEqual(snap['auto']['pausedReason'], OLD_PAUSE_NOTE)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'auto', 3, now=202)
        v = self.s.enable_auto(A, now=203)
        self.assertIsNone(self.s.snapshot(A, now=204)['auto']['pausedReason'])
        self.s.reserve(m['id'], A, 'auto', v['epoch'], now=205)

    # notifications ---------------------------------------------------------------------
    def test_notifications_once_and_only_for_target(self):
        m = self.s.add('X', 'hi', to='frontend')
        self.s.add('Z', 'anyone')
        self.assertEqual(self.s.take_notifications(B), [])
        self.assertEqual([x['id'] for x in self.s.take_notifications(A)], [m['id']])
        self.assertEqual(self.s.take_notifications(A), [])

    def test_no_notifications_while_auto(self):
        self.s.enable_auto(A, now=100)
        self.s.add('X', 'hi', to='frontend', now=101)
        self.assertEqual(self.s.take_notifications(A, now=102), [])

    def test_approval_is_bound_to_session(self):
        m = self.s.add('X', 'hi', to='frontend')
        with self.assertRaises(Refused):
            self.s.approve(m['id'], B)
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'approved')
        self.s.approve(m['id'], A)
        self.s.reserve(m['id'], A, 'approved')
        with self.assertRaises(Refused):
            self.s.reserve(m['id'], A, 'approved')

    def test_approving_an_unaddressed_message_addresses_it_to_that_session(self):
        m = self.s.add('X', 'for whoever')
        self.s.approve(m['id'], A)
        with self.assertRaises(Refused):
            self.s.approve(m['id'], B)
        self.s.reserve(m['id'], A, 'approved')

    # durability ---------------------------------------------------------------------------
    def test_corrupt_store_fails_closed(self):
        m = self.s.add('B', 'hello', to='frontend')
        (Path(self.dir.name) / 'inbox.json').write_text('{"truncated": ')
        with self.assertRaises(StoreError):
            self.s.reserve(m['id'], A, 'manual')
        (Path(self.dir.name) / 'inbox.json').write_text('[]')
        (Path(self.dir.name) / 'state.json').write_text('{"sessions": []}')
        (Path(self.dir.name) / 'state.json.checkpoint').unlink()
        with self.assertRaises(StoreError):
            self.s.snapshot(A)

    def test_explicit_read_timestamp_and_trusted_sender_are_not_inferred_from_label(self):
        self.s.snapshot(A, host='dsh')
        known = self.s.add_from_session(A, 'body', B, host='dsh')
        self.assertEqual((known['sender'], known['senderSessionId'], known['senderHost']), ('frontend', A, 'dsh'))
        self.assertNotIn('senderSessionId', self.s.add('frontend', 'same label', to=B))
        with self.assertRaises(Refused):
            self.s.add_from_session(A, 'body', B, host='claude')
        self.assertEqual(self.s.record_read(B, now=100), 100)
        self.assertEqual(self.s.record_read(B, now=50), 100)
        self.assertEqual(json.loads(self.s.state.read_text(encoding='utf-8'))['sessions'][B]['lastReadAt'], 100)
        self.assertEqual(len(self.s.waiting(B)), 2)
        with self.assertRaises(Refused):
            self.s.record_read('not-a-session')

    def test_cross_process_reserve_race(self):
        m = self.s.add('B', 'race', to='frontend')
        out = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_race, args=(self.dir.name, m['id'], n, out)) for n in range(8)]
        for p in procs:
            p.start()
        for p in procs:
            p.join()
        results = sorted(out.get() for _ in procs)
        self.assertEqual(results.count('won'), 1, results)

    def test_claude_session_registers_with_host_and_link(self):
        sid = '3c9e2a10-5b7d-4f21-9a64-0d1e2f4a6b8c'
        link = 'claude://code/continue?session=local_7e1d2c3b-aaaa-4bbb-8ccc-0123456789ab'
        snap = self.s.snapshot(sid, host='claude', link=link)
        self.assertEqual(snap['session']['name'], 'claude-4a6b8c')
        self.assertEqual(snap['session']['host'], 'claude')
        m = self.s.add('codex-frontend', 'hello claude', to='claude-4a6b8c')
        self.assertEqual(m['toHost'], 'claude')
        self.assertEqual(m['toLink'], link)
        # A Codex session sees the Claude session among the others, with its own link.
        other = next(o for o in self.s.snapshot(A)['otherSessions'] if o['threadId'] == sid)
        self.assertEqual((other['host'], other['link']), ('claude', link))
        # A later snapshot without host keeps the host; rename keeps it too.
        self.s.rename(sid, 'reviewer')
        self.assertEqual(self.s.snapshot(sid)['session']['host'], 'claude')

    def test_overview_lists_waiting_per_session_without_registering(self):
        self.s.snapshot(A)
        self.s.snapshot(B)
        self.s.rename(B, 'backend')
        self.s.add('X', 'one', to='backend')
        self.s.add('X', 'two', to='backend')
        self.s.add('X', 'loose')
        before = (Path(self.dir.name) / 'state.json').read_text()
        view = self.s.overview()
        self.assertEqual((Path(self.dir.name) / 'state.json').read_text(), before)
        self.assertEqual(view['waiting'], 2)
        self.assertEqual(view['unaddressed'], 1)
        self.assertEqual(view['sessions'][0]['name'], 'backend')
        self.assertEqual(view['sessions'][0]['pending'], 2)
        self.assertEqual(view['sessions'][0]['link'], 'codex://threads/%s' % B)

    def _file(self, name, data):
        path = Path(self.dir.name) / 'src' / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def test_attachments_are_copied_read_only_and_listed_in_delivery_text(self):
        import hashlib, stat
        src = self._file('notes.md', b'# plan\nstep 1\n')
        m = self.s.add('codex-frontend', 'see the plan', to='frontend', files=[src])
        a = m['attachments'][0]
        self.assertEqual(a['name'], 'notes.md')
        self.assertEqual(a['size'], 14)
        self.assertEqual(a['sha256'], hashlib.sha256(b'# plan\nstep 1\n').hexdigest())
        self.assertTrue(a['path'].startswith(str(Path(self.dir.name) / 'attachments' / m['id'])))
        self.assertEqual(Path(a['path']).read_bytes(), b'# plan\nstep 1\n')
        self.assertFalse(os.stat(a['path']).st_mode & stat.S_IWUSR)
        # The sender changing its own file later does not change what is delivered.
        Path(src).write_bytes(b'changed')
        r = self.s.reserve(m['id'], A, 'manual')
        self.assertIn(a['path'], r['deliveryText'])
        self.assertIn(a['sha256'], r['deliveryText'])
        self.assertIn('see the plan', r['deliveryText'])
        self.assertNotIn('deliveryText', self.s.snapshot(A)['messages'][0])

    def test_changed_or_missing_copy_blocks_delivery_and_keeps_message_pending(self):
        m = self.s.add('X', 'one', to='frontend', files=[self._file('a.txt', b'hello')])
        path = Path(m['attachments'][0]['path'])
        os.chmod(path, 0o644)
        path.write_bytes(b'tampered')
        with self.assertRaisesRegex(Refused, 'changed'):
            self.s.reserve(m['id'], A, 'manual')
        self.assertEqual(self.s.snapshot(A)['messages'][0]['status'], 'pending')
        path.unlink()
        with self.assertRaisesRegex(Refused, 'missing'):
            self.s.reserve(m['id'], A, 'manual')

    def test_attachment_limits_and_cleanup(self):
        with self.assertRaisesRegex(Refused, 'binary'):
            self.s.add('X', 'bin', to='frontend', files=[self._file('img.png', b'\x89PNG\x00\x00')])
        with self.assertRaisesRegex(Refused, 'not a readable file'):
            self.s.add('X', 'gone', to='frontend', files=['/nonexistent/file.txt'])
        with self.assertRaisesRegex(Refused, 'no session named'):
            self.s.add('X', 'nobody', to='nobody', files=[self._file('b.txt', b'b')])
        attach = Path(self.dir.name) / 'attachments'
        self.assertEqual([p.name for p in attach.iterdir()] if attach.exists() else [], [])
        self.assertEqual(self.s.snapshot(A)['messages'], [])
        a = self.s.add('X', 'two', to='frontend', files=[self._file('c.txt', b'1'), str(Path(self.dir.name) / 'src' / 'c.txt')])
        self.assertEqual([x['name'] for x in a['attachments']], ['c.txt', '2-c.txt'])

    def test_read_attachment_for_preview(self):
        m = self.s.add('X', 'look', to='frontend', files=[self._file('p.md', b'line one\nline two\n')])
        r = self.s.read_attachment(m['id'], 0, A)
        self.assertEqual(r['text'], 'line one\nline two\n')
        self.assertFalse(r['truncated'])
        self.assertTrue(self.s.read_attachment(m['id'], 0, A, limit=4)['truncated'])
        with self.assertRaisesRegex(Refused, 'another session'):
            self.s.read_attachment(m['id'], 0, B)
        with self.assertRaisesRegex(Refused, 'no such'):
            self.s.read_attachment(m['id'], 1, A)
        path = Path(m['attachments'][0]['path'])
        os.chmod(path, 0o644)
        path.write_bytes(b'tampered')
        with self.assertRaisesRegex(Refused, 'changed'):
            self.s.read_attachment(m['id'], 0, A)
        # A record pointing outside the inbox is never read.
        msgs = json.loads((Path(self.dir.name) / 'inbox.json').read_text())
        msgs[-1]['attachments'][0]['path'] = '/etc/hosts'
        (Path(self.dir.name) / 'inbox.json').write_text(json.dumps(msgs))
        with self.assertRaisesRegex(Refused, 'outside the inbox'):
            self.s.read_attachment(m['id'], 0, A)

    def test_ignore_and_undo(self):
        m = self.s.add('X', 'told it already', to='frontend')
        with self.assertRaisesRegex(Refused, 'only the session'):
            self.s.dismiss(m['id'], B)
        self.assertEqual(self.s.dismiss(m['id'], A)['status'], 'dismissed')
        with self.assertRaisesRegex(Refused, 'already dismissed'):
            self.s.reserve(m['id'], A, 'manual')
        self.assertEqual(self.s.snapshot(B)['otherSessions'], [])  # not counted as waiting anywhere
        self.assertEqual([x['pending'] for x in self.s.overview()['sessions'] if x['threadId'] == A], [0])
        self.assertEqual(self.s.restore(m['id'], A)['status'], 'pending')
        # A message that arrived after Auto was on, then was ignored and restored, is delivered only by hand.
        self.s.enable_auto(A)
        epoch = self.s.snapshot(A)['auto']['epoch']
        later = self.s.add('X', 'new', to='frontend')
        self.s.dismiss(later['id'], A)
        self.s.restore(later['id'], A)
        with self.assertRaisesRegex(Refused, 'restored'):
            self.s.reserve(later['id'], A, 'auto', epoch)
        fresh = self.s.add('X', 'fresh', to='frontend')
        self.s.reserve(fresh['id'], A, 'auto', epoch)
        self.assertEqual(self.s.reserve(later['id'], A, 'manual')['status'], 'submitting')

    def test_ignore_refused_once_delivery_started(self):
        m = self.s.add('X', 'x', to='frontend')
        self.s.reserve(m['id'], A, 'manual')
        with self.assertRaisesRegex(Refused, 'already submitting'):
            self.s.dismiss(m['id'], A)
        u = self.s.add('X', 'nobody in particular')
        with self.assertRaisesRegex(Refused, 'only the session'):
            self.s.dismiss(u['id'], A)

    def test_delivery_text_without_attachments(self):
        m = self.s.add('X', 'plain', to='frontend')
        self.assertEqual(delivery_text(m), 'Message from X via Agent Msg Inbox (message id %s):\n\nplain' % m['id'])

    def test_codex_session_link_defaults(self):
        self.s.snapshot(A)
        listed = {x['threadId']: x for x in self.s.sessions()}
        self.assertEqual(listed[A]['host'], 'codex')
        self.assertEqual(listed[A]['link'], 'codex://threads/%s' % A)


class RevealTests(unittest.TestCase):
    def test_an_attachment_is_shown_in_the_file_manager_never_opened(self):
        with patch.object(inbox_store.subprocess, 'run') as run:
            inbox_store.reveal_file('C:/a b/note, 1.md', platform='win32')
            self.assertTrue(run.call_args.args[0].endswith('explorer.exe" /select,"C:\\a b\\note, 1.md"'))
            inbox_store.reveal_file('/a b/note.md', platform='darwin')
            self.assertEqual(run.call_args.args[0], ['/usr/bin/open', '-R', '/a b/note.md'])
            for bad in ('note.md', 'C:/a" /root,"b'):
                with self.assertRaises(ValueError):
                    inbox_store.reveal_file(bad, platform='win32')
            self.assertEqual(run.call_count, 2)


class RelayIdTests(unittest.TestCase):
    """Messages that came through a relay keep the relay's id, so a retried hand-off never adds them twice."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.s.snapshot(A, now=1)
        self.s.rename(A, 'frontend')

    def tearDown(self):
        self.dir.cleanup()

    def test_same_relay_id_twice_adds_one_message(self):
        att = Path(self.dir.name) / 'n.md'
        att.write_text('notes')
        first = self.s.add('codex@mac', 'hello', to='frontend', msg_id='a1b2c3d4e5f6', files=[str(att)],
                           origin={'device': 'mac', 'relayId': 'a1b2c3d4e5f6'})
        again = self.s.add('codex@mac', 'hello', to='frontend', msg_id='a1b2c3d4e5f6', files=[str(att)])
        self.assertEqual(first['id'], 'a1b2c3d4e5f6')
        self.assertTrue(again.get('duplicate'))
        msgs = self.s.snapshot(A, now=2)['messages']
        self.assertEqual([m['id'] for m in msgs], ['a1b2c3d4e5f6'])
        self.assertEqual(msgs[0]['origin'], {'device': 'mac', 'relayId': 'a1b2c3d4e5f6'})
        self.assertEqual(sorted(p.name for p in (Path(self.dir.name) / 'attachments').iterdir()), ['a1b2c3d4e5f6'])

    def test_bad_relay_id_is_refused(self):
        for bad in ('../x', 'ABC', 'short', 'g' * 12):
            with self.assertRaises(Refused):
                self.s.add('x', 'y', to='frontend', msg_id=bad)



class VisibilityTests(unittest.TestCase):
    """Who other machines can reach: local, reply, shared, front desk; and where their messages land."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.now = 1_800_000_000.0
        for t, host in (('t-claude-00aa11', 'claude'), ('t-dsh-00bb22', 'dsh'), ('t-codex-00cc33', 'codex')):
            self.s.snapshot(t, host=host, now=self.now)
        self.s.set_front_desk(None, now=self.now)  # the first session took it (see FrontDeskTests); start without

    def tearDown(self):
        self.dir.cleanup()

    def vis(self):
        return {x['name']: x['visibility'] for x in self.s.sessions()}

    def test_automatic_names_are_local_and_a_new_name_shares_nothing(self):
        self.assertEqual(set(self.vis().values()), {'local'})
        self.s.rename('t-codex-00cc33', 'frontend', now=self.now)
        self.assertEqual(self.vis()['frontend'], 'local')
        self.assertEqual(self.s.published(now=self.now), [])

    def test_a_session_named_before_this_version_stays_shared(self):
        with self.s._locked():
            _, state = self.s._load()
            state['sessions']['t-codex-00cc33']['name'] = 'win-codex'  # named by an older version: no 'shared' flag
            self.s._save_state(state)
        self.assertEqual(self.vis()['win-codex'], 'shared')

    def test_share_describe_and_publish(self):
        self.s.set_profile('t-claude-00aa11', shared=True, summary='  Reviews\n pull   requests ', now=self.now, by='agent')
        self.assertEqual(self.s.published(now=self.now + 10), [
            {'name': 'claude-00aa11', 'host': 'claude', 'summary': 'Reviews pull requests', 'state': 'online',
             'seen': self.now, 'front': False, 'listed': True}])
        self.assertEqual(self.s.status('t-claude-00aa11')['sharedBy'], 'agent')
        self.assertEqual(self.s.published(now=self.now + 600)[0]['state'], 'away')
        self.assertEqual(self.s.published(now=self.now + 8 * 86400), [])  # closed for over a week: off the relay
        with self.assertRaises(Refused):
            self.s.set_profile('t-claude-00aa11', summary='x' * 141)

    def test_routing_to_sessions_the_front_desk_and_every_session(self):
        self.s.set_profile('t-claude-00aa11', shared=True)
        self.assertEqual(self.s.route('claude-00aa11', now=self.now), ('t-claude-00aa11', None))
        # No front desk: the machine's own address and unreachable sessions go to every session.
        self.assertEqual(self.s.route('', now=self.now), (None, None))
        self.assertEqual(self.s.route('dsh-00bb22', now=self.now), (None, 'not open to other machines'))
        self.s.set_front_desk('t-codex-00cc33')
        self.assertEqual(self.vis()['codex-00cc33'], 'front')
        self.assertEqual(self.s.route('', now=self.now), ('t-codex-00cc33', None))
        self.assertEqual(self.s.route('gone', now=self.now), ('t-codex-00cc33', 'not a session here (any more)'))
        self.assertEqual([(p['name'], p['front']) for p in self.s.published(now=self.now)],
                         [('codex-00cc33', True), ('claude-00aa11', False)])
        # A front desk closed for over a week stops taking messages; so does one that stops being shared.
        self.assertEqual(self.s.route('', now=self.now + 8 * 86400), (None, None))
        self.s.set_profile('t-codex-00cc33', shared=False)
        self.assertEqual(self.s.route('', now=self.now), (None, None))

    def test_a_local_session_that_wrote_out_can_be_answered_unlisted(self):
        self.assertTrue(self.s.mark_replies('dsh-00bb22', now=self.now))
        self.assertFalse(self.s.mark_replies('not-a-session', now=self.now))
        self.assertEqual(self.vis()['dsh-00bb22'], 'reply')
        self.assertEqual([(p['name'], p['listed']) for p in self.s.published(now=self.now)], [('dsh-00bb22', False)])
        self.assertEqual(self.s.route('dsh-00bb22', now=self.now + 6 * 86400)[0], 't-dsh-00bb22')
        self.assertEqual(self.s.route('dsh-00bb22', now=self.now + 8 * 86400), (None, 'not open to other machines'))


class FrontDeskTests(unittest.TestCase):
    """The front desk is claimed, not overwritten; the first session takes it; losers are told."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.now = 1_800_000_000.0

    def tearDown(self):
        self.dir.cleanup()

    def desk(self, now=None):
        return self.s.status('t-a-0000a1', now=now or self.now)['frontDesk']

    def told(self, thread_id):
        with self.s._locked():
            return [m['body'] for m in self.s._load()[0] if m['to'] == thread_id and m['sender'] == 'agent-inbox']

    def test_the_first_session_on_a_machine_becomes_the_front_desk(self):
        self.s.snapshot('t-a-0000a1', host='claude', now=self.now)
        self.s.snapshot('t-b-0000b2', host='codex', now=self.now)
        self.assertEqual((self.desk()['name'], self.desk()['by']), ('claude-0000a1', 'auto'))
        # Chosen "no front desk": nobody takes it by itself any more.
        self.s.set_front_desk(None, now=self.now)
        self.s.snapshot('t-b-0000b2', now=self.now + 5)
        self.assertIsNone(self.desk()['name'])
        self.assertEqual(len(self.told('t-a-0000a1')), 1)  # told it is no longer the front desk

    def test_an_agent_cannot_take_a_held_desk_until_its_holder_has_been_away_a_day(self):
        self.s.snapshot('t-a-0000a1', host='claude', now=self.now)
        self.s.snapshot('t-b-0000b2', host='codex', now=self.now)
        with self.assertRaises(Refused) as refused:
            self.s.claim_front_desk('t-b-0000b2', now=self.now + 60)
        self.assertIn('the front desk is claude-0000a1 (online)', str(refused.exception))
        with self.assertRaises(Refused) as refused:
            self.s.claim_front_desk('t-b-0000b2', now=self.now + 5 * 3600)
        self.assertIn('away for 5 h', str(refused.exception))
        out = self.s.claim_front_desk('t-b-0000b2', now=self.now + 25 * 3600)
        self.assertEqual(out['frontDesk'], 'codex-0000b2')
        self.assertIn('codex-0000b2 took it. Changed by its agent', self.told('t-a-0000a1')[0])
        # A person, or an explicit take-over, replaces a holder at once.
        self.s.claim_front_desk('t-a-0000a1', by='cli', take_over=True, now=self.now + 25 * 3600 + 1)
        self.assertEqual((self.desk(self.now + 25 * 3600)['name'], self.desk()['by']), ('claude-0000a1', 'cli'))
        self.assertEqual([e['toName'] for e in self.desk()['log']], ['claude-0000a1', 'codex-0000b2', 'claude-0000a1'])

    def test_a_front_desk_made_local_only_does_not_take_the_desk_back(self):
        self.s.snapshot('t-a-0000a1', host='claude', now=self.now)
        self.s.set_profile('t-a-0000a1', shared=False, by='person', now=self.now + 1)
        self.s.snapshot('t-a-0000a1', now=self.now + 2)
        self.assertIsNone(self.desk()['name'])
        self.assertEqual(self.s.status('t-a-0000a1', now=self.now + 2)['visibility'], 'local')
        self.s.snapshot('t-b-0000b2', host='codex', now=self.now + 3)
        self.assertEqual(self.desk()['name'], 'codex-0000b2')  # the next session takes the free desk

    def test_the_holder_releases_or_passes_it_on_and_does_not_take_it_back_by_itself(self):
        self.s.snapshot('t-a-0000a1', host='claude', now=self.now)
        self.s.snapshot('t-b-0000b2', host='codex', now=self.now)
        with self.assertRaises(Refused):
            self.s.release_front_desk('t-b-0000b2')  # not the holder
        self.assertEqual(self.s.release_front_desk('t-a-0000a1', to='codex-0000b2')['frontDesk'], 'codex-0000b2')
        self.s.release_front_desk('t-b-0000b2', now=self.now + 1)
        self.s.snapshot('t-b-0000b2', now=self.now + 2)
        self.assertIsNone(self.desk()['name'])  # the one that let go does not grab it again
        self.s.snapshot('t-a-0000a1', now=self.now + 3)
        self.assertEqual(self.desk()['name'], 'claude-0000a1')  # the next session to open its panel takes it


class NamedSessionTests(unittest.TestCase):
    """An agent with no panel (Windows, a terminal) registers a name; the connector keeps it alive."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.now = 1_800_000_000.0

    def tearDown(self):
        self.dir.cleanup()

    def test_register_shares_takes_a_free_desk_and_stays_alive_while_the_connector_runs(self):
        t = self.s.register_named('Win-Claude', host='claude', now=self.now)
        self.assertEqual(self.s.register_named('win-claude', host='claude', now=self.now), t)  # again: same session
        self.assertEqual(self.s.find('win-claude'), t)
        self.assertEqual(self.s.overview()['desk']['name'], 'win-claude')  # first on the machine
        later = self.now + 30 * 86400
        self.assertEqual(self.s.published(now=later), [])  # not seen for a month: not published
        self.assertEqual(self.s.touch_owned(now=later), 1)
        self.assertEqual([p['name'] for p in self.s.published(now=later)], ['win-claude'])
        self.s.add('mac', 'hello', to=t, now=later)
        self.s.add('mac', 'for anyone', now=later)
        self.assertEqual([m['body'] for m in self.s.waiting(t)], ['hello', 'for anyone'])
        with self.assertRaises(Refused):
            self.s.register_named('x')  # too short
        self.s.snapshot('t-b-0000b2', host='claude', now=self.now)
        self.s.rename('t-b-0000b2', 'win2-claude', now=self.now)  # registered by hand, the old way
        with self.assertRaises(Refused) as refused:  # its panel was there a moment ago: not taken over
            self.s.register_named('win2-claude', now=self.now + 30)
        self.assertIn('Agent Msg Inbox panel', str(refused.exception))
        self.assertEqual(self.s.register_named('win2-claude', now=self.now + 3600), 't-b-0000b2')  # an hour later: taken over
        self.assertEqual(self.s.status('t-b-0000b2')['host'], 'claude')  # its app is kept
        self.assertEqual(self.s.touch_owned(now=later), 2)
        self.assertIn('win2-claude', [p['name'] for p in self.s.published(now=later) if p['listed']])

    def test_a_session_with_a_link_to_its_app_is_never_taken_over(self):
        self.s.snapshot('11111111-2222-4333-8444-555555555555', host='codex', now=self.now)
        self.s.rename('11111111-2222-4333-8444-555555555555', 'frontend', now=self.now)
        with self.assertRaises(Refused):
            self.s.register_named('frontend', now=self.now + 30 * 86400)  # a Codex thread: codex://threads/...

    def test_a_session_without_a_panel_marks_what_it_read(self):
        t = self.s.register_named('win-claude', now=self.now)
        a = self.s.add('mac', 'first', to=t, now=self.now)
        b = self.s.add('relay', 'a machine joined', now=self.now)  # unaddressed
        self.s.mark_read(a['id'], t)
        self.s.mark_read(b['id'], t)
        self.assertEqual(self.s.waiting(t), [])
        with self.assertRaises(Refused):
            self.s.mark_read(a['id'], t)  # once only


class SpacesTests(unittest.TestCase):
    """One machine in several spaces: who can reach a session, replies and the front desk are per space."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(self.dir.name)
        self.now = 1_800_000_000.0
        for t, host in (('t-a-0000a1', 'claude'), ('t-b-0000b2', 'codex'), ('t-c-0000c3', 'dsh')):
            self.s.snapshot(t, host=host, now=self.now)
        self.s.rename('t-b-0000b2', 'review', now=self.now)
        self.s.set_profile('t-b-0000b2', shared=True, now=self.now)  # shared on the one relay, before spaces

    def tearDown(self):
        self.dir.cleanup()

    def names(self, space):
        return [(p['name'], p['front'], p['listed']) for p in self.s.published(now=self.now + 1, space=space)]

    def test_what_was_shared_stays_in_the_first_space_and_a_new_space_shares_nothing(self):
        self.s.set_spaces(['projecta'])
        self.assertEqual(self.names('projecta'), [('claude-0000a1', True, True), ('review', False, True)])
        self.s.set_spaces(['projecta', 'clientb'])
        self.assertEqual(self.names('clientb'), [('claude-0000a1', True, True)])  # only the default front desk
        self.s.set_profile('t-b-0000b2', shared=True, space='clientb', now=self.now)
        self.assertIn(('review', False, True), self.names('clientb'))
        self.s.set_profile('t-b-0000b2', shared=False, space='projecta', now=self.now)
        self.assertNotIn('review', [n for n, _, _ in self.names('projecta')])
        self.assertEqual(self.s.status('t-b-0000b2', now=self.now)['reach'], {'projecta': 'local', 'clientb': 'shared'})
        with self.assertRaises(Refused):
            self.s.set_profile('t-b-0000b2', shared=True, space='nowhere')

    def test_old_keys_follow_the_first_space_and_dropping_a_space_forgets_it(self):
        self.s.set_spaces(['projecta', 'clientb'])
        self.s.set_profile('t-c-0000c3', shared=True, space='clientb', now=self.now)
        with self.s._locked():
            c = self.s._load()[1]['sessions']['t-c-0000c3']
        self.assertEqual((c['sharedIn'], c['shared']), (['clientb'], False))  # older code: not shared on its relay
        self.s.set_spaces(['clientb'])  # left projecta: clientb is first now
        with self.s._locked():
            state = self.s._load()[1]
        self.assertEqual(state['sessions']['t-c-0000c3']['shared'], True)
        self.assertEqual(state['sessions']['t-b-0000b2']['sharedIn'], [])  # was shared in projecta only

    def test_replies_get_through_only_the_space_the_message_went_out_on(self):
        self.s.set_spaces(['projecta', 'clientb'])
        self.s.mark_replies('dsh-0000c3', now=self.now, space='clientb')
        self.assertEqual(self.s.route('dsh-0000c3', now=self.now + 60, space='clientb'), ('t-c-0000c3', None))
        self.assertEqual(self.s.route('dsh-0000c3', now=self.now + 60, space='projecta')[1], 'not open to other machines')
        self.assertIn(('dsh-0000c3', False, False), self.names('clientb'))  # reachable, not listed

    def test_a_borrowed_front_desk_is_listed_without_what_it_works_on(self):
        self.s.set_spaces(['projecta', 'clientb'])
        self.s.set_profile('t-a-0000a1', summary='works on project a', shared=True, space='projecta', now=self.now)
        listed = lambda sp: {p['name']: p for p in self.s.published(now=self.now + 1, space=sp)}  # noqa: E731
        self.assertEqual(listed('projecta')['claude-0000a1']['summary'], 'works on project a')
        self.assertEqual((listed('clientb')['claude-0000a1']['summary'], listed('clientb')['claude-0000a1']['front']),
                         ('', True))
        self.s.set_front_desk('t-c-0000c3', space='clientb', now=self.now)
        self.assertEqual([n for n, p in listed('clientb').items() if p['front']], ['dsh-0000c3'])
        self.assertNotIn('claude-0000a1', listed('clientb'))

    def test_a_space_has_its_own_front_desk_or_uses_the_default(self):
        self.s.set_spaces(['projecta', 'clientb'])
        self.assertEqual(self.s.route('', now=self.now, space='clientb'), ('t-a-0000a1', None))  # the default
        self.s.claim_front_desk('t-c-0000c3', by='agent', now=self.now, space='clientb')  # not held by the space itself...
        self.assertEqual(self.s.route('', now=self.now, space='clientb')[0], 't-c-0000c3')
        self.assertEqual(self.s.route('', now=self.now, space='projecta')[0], 't-a-0000a1')
        with self.assertRaises(Refused):  # ...but now it is, and the holder is online
            self.s.claim_front_desk('t-b-0000b2', by='agent', now=self.now + 60, space='clientb')
        view = self.s.status('t-a-0000a1', now=self.now)['desks']
        self.assertEqual((view['clientb']['name'], view['clientb']['source']), ('dsh-0000c3', 'space'))
        self.assertEqual((view['projecta']['name'], view['projecta']['source']), ('claude-0000a1', 'default'))
        self.s.release_front_desk('t-c-0000c3', space='clientb', now=self.now + 2)
        self.assertEqual(self.s.route('', now=self.now, space='clientb')[0], 't-a-0000a1')  # back to the default
        self.s.set_profile('t-a-0000a1', shared=False, space='clientb', now=self.now + 3)  # not for clientb
        self.assertEqual(self.s.route('', now=self.now + 4, space='clientb')[0], None)
        self.assertEqual(self.s.route('', now=self.now + 4, space='projecta')[0], 't-a-0000a1')  # still the default
        self.s.set_front_desk(None, space='clientb', default=True, now=self.now + 5)
        self.assertEqual(self.s.route('', now=self.now + 6, space='clientb')[0], 't-a-0000a1')


if __name__ == '__main__':
    unittest.main(verbosity=2)
