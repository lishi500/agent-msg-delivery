import os
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import autostart  # noqa: E402

HOLD = '''import sys, time
sys.path.insert(0, %r)
import autostart
print('held' if autostart.acquire(sys.argv[1]) else 'busy', flush=True)
time.sleep(30)
'''


class LoginItems(unittest.TestCase):
    argv = ['/usr/bin/python3', '/Users/a b/.agent-msg-delivery/core/connector.py', 'run', '--service']
    env = {'AGENT_INBOX_RUNTIME': '/Users/a b/inbox "x"'}

    def test_macos_launch_agent_restarts_after_a_crash_but_not_after_a_clean_stop(self):
        data = plistlib.loads(autostart.launchd_plist(self.argv, self.env, '/Users/a b/.agent-msg-delivery'))
        self.assertEqual(data['ProgramArguments'], self.argv)
        self.assertEqual(data['KeepAlive'], {'SuccessfulExit': False})
        self.assertTrue(data['RunAtLoad'])
        self.assertEqual(data['EnvironmentVariables'], self.env)

    def test_windows_startup_launcher_quotes_paths_and_hides_the_window(self):
        vbs = autostart.startup_vbs([r'C:\Program Files\Python\pythonw.exe', r'C:\Users\c d\connector.py', 'run', '--service'],
                                    {'AGENT_INBOX_RUNTIME': r'C:\Users\c d\inbox'})
        self.assertIn('env("AGENT_INBOX_RUNTIME") = "C:\\Users\\c d\\inbox"', vbs)
        # A function call whose value is assigned needs parentheses in VBScript; without them Windows Script Host
        # shows "Expected end of statement" and the supervisor never runs (found 2026-12-20).
        self.assertIn('code = sh.Run("""C:\\Program Files\\Python\\pythonw.exe"" ""C:\\Users\\c d\\connector.py"" ""run"" '
                      '""--service""", 0, True)', vbs)
        self.assertIn('Do While LauncherStillInstalled()', vbs)
        self.assertIn('If code = 0 Then Exit Do', vbs)
        self.assertIn('WScript.Sleep 30000', vbs)
        self.assertIn('stamp.ReadLine = "' + vbs.splitlines()[0] + '"', vbs)
        self.assertNotEqual(vbs.splitlines()[0], autostart.startup_vbs(self.argv, self.env).splitlines()[0])

    def test_windows_revives_a_connector_that_was_killed_but_not_one_that_was_stopped(self):
        import json
        from unittest.mock import patch
        now = time.time()
        gone = {'running': True, 'updatedAt': now - 300}
        for health, owner, uptime, platform, expected in (
                (gone, None, 9999, 'windows', 1),
                (dict(gone, running=False), None, 9999, 'windows', 0),      # connector.py stop
                (dict(gone, updatedAt=now - 60), None, 9999, 'windows', 0),   # its supervisor starts it again
                (gone, 4711, 9999, 'windows', 0), (gone, -1, 9999, 'windows', 0),
                (gone, None, 100, 'windows', 0),                               # the login item is about to
                (gone, None, 9999, 'macos', 0), ({}, None, 9999, 'windows', 0)):
            with tempfile.TemporaryDirectory() as tmp:
                home, item = Path(tmp), Path(tmp) / autostart.STARTUP_NAME
                (home / 'connector-health.json').write_text(json.dumps(health), encoding='utf-8')
                with patch.object(autostart, 'target_path', return_value=item), \
                     patch.object(autostart, 'running', return_value=owner), \
                     patch.object(autostart, '_uptime', return_value=uptime), \
                     patch.object(autostart.subprocess, 'Popen') as started:
                    self.assertFalse(autostart.revive(home, now, platform))      # no login item: not wanted
                    item.write_text(autostart.startup_vbs(['pythonw.exe', str(home / 'other' / 'core' / 'connector.py')], {}),
                                    encoding='utf-16')
                    self.assertFalse(autostart.revive(home, now, platform))      # of another data folder
                    item.write_text(autostart.startup_vbs(['pythonw.exe', str(home / 'core' / 'connector.py')], {}), encoding='utf-16')
                    self.assertEqual(autostart.revive(home, now, platform), bool(expected), (health, owner, uptime, platform))
                    self.assertFalse(autostart.revive(home, now, platform))      # another panel, a moment later
                    self.assertEqual(started.call_count, expected)

    def test_windows_install_never_stops_owner_even_if_script_host_fails(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / 'Startup' / autostart.STARTUP_NAME
            with patch.object(autostart, 'target_path', return_value=path), \
                 patch.object(autostart, 'request_stop', side_effect=AssertionError('must not stop owner')), \
                 patch.object(autostart.subprocess, 'Popen', side_effect=OSError('cannot start')):
                result = autostart.install(CORE / 'connector.py', home, platform='windows')
                self.assertTrue(any('left alone' in line for line in result))
                header = path.read_text(encoding='utf-16').splitlines()[0]
                generation = header[len(autostart.STARTUP_HEADER):]
                self.assertTrue(autostart.launcher_current(generation))
                self.assertIn(autostart.STARTUP_GENERATION, path.read_text(encoding='utf-16'))
                self.assertFalse(autostart.launcher_current('0' * 32))

    def test_linux_user_unit(self):
        unit = autostart.systemd_unit(self.argv, self.env)
        self.assertIn('ExecStart="/usr/bin/python3" "/Users/a b/.agent-msg-delivery/core/connector.py" "run" "--service"', unit)
        self.assertIn('Restart=on-failure', unit)
        self.assertIn('Environment="AGENT_INBOX_RUNTIME=/Users/a b/inbox \\"x\\""', unit)

    def test_only_the_variables_that_choose_the_inbox_are_carried(self):
        self.assertEqual(autostart.carried_env({'AGENT_INBOX_RUNTIME': '/r', 'HOME': '/h', 'AGENT_MSG_DELIVERY_HOME': ''}),
                         {'AGENT_INBOX_RUNTIME': '/r'})


class OneConnector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_second_connector_cannot_take_the_lock_and_stop_requests_name_their_target(self):
        self.assertIsNone(autostart.running(self.home))
        self.assertFalse(autostart.request_stop(self.home))
        holder = subprocess.Popen([sys.executable, '-c', HOLD % str(CORE), self.home], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'held')
            self.assertEqual(autostart.running(self.home), holder.pid)
            self.assertFalse(autostart.acquire(self.home))
            self.assertTrue(autostart.request_stop(self.home))
            self.assertFalse(autostart.stop_requested(self.home))  # meant for the holder, not for this process
            self.assertEqual(len(list(Path(self.home).glob('connector.stop.*'))), 1)
            self.assertFalse(autostart.stop_path(self.home).exists())
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        self.assertIsNone(autostart.running(self.home))
        self.assertTrue(autostart.acquire(self.home))
        self.assertFalse(autostart.stop_requested(self.home))  # stale generation from the previous holder
        held = autostart._held.pop(autostart.lock_path(self.home).resolve())
        held[0].close()  # Windows cannot clean the temporary root while its lock handle is open


class LinuxInstall(unittest.TestCase):
    def test_install_restarts_the_unit_so_an_update_runs_and_a_stopped_one_starts(self):
        with tempfile.TemporaryDirectory() as home:
            calls = []
            saved = (autostart._run, os.environ.get('XDG_CONFIG_HOME'))
            autostart._run = lambda argv: calls.append(argv) or subprocess.CompletedProcess(argv, 0, '', '')
            os.environ['XDG_CONFIG_HOME'] = home
            try:
                autostart.install(str(CORE / 'connector.py'), home, platform='linux')
            finally:
                autostart._run = saved[0]
                if saved[1] is None:
                    os.environ.pop('XDG_CONFIG_HOME', None)
                else:
                    os.environ['XDG_CONFIG_HOME'] = saved[1]
            self.assertIn(['systemctl', '--user', 'restart', autostart.UNIT], calls)
            self.assertNotIn('--now', [a for c in calls for a in c])


class ServiceMode(unittest.TestCase):
    def test_a_service_waiting_for_the_lock_gives_up_when_the_login_item_is_removed(self):
        with tempfile.TemporaryDirectory() as home:
            holder = subprocess.Popen([sys.executable, '-c', HOLD % str(CORE), home], stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), 'held')
                env = dict(os.environ, HOME=home, APPDATA=home, XDG_CONFIG_HOME=home, AGENT_MSG_DELIVERY_HOME=home,
                           AGENT_INBOX_RUNTIME=str(Path(home) / 'inbox'), AGENT_MSG_DELIVERY_RELAY_CONFIG='')
                p = subprocess.run([sys.executable, str(CORE / 'connector.py'), 'run', '--service'], env=env,
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn('the login item was removed', (Path(home) / 'connector.log').read_text())
            finally:
                holder.kill()
                holder.wait()
                holder.stdout.close()

    def test_without_a_relay_the_service_serves_this_machine_until_it_is_stopped(self):
        """It still has work there: waking sessions that their app stopped, and Codex conversations without a panel."""
        with tempfile.TemporaryDirectory() as parent:
            home = str(Path(parent) / 'not' / 'there yet')
            env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=home, AGENT_INBOX_RUNTIME=str(Path(home) / 'inbox'),
                       AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_NO_WAKE='1')

            def cli(*args):
                return subprocess.run([sys.executable, str(CORE / 'connector.py')] + list(args), env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=30)
            service = subprocess.Popen([sys.executable, str(CORE / 'connector.py'), 'run', '--service'], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                log, until = Path(home) / 'connector.log', time.time() + 20
                while time.time() < until and not (log.exists() and 'this machine only' in log.read_text()):
                    time.sleep(0.2)
                self.assertIn('connector for this machine only (no relay joined)', log.read_text())
                time.sleep(1)
                self.assertIsNone(service.poll(), 'it keeps running')
                self.assertIn('connector: running', cli('autostart', 'status').stdout)
                self.assertIn('asked the connector to stop', cli('stop').stdout)
                self.assertEqual(service.wait(timeout=20), 0)
            finally:
                if service.poll() is None:
                    service.kill()
                    service.wait()
            self.assertIn('not joined a relay', cli('run', '--once').stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
