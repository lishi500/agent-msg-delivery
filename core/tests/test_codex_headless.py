"""Headless Codex delivery through Codex's own thread queue (fake app server here), exactly once."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_headless  # noqa: E402
import watchdog  # noqa: E402
from inbox_store import Refused, Store, StoreError  # noqa: E402

THREAD = '01a1a4a2-0000-7000-8000-0000000e6000'


class FakeServer:
    """Stands in for `codex app-server`: a queue per thread, shared by every instance."""
    queues, calls, refuse, hang, held = {}, [], False, False, False

    def __init__(self, argv):
        pass

    def call(self, method, params):
        FakeServer.calls.append((method, params))
        q = FakeServer.queues.setdefault(params['threadId'], [])
        if method == 'thread/queue/add':
            if FakeServer.refuse:
                raise codex_headless.RpcError('invalid thread id')
            if FakeServer.hang:
                raise TimeoutError('no answer')
            item = {'id': 'q%d' % (len(FakeServer.calls)), 'input': params['input']}
            q.append(item)
            return {'queuedSubmission': item}
        if method == 'thread/queue/list':
            return {'data': list(q)}
        if method == 'thread/queue/delete':
            q[:] = [i for i in q if i['id'] != params['queuedSubmissionId']]
            return {}
        if method == 'thread/resume':
            if FakeServer.held:
                raise codex_headless.RpcError('thread/resume: thread %s already has an active writer' % params['threadId'])
            return {}
        if method == 'thread/queue/start':
            q[:] = [i for i in q if i['id'] != params['queuedSubmissionId']]
            return {'turn': {}}
        raise AssertionError(method)

    def wait_event(self, method, match, timeout):
        return method == 'turn/completed'

    def close(self):
        pass


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / 'inbox')
        self.store.snapshot(THREAD, host='codex')
        self.store.rename(THREAD, 'cx')
        self.store.enable_auto(THREAD)
        FakeServer.queues, FakeServer.calls, FakeServer.refuse, FakeServer.hang, FakeServer.held = {}, [], False, False, False
        self.woke, self.logs = [], []
        self.h = codex_headless.HeadlessCodex(log=self.logs.append, server=FakeServer,
                                              wake=lambda t: self.woke.append(t) or True)

    def tick(self, now=None, n=1):
        with patch.object(codex_headless, 'codex_command', return_value=['codex']), \
                patch.object(codex_headless, 'AFTER', 0):
            for _ in range(n):
                self.h.tick(self.store, now)
                self._drain()

    def _drain(self):
        end = time.time() + 5
        while (not self.h.jobs.empty() or self.h.busy or self.h.fallback) and time.time() < end:
            time.sleep(0.02)

    def msg(self, mid):
        with self.store._locked():
            msgs, _ = self.store._load()
        return next(m for m in msgs if m['id'] == mid)

    def test_queues_once_marks_submitted_and_wakes_the_app(self):
        m = self.store.add('peer', 'hello codex', to='cx')
        self.tick(n=3)
        q = FakeServer.queues[THREAD]
        self.assertEqual(len(q), 1)
        self.assertIn('hello codex', q[0]['input'][0]['text'])
        got = self.msg(m['id'])
        self.assertEqual((got['status'], got['attempt']['mode']), ('submitted', 'headless'))
        self.assertEqual(self.woke, [THREAD])

    def test_definite_refusal_keeps_it_pending_and_pauses_the_conversation(self):
        # e.g. an older Codex CLI without thread/queue/add (a Mac not yet updated): never make the message unknown;
        # nothing was queued, and an open panel can still deliver it
        FakeServer.refuse = True
        m = self.store.add('peer', 'x', to='cx')
        self.tick(n=codex_headless.MAX_REFUSALS + 3)
        self.assertEqual(self.msg(m['id'])['status'], 'pending')
        adds = [c for c in FakeServer.calls if c[0] == 'thread/queue/add']
        self.assertEqual(len(adds), codex_headless.MAX_REFUSALS, 'paused after MAX_REFUSALS')
        self.assertEqual(self.woke, [])

    def test_a_start_that_hangs_leaves_the_message_pending_and_the_next_try_delivers_it(self):
        # 2026-12-28: no process could start for 15 minutes, then Windows crashed; the message had been reserved first
        # and ended as "result unknown" without ever reaching Codex.
        release, closed = threading.Event(), threading.Event()

        class Stuck(FakeServer):
            def __init__(self, argv):
                release.wait(10)

            def close(self):
                closed.set()

        m = self.store.add('peer', 'hello', to='cx')
        self.h.server = Stuck
        with patch.object(codex_headless, 'START_WAIT', 0.2):
            self.tick()
        self.assertEqual(self.msg(m['id'])['status'], 'pending')
        self.assertFalse(self.h.busy)
        self.assertTrue(any('still pending' in line for line in self.logs))
        release.set()
        self.assertTrue(closed.wait(5), 'one that comes up too late is closed')
        self.assertEqual(FakeServer.calls, [])
        self.h.server = FakeServer
        self.tick()
        self.assertEqual(self.msg(m['id'])['status'], 'submitted')
        self.assertEqual(len(FakeServer.queues[THREAD]), 1)

    def test_the_message_is_still_pending_while_the_app_server_starts(self):
        seen, test = [], self

        class Looks(FakeServer):
            def __init__(self, argv):
                seen.append(test.msg(m['id'])['status'])

        m = self.store.add('peer', 'hello', to='cx')
        self.h.server = Looks
        self.tick()
        self.assertEqual(seen, ['pending'])
        self.assertEqual(self.msg(m['id'])['status'], 'submitted')

    def test_starts_that_fail_pause_the_conversation(self):
        class Broken(FakeServer):
            def __init__(self, argv):
                raise OSError('no')

        m = self.store.add('peer', 'hello', to='cx')
        self.h.server = Broken
        self.tick(n=codex_headless.MAX_REFUSALS)
        self.assertEqual(self.msg(m['id'])['status'], 'pending')
        self.assertIn(THREAD, self.h.paused)

    def test_a_server_that_does_not_read_cannot_block_the_write_for_good(self):
        argv = [sys.executable, '-c', 'import time; time.sleep(60)']
        with patch.object(codex_headless.AppServer, 'call', lambda *a: {}):
            server = codex_headless.AppServer(argv, wait=1)
        self.addCleanup(server.proc.stdout.close)
        self.addCleanup(server.close)
        begun = time.time()
        with self.assertRaises(OSError):
            server._send({'text': 'x' * 1_000_000})
        self.assertLess(time.time() - begun, 20)

    def test_unanswered_add_is_unknown_and_never_resent(self):
        FakeServer.hang = True
        m = self.store.add('peer', 'x', to='cx')
        self.tick(n=3)
        self.assertEqual(self.msg(m['id'])['status'], 'unknown')
        adds = [c for c in FakeServer.calls if c[0] == 'thread/queue/add']
        self.assertEqual(len(adds), 1)

    def test_a_failed_record_is_retried_and_the_queued_item_stays_tracked(self):
        m = self.store.add('peer', 'hello', to='cx')
        finish, failures = self.store.finish, [PermissionError(13, 'reader has the inbox open'), StoreError('lock is busy')]

        def flaky(*args, **kwargs):
            if failures:
                raise failures.pop(0)
            return finish(*args, **kwargs)
        with patch.object(self.store, 'finish', side_effect=flaky), patch.object(codex_headless, 'FINISH_RETRY', 0):
            self.tick()
        self.assertEqual(self.msg(m['id'])['status'], 'submitted')
        self.assertIn(m['id'], self.h.queued)

    def test_checks_that_fail_come_less_and_less_often(self):
        m = self.store.add('peer', 'x', to='cx')
        self.tick()
        q = self.h.queued[m['id']]
        waits = []
        with patch.object(codex_headless, 'codex_command', return_value=None):      # e.g. while Codex is being updated
            for _ in range(12):
                self.h._fallback(self.store, m['id'], q)
                waits.append(self.h.queued[m['id']]['wait'])
        self.assertEqual(waits[:3], [2 * codex_headless.WAKE_GRACE, 3 * codex_headless.WAKE_GRACE, 4 * codex_headless.WAKE_GRACE])
        self.assertEqual(waits[-1], codex_headless.MAX_WAIT)

    def test_only_a_conversation_id_goes_into_the_wake_link(self):
        with patch.object(codex_headless.subprocess, 'Popen') as popen:
            for bad in ('', None, '../x', 'a b', 'a?b=1', 'a\n'):
                self.assertFalse(codex_headless.open_wake(bad), bad)
            popen.assert_not_called()
            self.assertTrue(codex_headless.open_wake(THREAD))

    def test_fallback_never_takes_the_conversation_even_when_nobody_holds_it(self):
        m = self.store.add('peer', 'x', to='cx')
        self.tick()
        with patch.object(codex_headless.subprocess, 'Popen') as popen:
            self.tick(now=time.time() + codex_headless.WAKE_GRACE + 1)
            self._drain()
        popen.assert_not_called()
        self.assertFalse(any(c[0] in ('thread/resume', 'thread/queue/start', 'thread/queue/delete')
                             for c in FakeServer.calls), 'the person must stay able to use the conversation')
        self.assertEqual(len(FakeServer.queues[THREAD]), 1)
        self.assertEqual(len(self.woke), 2)
        self.assertEqual(self.msg(m['id'])['status'], 'submitted')

    def test_fallback_never_takes_an_item_out_while_the_conversation_is_held(self):
        self.store.add('peer', 'x', to='cx')
        self.tick()
        FakeServer.held = True  # the desktop app holds it, busy in a long turn
        for k in (1, 2):
            self.tick(now=time.time() + k * (codex_headless.WAKE_GRACE + 1))
            self._drain()
        self.assertEqual(len(FakeServer.queues[THREAD]), 1, 'still queued: it runs when that turn ends')
        self.assertFalse(any(c[0] in ('thread/queue/delete', 'thread/queue/start', 'thread/resume') for c in FakeServer.calls))
        self.assertEqual(len(self.woke), 3, 'woke again each time')
        self.assertEqual(len(self.h.queued), 1, 'kept watching it')

    def test_fallback_does_nothing_when_the_app_took_it(self):
        self.store.add('peer', 'x', to='cx')
        self.tick()
        FakeServer.queues[THREAD].clear()  # the desktop app ran it
        with patch.object(codex_headless.subprocess, 'Popen') as popen:
            self.tick(now=time.time() + codex_headless.WAKE_GRACE + 1)
            self._drain()
        popen.assert_not_called()

    def test_one_at_a_time_the_rest_wait_in_the_inbox(self):
        """2026-12-25 (Mac): eight messages for a busy conversation were all put into Codex's queue at once and shown as
        delivered."""
        ids = [self.store.add('peer', 'm%d' % i, to='cx')['id'] for i in range(3)]
        FakeServer.held = True
        self.tick(n=4)
        self.assertEqual(len(FakeServer.queues[THREAD]), 1)
        self.assertEqual([self.msg(i)['status'] for i in ids], ['submitted', 'pending', 'pending'])
        self.assertTrue(self.msg(ids[0])['hostQueue'])
        self.assertEqual(watchdog.find_stuck(self.store, time.time() + 1800, 180), [], 'waiting its turn is not stuck')
        self.assertEqual(len(watchdog.find_stuck(self.store, time.time() + 3 * 3600, 180)), 1)

        def lists():
            return sum(c[0] == 'thread/queue/list' for c in FakeServer.calls)
        self.tick(now=time.time() + codex_headless.CHECK + 1)       # looked at again soon, without another wake
        self.assertEqual((lists(), len(self.woke)), (1, 1))
        self.tick(now=time.time() + codex_headless.CHECK + 1)       # the pause grows
        self.assertEqual(lists(), 1)
        for n in (1, 2):
            FakeServer.queues[THREAD].clear()                       # the turn ended, Codex took it
            self.tick(now=time.time() + codex_headless.CHECK_MAX + 1, n=2)
            self.assertNotIn('hostQueue', self.msg(ids[n - 1]))
            self.assertEqual(self.msg(ids[n])['status'], 'submitted')
            self.assertEqual(len(FakeServer.queues[THREAD]), 1)

    def test_messages_that_waited_for_a_long_turn_raise_no_alarm_once_codex_took_the_one_before(self):
        """2026-12-26: a turn of 27 minutes ended, and in the seconds before the next message was queued the front desk
        was told that nothing polls the conversation."""
        first = self.store.add('peer', 'one', to='cx')['id']
        self.tick()
        self.store.add('peer', 'two', to='cx')
        self.store.snapshot('desk-thread-0001', host='codex')
        self.store.rename('desk-thread-0001', 'desk')
        args = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to='desk', alarm_after=180))()
        ended = time.time() + 27 * 60
        self.assertTrue(self.store.host_took(first, now=ended))

        def alarms(now):
            lines = []
            watchdog.check(self.store, args, {}, now, out=lines.append)
            self.assertTrue(any('the connector queues it' in line for line in lines), lines)
            return sum('alarm sent' in line for line in lines)
        self.assertEqual(alarms(ended + 5), 0)
        self.assertEqual(alarms(ended + 200), 1, 'and still not queued after three minutes: that is a fault')

    def test_old_messages_behind_one_that_was_just_queued_are_not_stuck(self):
        """2026-12-28: Auto was off for hours; once on again the backlog went in one by one, a turn each, and the front
        desk was told every few minutes that nothing polls the conversation."""
        self.store.add('peer', 'one', to='cx')
        waits = self.store.add('peer', 'two', to='cx')['id']
        self.tick()
        with self.store._locked():
            msgs, state = self.store._load()
            next(m for m in msgs if m['id'] == waits)['receivedAt'] = time.time() - 3 * 3600
            self.store._write(self.store.inbox, msgs)
        self.assertEqual(watchdog.find_stuck(self.store, time.time(), 3), [])
        later = time.time() + watchdog.CODEX_TURN + 60
        self.assertEqual([r['name'] for r in watchdog.find_stuck(self.store, later, 3)], ['cx'])

    def test_a_queued_item_is_followed_after_a_restart(self):
        first, second = (self.store.add('peer', t, to='cx')['id'] for t in ('one', 'two'))
        self.tick()
        self.h = codex_headless.HeadlessCodex(log=self.logs.append, server=FakeServer, wake=lambda t: self.woke.append(t) or True)
        self.tick(n=2)
        self.assertEqual(self.msg(second)['status'], 'pending')
        FakeServer.queues[THREAD].clear()
        self.tick(now=time.time() + codex_headless.CHECK_MAX + 1, n=2)
        self.assertNotIn('hostQueue', self.msg(first))
        self.assertEqual(self.msg(second)['status'], 'submitted')

    def test_a_lone_queued_item_is_not_polled(self):
        self.store.add('peer', 'x', to='cx')
        self.tick()
        self.tick(now=time.time() + codex_headless.CHECK_MAX + 1)
        self.assertFalse(any(c[0] == 'thread/queue/list' for c in FakeServer.calls))

    def test_skips_read_messages_live_panels_and_auto_off(self):
        self.store.add('peer', 'old', to='cx')
        self.store.record_read(THREAD)
        self.tick()
        self.assertEqual(FakeServer.calls, [])
        self.store.disable_auto(THREAD)
        self.store.add('peer', 'new', to='cx')
        self.tick()
        self.assertEqual(FakeServer.calls, [])

    def test_headless_reserve_is_only_for_codex(self):
        self.store.snapshot('claude-thread-1', host='claude')
        self.store.rename('claude-thread-1', 'cl')
        self.store.enable_auto('claude-thread-1')
        m = self.store.add('peer', 'x', to='cl')
        with self.assertRaises(Refused):
            self.store.reserve(m['id'], 'claude-thread-1', 'headless', epoch=1)

    @unittest.skipIf(os.name == 'nt', 'POSIX launchd minimal-PATH discovery')
    def test_launchd_pairs_node_script_codex_with_sibling_node(self):
        bindir = self.tmp / 'homebrew-bin'
        bindir.mkdir()
        codex_bin = bindir / 'codex'
        node_bin = bindir / 'node'
        codex_bin.write_text('#!/usr/bin/env node\nconsole.log("ok")\n', encoding='utf-8')
        codex_bin.chmod(0o755)
        with patch.dict(os.environ, {'PATH': '/usr/bin:/bin', 'AGENT_MSG_DELIVERY_CODEX': ''}, clear=False), \
                patch.object(codex_headless, 'POSIX_CODEX_PATHS', (str(codex_bin),)), \
                patch.object(codex_headless.shutil, 'which', return_value=None), \
                patch.object(codex_headless, '_node_for', return_value=None):
            self.assertIsNone(codex_headless.codex_command())
        node_bin.write_text('#!/bin/sh\n', encoding='utf-8')
        node_bin.chmod(0o755)
        with patch.dict(os.environ, {'PATH': '/usr/bin:/bin', 'AGENT_MSG_DELIVERY_CODEX': ''}, clear=False), \
                patch.object(codex_headless, 'POSIX_CODEX_PATHS', (str(codex_bin),)), \
                patch.object(codex_headless.shutil, 'which', return_value=None):
            self.assertEqual(codex_headless.codex_command(), [str(node_bin), str(codex_bin)])


if __name__ == '__main__':
    unittest.main()
