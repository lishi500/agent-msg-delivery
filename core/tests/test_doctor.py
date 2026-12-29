import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]


class Doctor(unittest.TestCase):
    """doctor.py reads only and says, for each gap, the command to run and who can run it."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = dict(os.environ, HOME=str(root), USERPROFILE=str(root), LOCALAPPDATA=str(root/'AppData'/'Local'), AGENT_MSG_DELIVERY_HOME=str(root / '.agent-msg-delivery'),
                        AGENT_INBOX_RUNTIME=str(root / '.agent-msg-delivery' / 'inbox'), AGENT_MSG_DELIVERY_RELAY_CONFIG='',
                        PATH=os.path.dirname(sys.executable),  # no claude, codex, dsh ... on the PATH
                        AGENT_MSG_DELIVERY_APPS_DIR=str(root / 'Applications'))  # nor in /Applications

    def tearDown(self):
        self.tmp.cleanup()

    def doctor(self):
        p = subprocess.run([sys.executable, str(CORE / 'doctor.py'), '--json', '--offline'], env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return {r['check']: r for r in json.loads(p.stdout)}

    def test_a_fresh_machine_is_told_to_install_the_core_and_that_joining_needs_an_invite(self):
        r = self.doctor()
        self.assertEqual(r['python']['status'], 'ok')
        self.assertEqual((r['core']['status'], r['core']['who']), ('todo', 'agent'))
        self.assertIn(str(CORE / 'install.py'), r['core']['fix'])
        self.assertEqual((r['relay']['status'], r['relay']['who']), ('info', 'person'))
        self.assertEqual(r['connector']['status'], 'todo')  # it has work without a relay too
        self.assertIn('autostart install', r['connector']['fix'])
        self.assertNotIn('Claude Code plugin', r)  # no Claude Code here

    def test_after_the_install_the_core_matches_this_repository(self):
        subprocess.run([sys.executable, str(CORE / 'install.py')], env=self.env, check=True, capture_output=True)
        r = self.doctor()
        self.assertEqual(r['core']['status'], 'ok')
        self.assertEqual(r['inbox']['status'], 'ok')
        (Path(self.env['AGENT_MSG_DELIVERY_HOME']) / 'core' / 'send.py').write_text('# old\n')
        self.assertEqual(self.doctor()['core']['status'], 'warn')

    def test_it_writes_nothing_even_for_a_machine_from_before_spaces(self):
        home = Path(self.env['AGENT_MSG_DELIVERY_HOME'])
        home.mkdir(parents=True)
        (home / 'relay.json').write_text(json.dumps({'url': 'https://agent-msg-team.example.workers.dev',
                                                     'device': 'mac', 'token': 't' * 40}))
        before = sorted(str(p) for p in home.rglob('*'))
        r = self.doctor()
        self.assertIn('joined https://agent-msg-team.example.workers.dev as mac', r['relay']['detail'])
        self.assertEqual(sorted(str(p) for p in home.rglob('*')), before)  # no spaces folder, no inbox state

    def test_perplexity_names_the_one_step_that_is_missing(self):
        sys.path.insert(0, str(CORE))
        from doctor import perplexity
        fake = Path(self.tmp.name) / 'fake.py'
        fake.write_text('import json, os, sys\nprint(json.dumps(json.loads(os.environ["FAKE"])[sys.argv[2]]))\n')
        mine, other = {'skills': [{'name': 'agent-msg-delivery:agent-inbox'}]}, {'skills': [{'name': 'my-agent-inbox-notes'}]}
        on, off = {'state': 'connected', 'email': 'someone@example.com'}, {'state': 'disconnected'}
        for skills, device, status, who, said in (
                ({'code': 'sign_in_required'}, off, 'todo', 'person', 'perplexity login'),
                (mine, off, 'todo', 'person', 'perplexity connect'),
                (other, on, 'todo', 'agent', 'install.py'),
                (mine, {'state': 'offline'}, 'warn', 'person', 'device restore'),
                (other, {'state': 'offline'}, 'todo', 'agent', 'install.py'),
                ({'code': 'service_unavailable'}, on, 'warn', 'agent', 'perplexity doctor'),
                ([], on, 'warn', 'agent', 'perplexity doctor'),
                (mine, on, 'ok', 'agent', 'None')):
            with patch.dict(os.environ, FAKE=json.dumps({'skills': skills, 'status': device})):
                found = perplexity([sys.executable, str(fake)])
            self.assertEqual((found[0], found[3]), (status, who), found)
            self.assertIn(said, str(found[2]))
            self.assertNotIn('example.com', str(found))
        self.assertEqual(perplexity([str(fake) + '-gone'])[0], 'warn')
        self.assertEqual(perplexity([str(fake) + '-gone'], offline=True)[0], 'info')

    def test_the_gemini_cli_alone_is_not_antigravity(self):
        (Path(self.env['HOME']) / '.gemini').mkdir()
        self.assertNotIn('Antigravity plugin', self.doctor())
        (Path(self.env['HOME']) / '.gemini' / 'antigravity').mkdir()
        self.assertEqual(self.doctor()['Antigravity plugin']['status'], 'todo')

    def test_finds_newest_windows_desktop_bundled_claude_when_missing_from_path(self):
        sys.path.insert(0, str(CORE))
        from doctor import claude_executable
        root = Path(self.env['LOCALAPPDATA']) / 'Claude-Data'
        old = root / 'claude_first' / 'claude-code' / '2.1.99' / '100' / 'claude.exe'
        new = root / 'claude_second' / 'claude-code' / '2.1.335' / '200' / 'claude.exe'
        for item in (old, new):
            item.parent.mkdir(parents=True)
            item.touch()
        with patch('doctor.shutil.which', return_value=None):
            self.assertEqual(claude_executable(win=True, env=self.env), str(new))
            self.assertIsNone(claude_executable(win=False, env=self.env))
        with patch('doctor.shutil.which', return_value='explicit-claude.exe'):
            self.assertEqual(claude_executable(win=True, env=self.env), 'explicit-claude.exe')


class InboxLocation(unittest.TestCase):
    """autostart install / join record a non-default inbox, so a shell without the variable uses the same one."""
    def test_a_recorded_inbox_is_used_by_shells_without_the_variable(self):
        with tempfile.TemporaryDirectory() as root:
            other = str(Path(root) / 'elsewhere')
            base = dict(os.environ, AGENT_MSG_DELIVERY_HOME=root)
            base.pop('AGENT_INBOX_RUNTIME', None)
            base.pop('POC_RUNTIME_DIR', None)
            code = 'import sys; sys.path.insert(0, %r); import inbox_store as s; print(%s)'
            run = lambda env, expr: subprocess.run([sys.executable, '-c', code % (str(CORE), expr)], env=env,
                                                   capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(run(base, 's.default_runtime()'), str(Path(root) / 'inbox'))
            self.assertEqual(run(dict(base, AGENT_INBOX_RUNTIME=other), 's.remember_runtime()'), other)
            self.assertEqual(run(base, 's.default_runtime()'), other)  # no variable: the recorded one
            self.assertEqual(run(base, 's.remember_runtime()'), other)  # no variable: nothing changes
            self.assertEqual(run(dict(base, AGENT_INBOX_RUNTIME=str(Path(root) / 'inbox')), 's.remember_runtime()'),
                             str(Path(root) / 'inbox'))  # back to the default: the record goes
            self.assertFalse((Path(root) / 'inbox-location').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
