"""Exercise both packaged host locks with independent Python processes."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
CHECK_LOCK = (
    'import sys; from pathlib import Path; '
    'sys.path.insert(0, sys.argv[1]); from host_lock import exclusive_lock; '
    'lock = exclusive_lock(Path(sys.argv[2]), blocking=False); '
    'acquired = lock.__enter__(); print(acquired); lock.__exit__(None, None, None)'
)


def load_installer(host):
    spec = importlib.util.spec_from_file_location('test_installer_' + host, ROOT / 'hosts' / host / 'install.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PortabilityTest(unittest.TestCase):
    def test_packaged_locks_exclude_an_independent_process_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            lockfile = Path(tmp) / 'host state.lock'
            for host in ('cursor', 'antigravity'):
                with self.subTest(host=host):
                    source = ROOT / 'hosts' / host / 'bin' / 'host_lock.py'
                    spec = importlib.util.spec_from_file_location(host + '_host_lock', source)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    command = [sys.executable, '-B', '-c', CHECK_LOCK, str(source.parent), str(lockfile)]
                    with module.exclusive_lock(lockfile):
                        self.assertEqual(subprocess.check_output(command, encoding='utf-8', timeout=5).strip(), 'False')
                    self.assertEqual(subprocess.check_output(command, encoding='utf-8', timeout=5).strip(), 'True')

    def test_declarations_keep_interpreter_and_windows_paths_separate(self):
        python = r'C:\Program Files\Python 3\python.exe'
        dest = Path(r'C:\Users\Example\Folder & (Project)')
        cursor = load_installer('cursor')
        ag = load_installer('antigravity')
        self.assertEqual(cursor.mcp_config(python)['mcpServers']['agent-inbox']['command'], python)
        for command in (cursor.hooks_config(dest, python, 'win32')['hooks']['sessionStart'][0]['command'],
                        ag.hooks(dest, python, 'win32')['agent-inbox']['SessionStart'][0]['command']):
            self.assertTrue(command.startswith('"' + python + '" '))
            self.assertIn('"' + str(dest / 'bin' / 'hook.py') + '"', command)
        for installer in (cursor, ag):
            with self.assertRaisesRegex(ValueError, 'cannot contain'):
                installer.command_line([r'C:\Unsafe\%ENV%\python.exe'], 'win32')
        sidecar = ag.sidecar(dest)
        self.assertEqual(sidecar['command'], sys.executable)
        self.assertEqual(sidecar['args'], [str(dest / 'bin' / 'server.py')])
