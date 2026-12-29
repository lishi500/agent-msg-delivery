"""Delivery to Perplexity sessions: a stand-in for the CLI, run as a real process, that answers as the CLI's docs say."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import connect  # noqa: E402
import perplexity_cli  # noqa: E402
import watchdog  # noqa: E402
from inbox_store import Store, StoreError  # noqa: E402

SESSION = '00000000-0000-4000-8000-000000000001'
FAKE = r'''
import json, os, sys, time
from pathlib import Path
here = Path(sys.argv[1]); args = sys.argv[2:]
how = json.loads((here / 'how.json').read_text())
with open(here / 'calls.jsonl', 'a', encoding='utf-8') as f:
    text = sys.stdin.buffer.read().decode('utf-8') if args[-1] == '-' else None
    f.write(json.dumps({'args': args, 'text': text, 'task': os.environ.get('PERPLEXITY_TASK_ID')}) + '\n')
if args[2:3] == ['pending']:
    print(how.get('pending', '{"status": "completed", "pending": null}')); sys.exit(how.get('pendingExit', 0))
for event in how['events']:
    if event == 'wait':
        while not (here / 'go').exists():
            time.sleep(0.02)
        continue
    print(json.dumps(event), flush=True)
sys.exit(how.get('exit', 0))
'''
STARTED = {'type': 'session.started', 'thread_id': SESSION, 'resumed': True}
TURN, DONE = {'type': 'turn.started', 'turn_key': 't1'}, {'type': 'turn.completed', 'turn_key': 't1', 'status': 'completed'}


def failed(code):
    return {'type': 'error', 'error': 'no', 'code': code}


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fake.py').write_text(FAKE, encoding='utf-8')
        self.how(events=[STARTED, TURN, DONE])
        self.store = Store(self.root / 'inbox')
        self.store.bind('pplx', SESSION, host='perplexity')
        self.logs = []
        for name, value in (('LOOK', 0.02), ('AFTER', 0), ('FINISH_RETRY', 0.02), ('cli', lambda: [sys.executable, str(self.root / 'fake.py'), str(self.root)])):
            p = patch.object(perplexity_cli, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.p = self.connector()
        self.addCleanup(self.go)

    def connector(self):
        return perplexity_cli.Perplexity(self.root / 'perplexity', log=self.logs.append)

    def how(self, **how):
        (self.root / 'how.json').write_text(json.dumps(how), encoding='utf-8')

    def go(self):
        (self.root / 'go').touch()

    def until(self, what):
        end = time.time() + 20
        while not what():
            self.assertLess(time.time(), end, self.logs)
            time.sleep(0.02)

    def deliver(self, p=None):
        p = p or self.p
        p.tick(self.store)
        self.until(lambda: not p.busy)

    def load(self):
        with self.store._locked():      # a delivery writes at the same time
            return self.store._load()

    def msg(self, mid):
        return next(m for m in self.load()[0] if m['id'] == mid)

    def send(self, text='please build it'):
        return self.store.add('lead', text, to=SESSION)['id']

    def execs(self):
        path = self.root / 'calls.jsonl'
        calls = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
        return [c for c in calls if c['args'][1] == 'exec']

    def test_a_message_goes_in_once_as_a_follow_up(self):
        mid = self.send('做个 "测试"\n第二行 & | < >')
        with patch.dict(os.environ, PERPLEXITY_TASK_ID='another-session'):
            self.deliver()
        self.deliver()
        m = self.msg(mid)
        self.assertEqual((m['status'], m['completion'], m.get('hostQueue')), ('submitted', 'host_accepted', None))
        call, = self.execs()
        self.assertEqual(call['args'][-3:], ['--resume', SESSION, '-'])
        self.assertIn('做个 "测试"\n第二行 & | < >', call['text'].replace('\r\n', '\n'))
        self.assertIn('Message from lead', call['text'])
        self.assertIsNone(call['task'])
        self.assertNotIn('--timeout', call['args'])     # it would stop the agent's work
        self.assertEqual(list((self.root / 'perplexity').iterdir()), [])

    def test_the_next_message_waits_for_the_end_of_the_turn(self):
        self.how(events=[STARTED, TURN, 'wait', DONE])
        one, two = self.send('one'), self.send('two')
        self.p.tick(self.store)
        self.until(lambda: self.msg(one)['status'] == 'submitted')
        self.p.tick(self.store)
        self.assertEqual((self.msg(two)['status'], len(self.execs())), ('pending', 1))
        self.until(lambda: self.store.consumer(SESSION)['consumer'] == 'live')
        self.assertEqual(watchdog.find_stuck(self.store, time.time() + 170, 3), [])   # a long turn is no reason for an alarm
        self.go()
        self.until(lambda: not self.p.busy)
        self.deliver()
        self.assertEqual((self.msg(two)['status'], len(self.execs())), ('submitted', 2))

    def test_auto_switched_on_again_during_a_turn_is_no_reason_for_an_alarm(self):
        now = time.time()
        self.send('waits')
        self.store.enable_auto(SESSION, now=now)
        self.assertIsNone(self.store.consumer(SESSION, now=now)['lastPollAt'])      # the new record has no report yet
        self.assertEqual(watchdog.find_stuck(self.store, now + 60, 3), [])
        self.assertEqual(len(watchdog.find_stuck(self.store, now + watchdog.FIRST_BEAT + 1, 3)), 1)

    def test_nothing_is_sent_while_the_user_is_asked_something(self):
        for answer in ('{"status": "blocked", "pending": null}', '{"status": "running", "pending": {"kind": "approval"}}', '{"pending": null}', '[]', 'what?', ''):
            self.how(pending=answer, events=[STARTED, TURN, DONE])
            mid = self.send(answer or 'empty')
            self.p.paused.clear()
            self.deliver()
            self.assertEqual(self.msg(mid)['status'], 'pending', answer)
        self.assertEqual(self.execs(), [])
        self.assertIn('waits for an answer', self.store.consumer(SESSION)['reason'])
        self.how(pending='{"status": "running", "pending": null}', events=[STARTED, TURN, DONE])
        self.p.paused.clear()
        self.deliver()
        self.assertEqual(len(self.execs()), 1)
        self.assertIsNone(self.store.consumer(SESSION)['reason'])

    def test_an_approval_in_the_turn_holds_the_next_message(self):
        self.how(events=[STARTED, TURN, {'type': 'interaction.requested', 'kind': 'approval'}, failed('interaction_required')], exit=5)
        mid = self.send()
        self.deliver()
        self.assertEqual(self.msg(mid)['status'], 'submitted')
        self.assertGreater(self.p.paused[SESSION], time.time())
        self.assertIn('waits for an answer', self.store.consumer(SESSION)['reason'])

    def test_a_refusal_before_the_start_puts_the_message_back(self):
        for code, word in (('credits_exhausted', 'credits'), ('sign_in_required', 'signed out'), ('not_enabled', 'paid plan')):
            self.how(events=[failed(code)], exit=9)
            mid = self.send()
            self.p.paused.clear()
            self.deliver()
            self.assertEqual(self.msg(mid)['status'], 'pending')
            self.assertIn(word, self.store.consumer(SESSION)['reason'])
            before = len(self.execs())
            self.deliver()
            self.assertEqual(len(self.execs()), before)     # left alone for a while
        self.how(events=[STARTED, TURN, DONE])
        self.p.paused.clear()
        self.deliver()
        self.assertEqual(sum(m['status'] == 'submitted' for m in self.load()[0]), 1)

    def test_an_unclear_end_is_never_sent_again(self):
        for events in ([], [failed('runtime_failed')], [failed('status_unavailable')], [STARTED, failed('credits_exhausted')]):
            self.how(events=events, exit=1)
            mid = self.send()
            self.p.paused.clear()
            self.deliver()
            self.assertEqual(self.msg(mid)['status'], 'unknown', events)
        self.assertGreater(self.p.paused[SESSION], time.time() + 600)   # out of credits: the next ones are not used up
        self.assertEqual(len(self.execs()), 4)

    def test_a_message_behind_a_running_turn_is_not_unknown(self):
        self.how(events=[STARTED, 'wait', TURN, DONE])
        mid = self.send()
        with patch.object(perplexity_cli, 'QUEUED_AFTER', 0):
            self.p.tick(self.store)
            self.until(lambda: self.msg(mid)['status'] == 'submitted')
            self.assertEqual(self.msg(mid)['hostQueue'], 'perplexity')
            self.go()
            self.until(lambda: not self.p.busy)
        self.assertNotIn('hostQueue', self.msg(mid))

    def test_a_new_connector_follows_the_running_turn(self):
        """The connector stops while exec runs: started here as its own process, as the old connector left it."""
        self.how(events=['wait', STARTED, TURN, DONE])
        mid = self.send()
        epoch = self.load()[1]['auto'][SESSION]['epoch']
        self.store.reserve(mid, SESSION, 'headless', epoch=epoch)
        folder = self.root / 'perplexity'
        folder.mkdir()
        proc = self.p._launch(perplexity_cli.cli(), SESSION, 'text', folder / (mid + '.ndjson'))
        self.addCleanup(proc.wait, 20)
        (folder / (mid + '.job')).write_text(json.dumps({'session': SESSION, 'name': 'pplx', 'message': mid, 'pid': proc.pid}))
        other = self.send('second')
        new = self.connector()
        new.tick(self.store)
        time.sleep(0.2)
        self.assertEqual((self.msg(mid)['status'], self.msg(other)['status']), ('submitting', 'pending'))
        self.go()
        self.until(lambda: not new.busy)
        self.assertEqual((self.msg(mid)['status'], len(self.execs())), ('submitted', 1))

    def test_a_turn_lost_with_the_computer_does_not_block_the_session(self):
        mid = self.send()
        self.store.reserve(mid, SESSION, 'headless', epoch=self.load()[1]['auto'][SESSION]['epoch'])
        folder = self.root / 'perplexity'
        folder.mkdir()
        (folder / (mid + '.job')).write_text(json.dumps({'session': SESSION, 'name': 'pplx', 'message': mid}))
        self.deliver()
        self.assertEqual((self.msg(mid)['status'], self.execs()), ('unknown', []))

    def test_a_busy_inbox_does_not_end_the_following_of_a_turn(self):
        real, fails = self.store.snapshot, [StoreError('busy')] * 2

        def snapshot(*args, **more):
            if fails:
                raise fails.pop()
            return real(*args, **more)
        mid = self.send()
        with patch.object(self.store, 'snapshot', snapshot):
            self.deliver()
        self.assertEqual((self.msg(mid)['status'], fails), ('submitted', []))
        self.assertNotIn(SESSION, self.p.paused)

    def test_auto_off_and_other_apps_are_left_alone(self):
        self.store.disable_auto(SESSION)
        self.send()
        self.store.bind('cx', 'codex-thread-1', host='codex')
        self.store.add('lead', 'x', to='codex-thread-1')
        self.deliver()
        self.assertEqual(self.execs(), [])

    def test_send_says_how_it_gets_there_or_why_not(self):
        def send():
            return subprocess.run([sys.executable, str(CORE / 'send.py'), '--to', 'pplx', 'lead', 'hello'], stdout=subprocess.PIPE,
                                  env=dict(os.environ, AGENT_INBOX_RUNTIME=str(self.root / 'inbox'), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                                           AGENT_MSG_DELIVERY_HOME=str(self.root))).stdout.decode('utf-8')
        self.assertIn('the connector starts a turn there for each message', send())
        self.store.set_host_problem(SESSION, 'out of credits')
        text = send()
        self.assertIn('out of credits', text)
        self.assertNotIn('registration', text)
        self.store.disable_auto(SESSION)
        self.assertIn('Auto is off for pplx', send())

    def test_without_the_cli(self):
        mid = self.send()
        with patch.object(perplexity_cli, 'cli', lambda: None):
            self.deliver()
        self.assertEqual(self.msg(mid)['status'], 'pending')
        self.assertIn('not installed', self.store.consumer(SESSION)['reason'])


class Connecting(unittest.TestCase):
    def test_the_session_is_found_by_the_variable_of_the_app(self):
        self.assertEqual(connect.conversations({'PERPLEXITY_TASK_ID': SESSION}), [(SESSION, 'perplexity')])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            opts = type('Opts', (), {'session': None, 'take_over': False, 'auto': True})
            clean = {k: v for k, v in os.environ.items() if k not in dict(connect.SESSION_VARIABLES)}
            with patch.dict(os.environ, dict(clean, PERPLEXITY_TASK_ID=SESSION), clear=True):
                self.assertEqual(connect.step_conversation(store, 'pplx', opts, None, None), SESSION)
                with self.assertRaises(connect.NotConnected) as stop:
                    connect.step_check(store, 'pplx', SESSION, None)
            self.assertIn('end your turn now', stop.exception.todo)
            row, = store.sessions()
            self.assertEqual((row['name'], row['host'], store.connection(SESSION)['auto']), ('pplx', 'perplexity', True))

    def test_auto_costs_credits_so_the_user_is_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.bind('pplx', SESSION, host='perplexity', auto=False)
            with self.assertRaises(connect.NotConnected) as stop:
                connect.step_check(store, 'pplx', SESSION, None)
            self.assertIn('credits', stop.exception.todo)


class Alive(unittest.TestCase):
    def test_process_numbers(self):
        self.assertTrue(perplexity_cli.alive(os.getpid()))
        proc = subprocess.Popen([sys.executable, '-c', ''])
        proc.wait()
        self.assertFalse(perplexity_cli.alive(None))
        if os.name != 'nt':     # Windows may keep the number while the handle is open, but not as running
            return
        self.assertFalse(perplexity_cli.alive(proc.pid))


if __name__ == '__main__':
    unittest.main()
