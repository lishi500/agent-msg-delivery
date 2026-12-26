"""bind / release, consumer freshness, the health summary and the watchdog's stuck detection."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import health_watch  # noqa: E402
import watchdog  # noqa: E402
from inbox_store import CLAUDE_CONSUMER_TTL, Refused, Store  # noqa: E402

LINK = 'claude://code/continue?session=local_11111111-2222-3333-4444-555555555555'


class Base(unittest.TestCase):
    real_in_transcript = staticmethod(watchdog._in_transcript)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = Store(tmp.name)
        self.now = 1_800_000_000
        import codex_headless
        import connector
        for target, attr, value in ((codex_headless, 'codex_command', lambda: None),   # never the real Codex CLI
                                    (connector.Waker, 'observe', lambda *a: None),      # no files outside tmp
                                    (watchdog, 'PARK_SETTLE', 0),                       # no real wait
                                    (watchdog, 'app_log', lambda: None),                # never the real app log
                                    (watchdog, 'idle_seconds', lambda: 7200),           # nor who is at this computer
                                    (watchdog, 'full_screen', lambda: False),
                                    (watchdog, 'screen_off', lambda: False),            # tests also run at night
                                    (watchdog, '_in_transcript', lambda *a: None)):     # nor the real conversations
            p = patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def links_allowed(self):
        """Nobody is there, the page that is open can be put back, and nothing else started the session."""
        for attr, value in (('on_screen', lambda path: 'local_aaaaaaaa-0000'), ('LINK_AFTER', 0)):
            p = patch.object(watchdog, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def load(self):
        with self.store._locked():
            return self.store._load()

    def claude(self, thread, name=None, now=None, link=LINK):
        now = self.now if now is None else now
        self.store.snapshot(thread, now=now, host='claude', link=link)
        if name:
            self.store.rename(thread, name, now=now)
        return thread


class BindTests(Base):
    def test_bind_takes_name_moves_pending_and_turns_auto_on(self):
        s, now = self.store, self.now
        old = self.claude('old-thread-aaaaaa', 'relay')
        s.set_front_desk(old, now=now)
        s.enable_auto(old, now=now)
        m1 = s.add('peer', 'one', to='relay', now=now + 1)
        m2 = s.add('peer', 'two', to='relay', now=now + 2)
        new = self.claude('new-thread-bbbbbb', now=now + 3, link=LINK.replace('1111', '9999'))
        out = s.bind('relay', new, host='claude', now=now + 4)
        self.assertEqual(out['renamed'], 'relay-old')
        self.assertEqual(out['moved'], 2)
        self.assertEqual(out['auto']['state'], 'active')
        msgs, state = self.load()
        self.assertEqual(state['sessions'][new]['name'], 'relay')
        self.assertEqual(state['sessions'][old]['name'], 'relay-old')
        self.assertFalse(state['sessions'][old]['shared'])
        self.assertNotIn(old, state['auto'])
        self.assertEqual(state['frontDesk'], new)
        for m in msgs:
            if m['id'] in (m1['id'], m2['id']):
                self.assertEqual((m['to'], m['toName'], m['status']), (new, 'relay', 'pending'))
                self.assertEqual(m['toLink'], LINK.replace('1111', '9999'))
        self.assertEqual(s.find('relay'), new)

    def test_bind_twice_picks_next_old_name_and_rebinding_self_is_harmless(self):
        s, now = self.store, self.now
        self.claude('a-thread-000001', 'name')
        self.claude('b-thread-000002', 'name-old')
        out = s.bind('name', 'c-thread-000003', host='claude', now=now)
        self.assertEqual(out['renamed'], 'name-old2')
        again = s.bind('name', 'c-thread-000003', host='claude', now=now + 1)
        self.assertIsNone(again['renamed'])
        self.assertEqual(again['moved'], 0)

    def test_bind_leaves_in_flight_delivery_with_old_holder(self):
        s, now = self.store, self.now
        old = self.claude('old-thread-cccccc', 'ww')
        m = s.add('peer', 'x', to='ww', now=now)
        s.reserve(m['id'], old, 'manual', now=now)
        out = s.bind('ww', 'new-thread-dddddd', host='claude', now=now + 1)
        self.assertEqual(out['moved'], 0)
        msgs, _ = self.load()
        self.assertEqual(next(x for x in msgs if x['id'] == m['id'])['to'], old)

    def test_a_name_given_for_one_space_is_not_shared_in_the_first_one(self):
        """2026-12-26: a chosen name counts as shared in the first space, so naming a session for another space let the
        machines of the first one reach it too."""
        s, now = self.store, self.now
        s.set_spaces(['first', 'second'])
        bound, own = 'c-thread-000009', s.register_named('by-hand', host='codex', space='second', now=now)
        s.bind('bound', bound, host='claude', space='second', now=now)
        s.bind('kept', 'c-thread-000010', host='claude', space='second', share=False, now=now)
        _, state = self.load()
        for t, spaces in ((bound, ['second']), (own, ['second']), ('c-thread-000010', [])):
            self.assertEqual((state['sessions'][t]['sharedIn'], state['sessions'][t]['shared']), (spaces, False))

    def test_an_address_made_inside_a_conversation_says_how_to_make_it_the_conversations_own(self):
        """2026-12-26: an agent registered its name in a Codex conversation; four messages waited there unseen."""
        import connector
        s = self.store
        for env, note in (({'CLAUDE_CODE_SESSION_ID': '', 'CODEX_THREAD_ID': 'cx-thread-1'}, True),
                          ({'CLAUDE_CODE_SESSION_ID': '', 'CODEX_THREAD_ID': ''}, False)):
            for command in (['register', 'painter', '--host', 'codex', '--space', 'second'], ['inbox', 'painter']):
                with patch.object(connector.inbox_store, 'default_runtime', return_value=s.root), \
                        patch.object(connector, 'load_spaces', return_value=[{'space': 'first'}, {'space': 'second'}]), \
                        patch.object(connector, 'publish_all', return_value=2), patch.dict(os.environ, env), \
                        patch('sys.stdout', io.StringIO()) as out:
                    connector.main(command)
                self.assertEqual('connector.py bind painter --space second' in out.getvalue(), note, (env, command))

    def test_bind_rejects_bad_name(self):
        with self.assertRaises(Refused):
            self.store.bind('Bad Name', 't-1', host='claude', now=self.now)


class ReleaseTests(Base):
    def test_release_refuses_pending_without_target_then_moves_them(self):
        s, now = self.store, self.now
        t = s.register_named('ghost', host='codex', now=now)
        keeper = self.claude('keeper-thread-1', 'keeper')
        m = s.add('peer', 'hello', to='ghost', now=now)
        with self.assertRaises(Refused):
            s.release('ghost', now=now + 300)
        out = s.release('ghost', move_to='keeper', now=now + 300)
        self.assertEqual(out['moved'], 1)
        msgs, state = self.load()
        self.assertNotIn(t, state['sessions'])
        self.assertIsNone(s.find('ghost'))
        self.assertEqual(next(x for x in msgs if x['id'] == m['id'])['to'], keeper)
        s.register_named('ghost', host='cli', now=now + 301)  # the name is free again

    def test_release_refuses_a_live_session_unless_forced_and_drops_its_desk(self):
        s, now = self.store, self.now
        t = self.claude('live-thread-eeeeee', 'busy')
        s.set_front_desk(t, now=now)
        with self.assertRaises(Refused):
            s.release('busy', now=now + 5)
        s.release('busy', force=True, now=now + 5)
        _, state = self.load()
        self.assertIsNone(state.get('frontDesk'))
        self.assertNotIn(t, state['auto'])


class ConsumerTests(Base):
    def test_claude_consumer_goes_stale_after_ttl(self):
        s, now = self.store, self.now
        t = self.claude('c-thread-ffffff', 'cc')
        s.enable_auto(t, now=now)
        self.assertEqual(s.consumer(t, now=now + 10)['consumer'], 'live')
        stale = s.consumer(t, now=now + CLAUDE_CONSUMER_TTL + 1)
        self.assertEqual(stale['consumer'], 'stale')
        self.assertIn('desktop app', stale['reason'])
        s.snapshot(t, now=now + 200, host='claude', link=LINK)
        self.assertEqual(s.consumer(t, now=now + 201)['consumer'], 'live')

    def test_a_dsh_session_is_live_while_its_panel_polls(self):
        s, now = self.store, self.now
        s.snapshot('session-dsh-1', now=now, host='dsh')
        s.enable_auto('session-dsh-1', now=now)
        self.assertEqual(s.consumer('session-dsh-1', now=now + 60)['consumer'], 'live')
        closed = s.consumer('session-dsh-1', now=now + CLAUDE_CONSUMER_TTL + 1)
        self.assertEqual(closed['consumer'], 'stale')
        self.assertIn('not open in DeepSeek Harness', closed['reason'])

    def test_an_antigravity_conversation_is_live_only_with_auto_on_and_its_sidecar_polling(self):
        s, now = self.store, self.now
        s.snapshot('ag-1', now=now, host='antigravity')
        view = s.consumer('ag-1', now=now)
        self.assertEqual(view['consumer'], 'none')
        self.assertIn('Antigravity', view['reason'])
        s.enable_auto('ag-1', now=now)
        s.snapshot('ag-1', now=now + 61, host='antigravity')      # a hook: the app runs, but nothing delivers
        self.assertEqual(s.consumer('ag-1', now=now + 61)['consumer'], 'unknown')
        s.snapshot('ag-1', now=now + 62, host='antigravity', auto_consumer=True)
        self.assertEqual(s.consumer('ag-1', now=now + 62)['consumer'], 'live')
        closed = s.consumer('ag-1', now=now + 62 + CLAUDE_CONSUMER_TTL)
        self.assertEqual(closed['consumer'], 'stale')
        self.assertIn('sidecar', closed['reason'])

    def test_a_cursor_chat_is_live_only_while_something_brings_messages_into_it(self):
        s, now = self.store, self.now
        s.snapshot('cu-1', now=now, host='cursor')
        s.enable_auto('cu-1', now=now)
        s.snapshot('cu-1', now=now + 61, host='cursor')      # a hook, or the page beside the chat
        view = s.consumer('cu-1', now=now + 61)
        self.assertEqual(view['consumer'], 'unknown')
        self.assertIn('/inbox', view['reason'])
        self.assertNotIn('bind', view['reason'])
        s.snapshot('cu-1', now=now + 62, host='cursor', auto_consumer=True)
        self.assertEqual(s.consumer('cu-1', now=now + 62)['consumer'], 'live')
        closed = s.consumer('cu-1', now=now + 62 + CLAUDE_CONSUMER_TTL)
        self.assertEqual(closed['consumer'], 'stale')
        self.assertIn('/inbox', closed['reason'])

    def test_the_auto_command_is_for_antigravity(self):
        import connector
        s = self.store
        s.snapshot('ag-000001', host='antigravity')
        s.snapshot('cx-000002', host='codex')
        names = {x['threadId']: x['name'] for x in s.sessions()}
        with patch.object(connector.inbox_store, 'default_runtime', return_value=s.root), \
                patch('sys.stdout', io.StringIO()) as out, patch('sys.stderr', io.StringIO()) as err:
            self.assertFalse(connector.main(['auto', names['ag-000001']]))
            self.assertTrue(s.snapshot_auto('ag-000001'))
            self.assertFalse(connector.main(['auto', names['ag-000001'], '--off']))
            self.assertFalse(s.snapshot_auto('ag-000001'))
            try:
                code = connector.main(['auto', names['cx-000002']])
            except SystemExit as stop:
                code = stop.code
        self.assertTrue(code)
        self.assertIn('Auto on', out.getvalue())
        self.assertIn('Inbox panel', out.getvalue() + err.getvalue() + str(code))

    def test_bind_always_records_the_app_of_the_session(self):
        """2026-12-24: a Codex conversation bound with --thread only had no host, so nothing delivered to it."""
        import connector
        s = self.store
        env = {'CLAUDE_CODE_SESSION_ID': '', 'CODEX_THREAD_ID': 'cx-thread-1'}
        host = lambda t: next(x['host'] for x in s.sessions() if x['threadId'] == t)  # noqa: E731
        with patch.object(connector.inbox_store, 'default_runtime', return_value=s.root), \
                patch.object(connector, 'load_spaces', return_value=[]), patch.dict(os.environ, env), \
                patch('sys.stdout', io.StringIO()), patch('sys.stderr', io.StringIO()) as err:
            self.assertFalse(connector.main(['bind', 'sound', '--thread', 'cx-thread-1']))
            self.assertEqual(host('cx-thread-1'), 'codex')
            with self.assertRaises(SystemExit):
                connector.main(['bind', 'other', '--thread', 'unknown-thread-2'])
            self.assertIn('--host', err.getvalue())
            self.assertIsNone(s.find('other'))
            self.assertFalse(connector.main(['bind', 'sound2', '--thread', 'cx-thread-1']))      # known: no --host needed
            os.environ['CODEX_THREAD_ID'] = ''
            self.assertFalse(connector.main(['bind', 'sound3', '--thread', 'cx-thread-1']))
            self.assertEqual(host('cx-thread-1'), 'codex')

    def test_without_a_relay_register_and_sessions_say_so(self):
        import connector
        with patch.object(connector.inbox_store, 'default_runtime', return_value=self.store.root), \
                patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': str(self.store.root)}), \
                patch.object(connector, 'load_spaces', return_value=[]), patch('sys.stdout', io.StringIO()) as out:
            self.assertFalse(connector.main(['register', 'solo', '--host', 'claude']))
            self.assertFalse(connector.main(['sessions']))
        self.assertIn('solo is registered (for this machine; no relay yet. ', out.getvalue())
        self.assertRegex(out.getvalue(), r'solo +claude +no relay yet')

    def test_cli_and_legacy_records_are_never_reported_live(self):
        s, now = self.store, self.now
        cli = s.register_named('cli-one', host='codex', now=now)
        self.assertEqual(s.consumer(cli, now=now)['consumer'], 'none')
        with s._locked():
            msgs, state = s._load()
            state['sessions']['legacy-thread-1'] = {'name': 'legacy', 'lastSeen': now}
            s._save_state(state)
        self.assertEqual(s.consumer('legacy-thread-1', now=now)['consumer'], 'unknown')

    def test_codex_uses_consumer_heartbeat(self):
        s, now = self.store, self.now
        t = 'codex-thread-123456'
        s.snapshot(t, now=now, host='codex')
        s.enable_auto(t, now=now)
        self.assertEqual(s.consumer(t, now=now)['consumer'], 'unknown')
        s.snapshot(t, now=now + 31, host='codex', auto_consumer=True)
        self.assertEqual(s.consumer(t, now=now + 32)['consumer'], 'live')
        self.assertEqual(s.consumer(t, now=now + 200)['consumer'], 'stale')


class SummaryAndWatchdogTests(Base):
    def setUp(self):
        super().setUp()
        s, now = self.store, self.now
        self.dead = self.claude('dead-thread-111111', 'dead')
        s.enable_auto(self.dead, now=now)
        s.add('peer', 'waiting', to='dead', now=now + 10)
        self.alive = self.claude('alive-thread-22222', 'alive', link=LINK.replace('1111', '2222'))
        s.enable_auto(self.alive, now=now)
        s.add('peer', 'busy here', to='alive', now=now + 10)
        self.later = now + 600
        s.snapshot(self.alive, now=self.later - 5, host='claude', link=LINK.replace('1111', '2222'))
        s.add('watchdog-test', 'x', to='alive', now=self.later - 1)

    def test_find_stuck_skips_live_and_recent(self):
        stuck = watchdog.find_stuck(self.store, self.later, 180)
        self.assertEqual([r['name'] for r in stuck], ['dead'])
        self.assertEqual(stuck[0]['consumer'], 'stale')
        self.assertEqual(stuck[0]['link'], LINK)

    def test_wake_respects_cooldown_and_alarm_is_sent_once(self):
        self.links_allowed()
        self.claude('coord-thread-3333', 'coord', link=LINK.replace('1111', '3333'))
        args = type('A', (), dict(after=180, wake=True, cooldown=600, max_wakes=1, alarm_to='coord'))()
        state = {}
        with patch.object(watchdog, 'open_link', return_value=True) as opened, redirect_stdout(io.StringIO()):
            watchdog.check(self.store, args, state, self.later)
            watchdog.check(self.store, args, state, self.later + 30)
        opened.assert_called_once_with(LINK)
        msgs, _ = self.load()
        alarms = [m for m in msgs if m['sender'] == 'watchdog']
        self.assertEqual(len(alarms), 1)
        self.assertIn('dead', alarms[0]['body'])
        self.assertIn('session id %s)' % LINK.split('session=')[1], alarms[0]['body'])
        self.assertIn('Do not open its link', alarms[0]['body'])

    def test_a_wake_that_did_not_help_is_retried_soon_then_at_the_cooldown(self):
        self.links_allowed()
        args = type('A', (), dict(after=180, wake=True, cooldown=120, first_retry=45, max_wakes=1, alarm_to=None))()
        state, woken = {}, []
        for step in range(0, 400, 5):
            with patch.object(watchdog, 'open_link', side_effect=lambda link: woken.append((link, step)) or True):
                watchdog.check(self.store, args, state, self.later + step, out=lambda *a: None)
        self.assertEqual([at for link, at in woken if link == LINK], [0, 45, 90, 210, 330])

    def test_a_retried_wake_moves_the_app_to_its_blank_page_first(self):
        self.links_allowed()
        args = type('A', (), dict(after=180, wake=True, cooldown=120, first_retry=45, max_wakes=1, alarm_to=None))()
        state, opened = {}, []
        for step in (0, 45):
            with patch.object(watchdog, 'open_link', side_effect=lambda link: opened.append(link) or True):
                watchdog.check(self.store, args, state, self.later + step, out=lambda *a: None)
        mine = [l for l in opened if l in (LINK, watchdog.PARK_LINK)]
        self.assertEqual(mine[0], LINK, 'the first wake opens the link alone')
        self.assertEqual(mine[-2:], [watchdog.PARK_LINK, LINK], 'a retry goes by the blank page')

    def test_open_link_only_accepts_claude_session_links(self):
        with patch('subprocess.run') as run:
            self.assertFalse(watchdog.open_link('https://example.com'))
            self.assertFalse(watchdog.open_link('claude://other'))
            run.assert_not_called()

    def test_health_summary(self):
        with patch('time.time', return_value=self.later):
            report = health_watch.snapshot(Path(self.root), Path(self.root) / 'home', now=self.later)
        summary = report['summary']
        self.assertEqual(sorted(summary['overdue']), ['alive', 'dead'])
        self.assertEqual(summary['autoNotPolled'], ['dead'])
        self.assertEqual(summary['oldestPendingSeconds'], 590)
        buf = io.StringIO()
        with redirect_stdout(buf):
            health_watch.print_health(report)
        self.assertIn('Auto on but nothing polling', buf.getvalue())
        json.dumps(report)


if __name__ == '__main__':
    unittest.main()


class WakerTests(Base):
    def test_connector_waker_wakes_a_stale_claude_session_once(self):
        self.links_allowed()
        import connector
        s, now = self.store, self.now
        t = self.claude('stale-thread-44444', 'stale')
        s.enable_auto(t, now=now)
        late = CLAUDE_CONSUMER_TTL + 40
        s.add('peer', 'hi', to='stale', now=now + late)
        w = connector.Waker()
        logged = []
        with patch.object(watchdog, 'open_link', return_value=True) as opened, \
                patch.object(connector, 'log', side_effect=lambda *a: logged.append(' '.join(map(str, a)))), \
                patch('time.time', side_effect=[now + late + 10] * 2 + [now + late + 20] * 2):
            w.tick(s)
            w.tick(s)
        opened.assert_called_once_with(LINK)
        self.assertTrue(any('woken' in line for line in logged))

    def test_waker_never_raises(self):
        import connector
        w = connector.Waker()
        with patch.object(watchdog, 'check', side_effect=MemoryError), patch.object(connector, 'log') as log:
            w.tick(self.store)
        log.assert_called_once()


class ReadAndAlarmTests(Base):
    def codex(self, thread, name):
        self.store.snapshot(thread, now=self.now, host='codex')
        self.store.rename(thread, name, now=self.now)
        self.store.enable_auto(thread, now=self.now)
        return thread

    def test_messages_read_with_ack_read_are_not_stuck_and_show_as_read(self):
        s, now = self.store, self.now
        t = self.codex('codex-thread-55555', 'cx')
        s.add('peer', 'old', to='cx', now=now + 1)
        s.record_read(t, now=now + 2)
        self.assertEqual(watchdog.find_stuck(s, now + 4000, 180), [])
        s.add('peer', 'new', to='cx', now=now + 3)
        stuck = watchdog.find_stuck(s, now + 4000, 180)
        self.assertEqual([r['pending'] for r in stuck], [1])
        report = health_watch.snapshot(Path(self.root), Path(self.root) / 'home', now=now + 4000)
        row = [r for r in report['sessions'] if r['name'] == 'cx'][0]
        self.assertEqual((row['pending'], row['unreadPending'], row['readNotHandled']), (2, 1, 1))
        self.assertEqual(report['summary']['readNotHandled'], ['cx'])

    def test_waker_alarms_the_front_desk_once_after_three_minutes(self):
        import connector
        # headless Codex delivery off: this checks the alarm for a target nothing can deliver to (and a test must
        # never start the real Codex CLI)
        patcher = patch.dict('os.environ', {'AGENT_MSG_DELIVERY_NO_CODEX_HEADLESS': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        s, now = self.store, self.now
        desk = self.claude('desk-thread-66666', 'desk')
        s.set_front_desk(desk, now=now)
        self.codex('codex-thread-77777', 'cx')
        s.add('peer', 'hi', to='cx', now=now + 1)
        w = connector.Waker()
        with patch.object(connector, 'log'):
            with patch('time.time', return_value=now + 60):
                w.tick(s)
            alarms = [m for m in self.load()[0] if m['sender'] == 'watchdog']
            self.assertEqual(alarms, [], 'no alarm before 3 minutes')
            for later in (now + 200, now + 400):
                w.last = 0
                with patch('time.time', return_value=later):
                    w.tick(s)
        alarms = [m for m in self.load()[0] if m['sender'] == 'watchdog']
        self.assertEqual(len(alarms), 1)
        self.assertEqual(alarms[0]['toName'], 'desk')
        self.assertIn('cx (codex)', alarms[0]['body'])

    def person(self, steps, shown=None):
        """Run the waker over `steps` [(seconds, idle seconds, event)], with a desktop app that logs the page it shows."""
        import connector
        tmp = tempfile.TemporaryDirectory()          # each run starts afresh
        self.addCleanup(tmp.cleanup)
        self.root, self.store = tmp.name, Store(tmp.name)
        s, now = self.store, self.now
        t = self.claude('stale-thread-99999', 'sleeper')
        s.enable_auto(t, now=now)
        at = now + CLAUDE_CONSUMER_TTL + 40
        m = s.add('peer', 'hi', to='sleeper', now=at)
        log, links, w = Path(self.root) / 'main.log', [], connector.Waker()

        def show(session):
            with open(log, 'a', encoding='utf-8') as f:
                f.write('2026-12-24 00:42:19 [info] [CCD] LocalSessions.setFocusedSession: sessionId=%s\n' % session)

        def opened(link):
            links.append(link)
            show(link.split('session=')[1] if 'session=' in link else 'null')
            return True
        if shown:
            show(shown)
        with patch.object(watchdog, 'open_link', side_effect=opened), patch.object(connector, 'log'), \
                patch.object(watchdog, 'app_log', return_value=log):
            for after, idle, event in steps:
                if event == 'polls':
                    s.snapshot(t, host='claude', link=LINK, now=at + after - 1)
                    if self.load()[0][-1]['status'] == 'pending':
                        s.reserve(m['id'], t, 'auto', epoch=self.load()[1]['auto'][t]['epoch'], now=at + after - 1)
                elif event:
                    show(event)
                w.last = 0
                with patch('time.time', return_value=at + after), patch.object(watchdog, 'idle_seconds', return_value=idle):
                    w.tick(s)
        return links

    HOME = 'local_aaaaaaaa-0000'

    BACK = 'claude://code/continue?session=' + HOME

    def test_nothing_is_opened_while_someone_may_be_at_the_computer(self):
        """Reported twice (2026-12-24, 12-25): reading for a minute was enough to be thrown off the page."""
        self.assertEqual(self.person([(5, 0, None), (200, 60, None), (900, 300, None), (5000, 599, None)], self.HOME), [])
        self.assertEqual(self.person([(5, None, None), (900, None, None)], self.HOME), [], 'not known: maybe someone')

    def test_the_link_is_the_last_resort_and_the_page_that_was_open_comes_back(self):
        links = self.person([(5, 7200, None), (180, 7375, None), (190, 7385, None), (195, 7390, 'polls'), (200, 7395, None)],
                            self.HOME)
        self.assertEqual(links, [LINK, self.BACK])

    def test_the_page_comes_back_at_once_when_someone_returns(self):
        self.assertEqual(self.person([(5, 7200, None), (190, 7385, None), (195, 1, None), (200, 0, None)], self.HOME),
                         [LINK, self.BACK])

    def test_someone_who_moved_to_another_page_is_left_there(self):
        for page in ('local_bbbbbbbb-0000', 'session_01AbCdEf', 'null'):
            self.assertEqual(self.person([(5, 7200, None), (190, 7385, None), (195, 2, page), (200, 1, 'polls')], self.HOME),
                             [LINK], page)

    def test_a_page_that_cannot_be_put_back_is_never_left(self):
        for page in ('session_01AbCdEf', 'null', None):
            self.assertEqual(self.person([(5, 7200, None), (5000, 9000, None)], page), [], page)

    def test_a_page_that_already_shows_the_stopped_session_ends_up_open_again(self):
        links = self.person([(5, 7200, None), (190, 7385, None), (195, 7390, 'polls')], LINK.split('session=')[1])
        self.assertEqual(links, [watchdog.PARK_LINK, LINK])

    def test_a_full_screen_app_is_never_interrupted(self):
        with patch.object(watchdog, 'full_screen', lambda: True):
            self.assertEqual(self.person([(5, 7200, None), (5000, 12000, None)], self.HOME), [])

    def test_the_front_desk_is_told_not_to_open_the_link_of_a_held_session(self):
        self.claude('coord-thread-3333', 'coord', link=LINK.replace('1111', '3333'))
        t = self.claude('dead-thread-2222', 'dead')
        self.store.enable_auto(t, now=self.now)
        later = self.now + CLAUDE_CONSUMER_TTL + 600
        self.store.add('peer', 'hi', to='dead', now=later - 590)
        args = type('A', (), dict(after=180, wake=True, cooldown=600, max_wakes=1, alarm_to='coord'))()
        state = {}
        with patch.object(watchdog, 'idle_seconds', lambda: 1), patch.object(watchdog, 'open_link') as opened:
            for after in (0, 5, 21):
                watchdog.check(self.store, args, state, later + after, out=lambda *_: None)
        opened.assert_not_called()
        body = [m['body'] for m in self.load()[0] if m['sender'] == 'watchdog'][0]
        self.assertIn('Do not open its link', body)
        self.assertNotIn('Open it:', body)

    def test_with_the_screen_off_the_front_desk_is_asked_at_once_and_the_link_waits_for_the_screen(self):
        self.claude('coord-thread-3333', 'coord', link=LINK.replace('1111', '3333'))
        t = self.claude('dead-thread-2222', 'dead')
        self.store.enable_auto(t, now=self.now)
        later = self.now + CLAUDE_CONSUMER_TTL + 600
        self.store.add('peer', 'hi', to='dead', now=later - 30)
        args = type('A', (), dict(after=20, wake=True, cooldown=120, max_wakes=1, alarm_to='coord', alarm_after=180))()
        self.links_allowed()
        state, idle = {}, patch.object(watchdog, 'idle_seconds', lambda: 9000)
        with idle, patch.object(watchdog, 'open_link', return_value=True) as opened:
            with patch.object(watchdog, 'screen_off', lambda: True):
                for after, told in ((0, 0), (5, 0), (15, 0), (20, 1), (200, 1)):
                    watchdog.check(self.store, args, state, later + after, out=lambda *_: None)
                    alarms = [m['body'] for m in self.load()[0] if m['sender'] == 'watchdog']
                    self.assertEqual(len(alarms), told, 'told once, when no running session took it up (%d s)' % after)
            opened.assert_not_called()
            self.assertIn('the screen is off', alarms[0])
            self.assertIn('send that session a short message', alarms[0])
            self.assertIn('Do not open its link', alarms[0])
            watchdog.check(self.store, args, state, later + 205, out=lambda *_: None)
            opened.assert_called_once_with(LINK)        # the screen is on again

    def test_a_running_session_starts_a_stopped_one_without_opening_it(self):
        s, root, sid = self.store, self.store.root, LINK.split('session=')[1]
        self.claude('coord-thread-3333', 'coord', link=LINK.replace('1111', '3333'))
        t = self.claude('dead-thread-2222', 'dead')
        s.enable_auto(t, now=self.now)
        at = self.now + CLAUDE_CONSUMER_TTL + 600
        s.add('peer', 'hi', to='dead', now=at - 30)
        args = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to='coord', alarm_after=180))()
        state, lines = {}, []

        def check(after):
            watchdog.check(s, args, state, at + after, out=lines.append)
            return [m for m in self.load()[0] if m['sender'] == 'watchdog']
        with patch.object(watchdog, 'idle_seconds', lambda: 1), patch.object(watchdog, 'open_link') as opened:
            check(0)
            self.assertIsNone(watchdog.claim_ask(root, 'local_other', at), 'its own plugin may only be late')
            check(5)
            self.assertIsNone(watchdog.claim_ask(root, sid, at + 6), 'not by itself')
            self.assertIsNone(watchdog.claim_ask(root, 'local_other', at + 200), 'nobody renews it: not wanted any more')
            self.assertEqual(watchdog.claim_ask(root, 'local_other', at + 6), {'session': sid, 'name': 'dead'})
            self.assertIsNone(watchdog.claim_ask(root, 'local_third', at + 6), 'one session only')
            self.assertTrue(watchdog.answer_ask(root, sid, True, 'delivery: delivered', by='helper', now=at + 7))
            self.assertEqual(check(10), [], 'the front desk is not bothered')
            check(15)
            self.assertEqual(len([l for l in lines if 'started by helper without opening it' in l]), 1)
            self.assertIsNone(watchdog.claim_ask(root, 'local_other', at + 16), 'no second message')
            s.snapshot(t, host='claude', link=LINK, now=at + 18)          # it runs again
            check(20)
            self.assertEqual(watchdog.ask_view(root, sid), (None, None))
            self.assertEqual(list((Path(root) / 'wake').iterdir()), [])
            opened.assert_not_called()

    def test_who_started_it_is_logged_even_when_it_runs_before_the_next_check(self):
        s, root, sid, lines = self.store, self.store.root, LINK.split('session=')[1], []
        t = self.claude('dead-thread-2222', 'dead')
        s.enable_auto(t, now=self.now)
        at = self.now + CLAUDE_CONSUMER_TTL + 600
        s.add('peer', 'hi', to='dead', now=at - 30)
        args, state = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to=None))(), {}
        for after in (0, 5):
            watchdog.check(s, args, state, at + after, out=lines.append)
        watchdog.claim_ask(root, 'local_other', at + 6)
        watchdog.answer_ask(root, sid, True, 'delivery: delivered', by='helper', now=at + 7)
        s.snapshot(t, host='claude', link=LINK, now=at + 8)
        watchdog.check(s, args, state, at + 10, out=lines.append)
        self.assertEqual([l for l in lines if 'without opening it' in l],
                         ['  -> dead: started by helper without opening it (delivery: delivered)'])

    def test_a_session_that_does_not_start_is_asked_for_less_and_less_often(self):
        s, root, sid = self.store, self.store.root, LINK.split('session=')[1]
        t = self.claude('dead-thread-2222', 'dead')
        s.enable_auto(t, now=self.now)
        at = self.now + CLAUDE_CONSUMER_TTL + 600
        s.add('peer', 'hi', to='dead', now=at - 30)
        args = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to=None))()
        state, sent = {}, []
        with patch.object(watchdog, 'idle_seconds', lambda: 1):
            for after in range(0, 6000, 5):
                watchdog.check(s, args, state, at + after, out=lambda *_: None)
                if watchdog.claim_ask(root, 'local_other', at + after):
                    sent.append(after)
                    watchdog.answer_ask(root, sid, True, now=at + after)
        self.assertEqual(sent, [5, 125, 1025, 4625])

    def test_a_session_that_cannot_send_leaves_it_to_another_three_times_at_most(self):
        root, sid = self.store.root, 'local_dead'
        watchdog.ask(root, sid, 'dead', self.now)
        for n in range(3):
            self.assertTrue(watchdog.claim_ask(root, 'local_%d' % n, self.now))
            watchdog.answer_ask(root, sid, False, 'no such tool', now=self.now)
        self.assertIsNone(watchdog.claim_ask(root, 'local_9', self.now))
        self.assertEqual(watchdog.ask_view(root, sid)[0], 'failed')
        self.assertFalse(watchdog.answer_ask(root, sid, True), 'no longer wanted')
        with self.assertRaises(ValueError):
            watchdog.ask(root, '../x', 'x', self.now)

    def test_the_page_comes_back_only_after_every_session_a_link_can_wake(self):
        s, now = self.store, self.now
        self.links_allowed()
        t = self.claude('woken-thread-13131', 'woken')
        s.snapshot(t, host='claude', link=LINK, now=now + 70)
        args = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to=None, park=True))()

        def links(host, consumer):
            row = {'threadId': 'other', 'name': 'other', 'host': host, 'consumer': consumer, 'reason': None, 'link': None,
                   'lastPollAt': None, 'askedAt': now, 'pending': 1, 'oldestAt': now, 'messageIds': ['x']}
            with patch.object(watchdog, 'find_stuck', return_value=[row]), \
                    patch.object(watchdog, 'on_screen', return_value=LINK.split('session=')[1]), \
                    patch.object(watchdog, 'open_link', return_value=True) as opened:
                watchdog.check(s, args, {'wakes': {t: now + 65}, 'home': {'session': self.HOME, 'woken': [LINK.split('session=')[1]]}},
                               now + 80, out=lambda *_: None)
            return [c.args[0] for c in opened.call_args_list]
        self.assertEqual(links('claude', 'asking'), [self.BACK])
        self.assertEqual(links('codex', 'none'), [self.BACK])
        self.assertEqual(links('claude', 'stale'), [], 'it still has to be woken')

    def test_a_session_the_app_log_says_was_stopped_is_woken_without_waiting_for_its_heartbeat(self):
        import time
        s, now = self.store, self.now
        t = self.claude('stale-thread-77777', 'evicted')
        s.enable_auto(t, now=now)
        s.add('peer', 'hi', to='evicted', now=now + 20)
        sid, path = LINK.split('session=')[1], Path(self.root) / 'main.log'

        def found(*events, at=now + 30):
            path.write_text(''.join('%s [info] %s\n' % (
                time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(when)), what) for when, what in events), encoding='utf-8')
            with patch.object(watchdog, 'app_log', return_value=path):
                return [r['consumer'] for r in watchdog.find_stuck(s, at, 3)]
        pause = '[CCD] Pausing session %s (governor_evict)' % sid
        warm = '[CCD] Warming session %s' % sid
        self.assertEqual(found(), [], 'polled 30 s ago and no word of a stop: live')
        self.assertEqual(found((now + 10, pause)), ['stopped'])
        self.assertEqual(found((now + 10, 'Stopping session %s' % sid)), ['stopped'])
        self.assertEqual(found((now + 28, pause)), [], 'the app may start it again at once')
        self.assertEqual(found((now + 10, pause), (now + 11, warm)), [], 'started again')
        self.assertEqual(found((now - 60, pause)), [], 'it has polled since')
        self.assertEqual(found((now + 10, pause.replace(sid, 'local_0000'))), [], 'another session')
        self.assertEqual(found((now + 10, 'Starting app {')), ['stopped'], 'an app launch leaves none running')
        self.assertEqual(found((now + 10, 'Starting app {'), (now + 12, warm)), [])

    def test_a_message_lost_when_the_app_stopped_the_session_is_queued_again(self):
        import time
        s, now = self.store, self.now
        t = self.claude('lost-thread-55555', 'loser')
        s.enable_auto(t, now=now)
        sid, path = LINK.split('session=')[1], Path(self.root) / 'main.log'
        path.write_text('%s [info] [CCD] Pausing session %s (x)\n' % (
            time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now + 9)), sid), encoding='utf-8')
        epoch = self.load()[1]['auto'][t]['epoch']

        def handed(at):
            m = s.add('peer', 'hi', to='loser', now=at - 1)
            s.reserve(m['id'], t, 'auto', epoch=epoch, now=at)
            return m['id']

        def status(mid):
            return next(m['status'] for m in self.load()[0] if m['id'] == mid)
        lost = handed(now + 10)
        home = Path(self.root) / 'claude'
        (home / 'projects' / 'p').mkdir(parents=True)
        record = home / 'projects' / 'p' / ('%s.jsonl' % t)
        with patch.object(watchdog, 'app_log', return_value=path), \
                patch.object(watchdog, '_in_transcript', self.real_in_transcript), \
                patch.dict('os.environ', {'CLAUDE_CONFIG_DIR': str(home)}):
            self.assertEqual(watchdog.recover_lost(s, {}, now + 80), [], 'no record to check against: left alone')
            record.write_text('{"text": "message id %s"}' % lost, encoding='utf-8')
            self.assertEqual(watchdog.recover_lost(s, {}, now + 80), [], 'it did take it')
            record.write_text('{"text": "other"}', encoding='utf-8')
            self.assertEqual(watchdog.recover_lost(s, {}, now + 40), [], 'too soon')
            self.assertEqual(watchdog.recover_lost(s, {}, now + 3 * 3600), [], 'too old')
            self.assertEqual(watchdog.recover_lost(s, {}, now + 80), [lost])
            self.assertEqual(status(lost), 'pending')
            again = s.reserve(lost, t, 'auto', epoch=epoch, now=now + 81)
            self.assertIn('first hand-over was lost', again['deliveryText'])
            self.assertEqual(watchdog.recover_lost(s, {}, now + 150), [], 'the app did not stop it since: under way')
            s.finish(lost, 'unknown', now=now + 151)
            self.assertEqual(watchdog.recover_lost(s, {}, now + 152), [], 'unknown, and the session lives: it may arrive')

            def stop(at):
                with open(path, 'a', encoding='utf-8') as f:
                    f.write('%s [info] [CCD] Pausing session %s (x)\n' % (
                        time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(at)), sid))
            stop(now + 151)
            self.assertEqual(watchdog.recover_lost(s, {}, now + 152), [lost])
            s.reserve(lost, t, 'auto', epoch=epoch, now=now + 153)
            s.finish(lost, 'unknown', now=now + 154)
            stop(now + 155)
            self.assertEqual(watchdog.recover_lost(s, {}, now + 250), [], 'twice at most')
            done = handed(now + 155)
            s.finish(done, 'submitted', now=now + 156)
            self.assertEqual((watchdog.recover_lost(s, {}, now + 250), status(done)), ([], 'submitted'))
            # An older plugin hands over while the session is busy: the message can wait in the app past the deadline.
            slow = handed(now + 300)
            s.snapshot(t, host='claude', link=LINK, now=now + 300 + 3601)
            self.assertEqual(status(slow), 'unknown')
            self.assertEqual(watchdog.recover_lost(s, {}, now + 300 + 3700), [], 'expired, but it may still arrive')

    def test_two_processes_can_save_the_watchdog_state(self):
        import threading
        import time
        path, now, errors = Path(self.root) / 'watchdog-state.json', time.time(), []
        mine = {'wakes': {'a': now - 50, 'b': now - 5}, 'alarmed': {'m': now}}
        watchdog.save_state(path, {'wakes': {'a': now - 10, 'c': now - 20, 'old': now - 90000}})   # send.py, meanwhile
        watchdog.save_state(path, mine)
        self.assertEqual(watchdog.load_state(path), {'wakes': {'a': now - 10, 'b': now - 5, 'c': now - 20}, 'alarmed': {'m': now}})

        def save(n):
            try:
                for _ in range(20):
                    watchdog.save_state(path, {'wakes': {}, 'by': n})
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=save, args=(n,)) for n in range(3)]
        for x in threads:
            x.start()
        for x in threads:
            x.join()
        self.assertEqual(errors, [])
        self.assertIn(watchdog.load_state(path)['by'], range(3))
        self.assertEqual([p.name for p in Path(self.root).glob('.watchdog-state*')], [])

    def test_only_a_session_link_is_opened(self):
        with patch.object(watchdog.subprocess, 'run') as run:
            run.return_value.returncode = 0
            for bad in (LINK + '&x=1', LINK + '\n', LINK + ' --flag', 'claude://code/continue?session=local_', 'https://x', None):
                self.assertFalse(watchdog.open_link(bad), bad)
            run.assert_not_called()
            self.assertTrue(watchdog.open_link(LINK))

    def test_bind_tells_of_a_hand_over_and_leaves_pull_inboxes_alone(self):
        s, now = self.store, self.now
        t = self.claude('busy-thread-77777', 'busy')
        s.enable_auto(t, now=now)
        epoch = self.load()[1]['auto'][t]['epoch']
        m = s.add('peer', 'hi', to='busy', now=now)
        s.reserve(m['id'], t, 'auto', epoch=epoch, now=now + 1)
        out = s.bind('busy', 'new-thread-88888', host='claude', now=now + 30)
        self.assertEqual((out['renamed'], out['delivering'], out['moved']), ('busy-old', 1, 0))
        with s._locked():
            state = s._load()[1]
            state['sessions'][t]['pullMailbox'] = True
            s._save_state(state)
        for args in (('busy-old', 'new-thread-99999'), ('other', t)):
            with self.assertRaisesRegex(Refused, 'cannot be bound'):
                s.bind(*args, host='claude', now=now + 31)
        self.assertNotIn('new-thread-99999', self.load()[1]['sessions'], 'a refusal changes nothing')

    def test_the_conversation_record_is_searched_in_pieces(self):
        home = Path(self.root) / 'claude'
        (home / 'projects' / 'p').mkdir(parents=True)
        record = home / 'projects' / 'p' / 'thread-1.jsonl'
        with patch.dict('os.environ', {'CLAUDE_CONFIG_DIR': str(home)}):
            for before in (0, (1 << 20) - 6, (1 << 20) - 12, 1 << 20, 3 << 20):
                record.write_bytes(b'x' * before + b'abcdef012345' + b'y' * 100)
                self.assertIs(self.real_in_transcript('thread-1', 'abcdef012345'), True, before)
            self.assertIs(self.real_in_transcript('thread-1', 'abcdef012346'), False)

    def test_a_failing_lost_message_check_does_not_stop_the_wake(self):
        self.links_allowed()
        s, now = self.store, self.now
        t = self.claude('stale-thread-12121', 'sleeper')
        s.enable_auto(t, now=now)
        at = now + CLAUDE_CONSUMER_TTL + 40
        s.add('peer', 'hi', to='sleeper', now=at)
        with patch.object(watchdog, 'recover_lost', side_effect=MemoryError), \
                patch.object(watchdog, 'open_link', return_value=True) as opened:
            args = type('A', (), dict(after=3, wake=True, cooldown=120, max_wakes=1, alarm_to=None))()
            watchdog.check(s, args, {}, at + 5, out=lambda *_: None)
        opened.assert_called_once_with(LINK)

    def test_a_session_waiting_on_a_permission_prompt_is_alarmed_once_and_left_alone(self):
        import connector
        import time
        s, now = self.store, self.now
        desk = self.claude('desk-thread-66666', 'desk')
        s.set_front_desk(desk, now=now)
        t = self.claude('ask-thread-66666', 'asker')
        s.enable_auto(t, now=now)
        s.add('peer', 'hi', to='asker', now=now + 20)
        sid, path = LINK.split('session=')[1], Path(self.root) / 'main.log'
        ask = 'Emitted tool permission request aa-1 for Bash in session %s' % sid

        def write(*events):
            path.write_text(''.join('%s [info] %s\n' % (
                time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(when)), what) for when, what in events), encoding='utf-8')

        def found(*events):
            write(*events)
            return [r['consumer'] for r in watchdog.find_stuck(s, now + 40, 3)]
        w, alarms = connector.Waker(), lambda: [m for m in self.load()[0] if m['sender'] == 'watchdog']
        with patch.object(watchdog, 'app_log', return_value=path), patch.object(connector, 'log'), \
                patch.object(watchdog, 'open_link', return_value=True) as opened:
            self.assertEqual(found((now + 10, ask)), ['asking'])
            for after in ('Permission request aa-1 for Bash aborted', '[Stop hook] Query completed for session %s' % sid,
                          'Mapping internal session %s to CLI session x' % sid, '[CCD] Warming session %s' % sid):
                self.assertEqual(found((now + 10, ask), (now + 12, after)), [], after)
            self.assertEqual(found((now + 10, ask), (now + 12, 'Permission request bb-2 for Bash aborted')), ['asking'])
            self.assertEqual(found((now + 10, ask), (now + 12, '[CCD] Pausing session %s (x)' % sid)), ['stopped'])
            self.assertEqual(found((now + 10, ask.replace(sid, 'local_0000'))), [], 'another session')

            write((now + 10, ask))
            for step in range(6):
                s.snapshot(t, host='claude', link=LINK, now=now + 40 + step * 60)     # it still polls
                s.add('peer', 'more', to='asker', now=now + 41 + step * 60)
                w.last = 0
                with patch('time.time', return_value=now + 45 + step * 60):
                    w.tick(s)
                if step < 3:
                    self.assertEqual(alarms(), [], 'the user may answer it in the first minutes')
            opened.assert_not_called()
        self.assertEqual(len(alarms()), 1, 'one alarm per prompt, not per message')
        self.assertIn('permission prompt (Bash)', alarms()[0]['body'])

    def test_a_claude_session_is_woken_first_and_alarmed_only_if_the_wake_did_not_help(self):
        self.links_allowed()
        import connector
        s, now = self.store, self.now
        desk = self.claude('desk-thread-66666', 'desk')
        s.set_front_desk(desk, now=now)
        t = self.claude('stale-thread-88888', 'busy')
        s.enable_auto(t, now=now)
        late = CLAUDE_CONSUMER_TTL + 600
        s.add('peer', 'hi', to='busy', now=now + late - 600)   # waited 10 min already when its beat lapsed
        w = connector.Waker()
        alarms = lambda: [m for m in self.load()[0] if m['sender'] == 'watchdog']
        with patch.object(watchdog, 'open_link', return_value=True) as opened, patch.object(connector, 'log'):
            with patch('time.time', return_value=now + late):
                w.tick(s)
            opened.assert_called_once()
            self.assertEqual(alarms(), [], 'woken, not alarmed, in the same check')
            for step in range(1, 5):   # rewoken every cooldown; still stuck 3 minutes after it began -> one alarm
                w.last = 0
                with patch('time.time', return_value=now + late + step * 60):
                    w.tick(s)
                if step < 3:
                    self.assertEqual(alarms(), [], 'stuck %d s: no alarm yet' % (step * 60))
        self.assertEqual(len(alarms()), 1, 'still stuck 3 minutes after it began: one alarm')
