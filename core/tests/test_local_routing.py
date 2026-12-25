import io
import json
import sys
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector
from inbox_store import Refused, Store


class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.a = self.store.register_named('reviewer', host='dsh', now=100)
        self.b = self.store.register_named('private-agent', host='codex', now=100)
        self.store.set_team('demo-team', 'Example project', 'Verify implementation', now=100, actor="local-owner")

    def test_visible_only_after_explicit_grant(self):
        self.store.set_profile(self.b, summary='Private work', shared=True, now=101)
        self.assertEqual(self.store.routing_directory('demo-team')['sessions'], [])
        self.store.set_team_session('demo-team', self.a, True, actor='local-owner')
        self.store.set_profile(self.a, summary='Review sample code', now=102)
        d = self.store.routing_directory('demo-team', now=103)
        self.assertEqual(d['sessions'], [dict(threadId=self.a, name='reviewer', host='dsh',
                                            summary='Review sample code', summaryUpdatedAt=102, state='online')])
        self.assertEqual(d['team']['goal'], 'Verify implementation')
        self.assertNotIn('Private work', json.dumps(d))
        self.assertNotIn('demo-team', json.dumps(self.store.published()))
        self.store.set_team('demo-team', 'same team', 'new goal', now=104, actor='local-owner')
        self.assertEqual(self.store.routing_directory('demo-team')['sessions'][0]['threadId'], self.a)

    def test_exact_id_revoke_and_idempotency(self):
        self.store.set_team_session('demo-team', self.a, True, actor='local-owner')
        for target in (self.b, 'reviewer', '@mac', ''):
            with self.assertRaises(Refused):
                self.store.route_message('demo-team', target, 'Verified source', 'ping')
        args = ('demo-team', self.a, 'Verified source', 'ping')
        a = self.store.route_message(*args, msg_id='a8'*16)
        b = self.store.route_message(*args, msg_id='a8'*16)
        self.assertEqual(a['id'], b['id'])
        self.assertTrue(b['duplicate'])
        with self.assertRaises(Refused):
            self.store.route_message('demo-team', self.a, 'Verified source', 'other text', msg_id=a['id'])
        self.store.set_team_session('demo-team', self.a, False, actor='local-owner')
        with self.assertRaises(Refused):
            self.store.route_message(*args, msg_id=a['id'])
        self.assertEqual(len(self.store.snapshot(self.a)['messages']), 1)
        self.assertEqual(self.store.snapshot(self.b)['messages'], [])

    def test_summary_request_is_fixed_and_requires_allowlist(self):
        with self.assertRaises(Refused):
            self.store.request_team_summary('demo-team', self.a, 'ab'*16)
        self.store.set_team_session('demo-team', self.a, True, actor='local-owner')
        item = self.store.request_team_summary('demo-team', self.a, 'ab'*16)
        self.assertEqual(item['sender'], 'Agent Msg Delivery summary request')
        self.assertEqual(item['status'], 'pending')
        self.assertTrue(self.store.request_team_summary('demo-team', self.a, 'ab'*16)['duplicate'])

    def test_team_role_checks_and_revocation(self):
        team = 'project-two'
        self.store.set_team(team, 'background', 'goal', actor='creator')
        for actor in ('member', 'demo-team-bot', 'local-owner'):
            self.assertEqual(self.store.team_permissions(team, actor=actor)['role'], 'reader')
            with self.assertRaises(Refused):
                self.store.set_team(team, 'overwrite', 'overwrite', actor=actor)
            with self.assertRaises(Refused):
                self.store.set_team_session(team, self.b, True, actor=actor)
        self.store.set_team_admin(team, 'delegate', True, actor='creator')
        self.assertEqual(self.store.team_permissions(team, actor='delegate'),
                         {'role': 'admin', 'canEdit': True, 'canManageAdmins': False})
        self.store.set_team(team, 'background', 'edited', actor='delegate')
        self.store.set_team_session(team, self.a, True, actor='delegate')
        with self.assertRaises(Refused):
            self.store.set_team_admin(team, 'member', True, actor='delegate')
        self.store.set_team_admin(team, 'delegate', False, actor='creator')
        with self.assertRaises(Refused):
            self.store.set_team(team, 'background', 'revoked', actor='delegate')
        view = self.store.routing_directory(team)
        self.assertEqual(view['team']['goal'], 'edited')
        self.assertEqual(view['sessions'][0]['threadId'], self.a)
        self.assertNotIn('owner', view['team'])

    def test_legacy_team_is_not_claimable_by_reader(self):
        with self.store._locked():
            _, state = self.store._load()
            state['routingTeams']['demo-team'].pop('owner')
            self.store._save_state(state)
        with self.assertRaises(Refused):
            self.store.set_team('demo-team', 'unchanged', 'blocked', actor='reader')
        self.store.set_team('demo-team', 'legacy background', 'owner edit', actor='local-owner')
        self.assertEqual(self.store.team_permissions('demo-team', actor='local-owner')['role'], 'owner')

    def test_current_session_summary_updates_only_summary(self):
        summary = self.store.set_session_summary(self.a, 'Reviews code', now=105)
        self.assertEqual(summary['summaryUpdatedAt'], 105)
        self.assertEqual(self.store.snapshot(self.b)['session']['summary'], '')
        self.assertEqual(self.store.routing_directory('demo-team')['sessions'], [])
        with self.assertRaises(Refused):
            self.store.set_session_summary('missing-session', 'test')

    def test_cli_reads_json_and_routes_stdin(self):
        self.store.set_team_session('demo-team', self.a, True, actor='local-owner')
        with patch.object(connector.inbox_store, 'default_runtime', return_value=self.store.root):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(connector.main(['routing-directory', 'demo-team']), 0)
            self.assertEqual(json.loads(output.getvalue())['sessions'][0]['threadId'], self.a)
            output = io.StringIO()
            with redirect_stdout(output), patch.object(connector.sys, 'stdin', io.StringIO('harmless probe')):
                self.assertEqual(connector.main(['route-message', 'demo-team', self.a, '--sender', 'test',
                                                 '--message-id', 'f0'*16]), 0)
            self.assertEqual(json.loads(output.getvalue())['status'], 'pending')
            with redirect_stderr(io.StringIO()), patch.object(connector.sys, 'stdin', io.StringIO('blocked')):
                self.assertNotEqual(connector.main(['route-message', 'demo-team', self.b, '--sender', 'test',
                                                    '--message-id', 'f1'*16]), 0)


if __name__ == '__main__':
    unittest.main()
