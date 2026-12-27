"""deploy.py with a fake wrangler and a fake relay: nothing reaches Cloudflare."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deploy


class Deploy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.exists, self.secret, self.calls = False, None, []
        for patch in (mock.patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': tmp.name}),
                      mock.patch.object(deploy, 'prepare', lambda: None),
                      mock.patch.object(deploy, 'wrangler', self.wrangler),
                      mock.patch.object(deploy, 'health', lambda url: deploy.version_here()),
                      mock.patch.object(deploy, 'works', lambda url, token: token == self.secret),
                      mock.patch.object(deploy.time, 'sleep', lambda s: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def wrangler(self, *args, **kw):
        self.calls.append(args)
        if args[0] == 'deployments':
            return (0, 'Created: ...') if self.exists else (1, 'This Worker does not exist on your account. [code: 10007]')
        if args[0] == 'deploy':
            return 0, 'Deployed\n  https://%s.someone.workers.dev\n' % args[2]
        self.secret = kw['input'].decode()
        return 0, 'Success'

    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            deploy.main(list(args))
        return out.getvalue()

    def test_a_new_relay_gets_a_private_token_that_is_not_printed(self):
        out = self.main()
        path = self.home / 'cloudflare-admin-token'
        token = path.read_text()
        self.assertGreater(len(token), 40)
        self.assertEqual(self.secret, token)
        self.assertNotIn(token, out)
        self.assertIn('https://agent-msg-relay.someone.workers.dev', out)
        if os.name != 'nt':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_an_existing_worker_is_not_replaced_without_upgrade(self):
        self.exists = True
        with self.assertRaises(SystemExit) as stop:
            self.main()
        self.assertIn('--upgrade', str(stop.exception))
        self.assertEqual([c[0] for c in self.calls], ['deployments'])

    def test_an_upgrade_keeps_the_token(self):
        self.exists, self.secret = True, 'kept'
        (self.home / 'cloudflare-admin-token-clientb').write_text('kept')
        self.main('--name', 'agent-msg-clientb', '--upgrade')
        self.assertEqual([c[0] for c in self.calls], ['deployments', 'deploy'])

    def test_an_upgrade_from_another_machine_leaves_the_token_alone(self):
        self.exists, self.secret = True, 'elsewhere'
        out = self.main('--upgrade')
        self.assertIn('was not changed', out)
        self.assertEqual(self.secret, 'elsewhere')
        self.assertFalse((self.home / 'cloudflare-admin-token').exists())

    def test_a_run_that_stopped_before_the_secret_is_finished_by_the_next(self):
        self.exists = True
        (self.home / 'cloudflare-admin-token').write_text('made earlier')
        self.main('--upgrade')
        self.assertEqual(self.secret, 'made earlier')

    def test_other_account_errors_stop_before_the_deploy(self):
        with mock.patch.object(deploy, 'wrangler', lambda *a, **k: (1, 'network is down')):
            with self.assertRaises(SystemExit) as stop:
                self.main()
        self.assertIn('network is down', str(stop.exception))

    def test_a_new_account_whose_shared_name_is_taken_gets_its_own(self):
        seen = []

        def wrangler(*args, **kw):
            if args[0] != 'deploy':
                return self.wrangler(*args, **kw)
            folder = kw.get('cwd')
            seen.append(json.loads((Path(folder) / 'package.json').read_text())['name'] if folder else None)
            if not folder:
                return 1, 'Could not automatically register "agent-msg-relay-cloudflare" as your workers.dev subdomain'
            self.assertTrue(Path(args[args.index('--config') + 1]).is_file())
            return 0, 'https://%s.%s.workers.dev' % (args[2], seen[-1])
        with mock.patch.object(deploy, 'wrangler', wrangler):
            out = self.main()
        self.assertEqual(len(seen), 2)
        self.assertRegex(seen[1], r'^agent-msg-[0-9a-f]{8}$')
        self.assertIn('https://agent-msg-relay.%s.workers.dev answers' % seen[1], out)

    def sign_in(self, answers, code=0):
        """The commands run while signing in; `answers`: is the person signed in, at each look."""
        ran, answers = [], iter(answers)

        def wrangler(*args, **kw):
            ran.append(args[0])
            if args[0] == 'login':
                self.assertIsNone(kw['stdout'])         # the link is shown, not kept
                return code, ''
            return 0, 'You are logged in' if next(answers) else 'You are not authenticated. Please run `wrangler login`.'
        with mock.patch.object(deploy, 'wrangler', wrangler), contextlib.redirect_stdout(io.StringIO()):
            deploy.sign_in()
        return ran

    def test_signing_in_opens_the_page_only_when_needed_and_again_when_it_took_too_long(self):
        self.assertEqual(self.sign_in([True]), ['whoami'])
        self.assertEqual(self.sign_in([False, False, True]), ['whoami', 'login', 'whoami', 'login', 'whoami'])
        with self.assertRaises(SystemExit) as stop:
            self.sign_in([False] * 9)
        self.assertIn('npx wrangler login', str(stop.exception))
        looks = iter([False, True])         # refused on the page: not opened again
        with self.assertRaises(SystemExit):
            self.sign_in(looks, code=1)
        self.assertTrue(next(looks))

    def test_join_uses_an_invite_without_showing_it(self):
        core = self.home / 'core'
        core.mkdir()
        (core / 'connector.py').write_text('')
        with mock.patch.object(deploy.admin, 'call', return_value={'invite': 'SECRETCODE'}), \
                mock.patch.object(deploy.subprocess, 'call', return_value=0) as called:
            out = self.main('--join', 'laptop', '--space', 'team')
        args = called.call_args[0][0]
        self.assertEqual(args[args.index('--invite') + 1], 'SECRETCODE')
        self.assertEqual(args[-4:], ['--name', 'laptop', '--space', 'team'])
        self.assertNotIn('SECRETCODE', out)
        self.assertIn('invite --space team', out)


if __name__ == '__main__':
    unittest.main()
