"""dispatch.py against fake `codex` and `agy` programs. Run: python3 -m unittest discover -s tests"""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / 'dispatch.py'

# Fake codex: like `codex exec ... -`, it reads the prompt from stdin until EOF (so it hangs if stdin stays open),
# prints a session id, and writes the -o file.
FAKE_CODEX = r'''#!/usr/bin/env python3
import os, sys, time, subprocess
args = sys.argv[1:]
if args == ['--version']:
    print('codex-cli 9.9.9'); sys.exit(0)
def wait_forever():
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])
    marker = os.environ['FAKE_CHILD']
    with open(marker + '.tmp', 'w') as f:
        f.write(str(child.pid))
    os.replace(marker + '.tmp', marker)
    time.sleep(60)
if os.environ.get('FAKE_NO_READ'):
    wait_forever()
prompt = sys.stdin.read()
print('Reading additional input from stdin...')
need = os.environ.get('FAKE_NEED_MODEL')
if need and (('-m' not in args) or args[args.index('-m') + 1] != need):
    print("ERROR: The 'llmbox/x' model is not supported when using Codex with a ChatGPT account.", file=sys.stderr); sys.exit(1)
print('session id: 01a1a4a2-0000-7000-8000-0000000d1d1d', flush=True)
with open(os.environ['FAKE_ARGS'], 'w') as f:
    f.write('\n'.join(args))
if os.environ.get('FAKE_SLEEP'):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])
    open(os.environ['FAKE_CHILD'], 'w').write(str(child.pid))
    time.sleep(float(os.environ['FAKE_SLEEP']))
if os.environ.get('FAKE_FAIL'):
    print('ERROR: model is not supported', file=sys.stderr); sys.exit(1)
out = args[args.index('-o') + 1]
open(out, 'w').write('done: ' + prompt.strip())
'''

FAKE_AGY = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args == ['--version']:
    print('agy 1.4.4'); sys.exit(0)
extra = sys.stdin.read()  # stdin must be closed (empty)
with open(os.environ['FAKE_ARGS'], 'w') as f:
    f.write('\n'.join(args))
prompt = args[args.index('-p') + 1]
print(json.dumps({'conversation_id': 'c0ffee00-1111-4222-8333-444455556666', 'status': os.environ.get('FAKE_AGY_STATUS', 'SUCCESS'),
                  'response': 'agy says: ' + prompt, 'duration_seconds': 1.0, 'num_turns': 1, 'stdin': extra}))
'''


def install_program(folder, name, code):
    """A program on PATH that runs `code`: a script on macOS and Linux, a real .exe on Windows (pip's own launcher, as
    for console scripts), because a .cmd file would take dispatch.py's other path."""
    if os.name != 'nt':
        (folder / name).write_text(code)
        (folder / name).chmod(0o755)
        return
    try:
        import pip._vendor.distlib as distlib
        launcher = (Path(distlib.__file__).parent / 't64.exe').read_bytes()
    except (ImportError, OSError):
        raise unittest.SkipTest('pip has no program launcher here')
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, 'w') as z:
        z.writestr('__main__.py', code)
    (folder / (name + '.exe')).write_bytes(launcher + ('#!"%s"\n' % sys.executable).encode() + packed.getvalue())


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.bin = base / 'bin'
        self.bin.mkdir()
        for name, code in (('codex', FAKE_CODEX), ('agy', FAKE_AGY)):
            install_program(self.bin, name, code)
        self.work = base / 'work'
        self.work.mkdir()
        self.args_file = base / 'args.txt'
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'], FAKE_ARGS=str(self.args_file),
                        FAKE_CHILD=str(base / 'child.pid'), DISPATCH_SETTINGS=str(base / 'settings.json'),
                        CODEX_HOME=str(base / 'codexhome'))
        (base / 'codexhome').mkdir()
        self.settings = base / 'settings.json'

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args, env=None, timeout=30):
        return subprocess.run([sys.executable, str(TOOL)] + list(args), capture_output=True, text=True,
                              env=env or self.env, timeout=timeout)

    def status(self, task):
        return json.loads((self.work / '.dispatch' / task / 'status.json').read_text())

    def test_codex_task_gets_the_prompt_on_stdin_and_exits(self):
        prompt = 'Fix "quotes" & pipes | <angles> in a.txt'
        out = self.run_tool('run', '--to', 'codex', '--task', 't1', '--cwd', str(self.work), '--prompt', prompt)
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertIn('DONE', out.stdout)
        self.assertIn('done: ' + prompt, out.stdout)
        self.assertIn('01a1a4a2-0000-7000-8000-0000000d1d1d', out.stdout)
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[:2], ['exec', '-C'])
        self.assertIn('workspace-write', args)
        self.assertEqual(args[-1], '-')
        self.assertNotIn(prompt, args)  # the prompt never goes on the command line
        s = self.status('t1')
        self.assertEqual((s['state'], s['exitCode'], s['sessionId']), ('done', 0, '01a1a4a2-0000-7000-8000-0000000d1d1d'))

    def test_codex_follow_up_resumes_the_session(self):
        out = self.run_tool('run', '--to', 'codex', '--task', 't2', '--cwd', str(self.work), '--prompt', 'more',
                            '--resume', '01a1a4a2-0000-7000-8000-0000000d1d1d', '--model', 'm1')
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[:6], ['exec', '-C', str(self.work.resolve()), '-s', 'workspace-write', 'resume'])
        self.assertEqual(args[-3:], ['--', '01a1a4a2-0000-7000-8000-0000000d1d1d', '-'])
        self.assertIn('m1', args)

    def test_codex_resume_uses_requested_read_only_and_refuses_extra_flags(self):
        cmd = ('run', '--to', 'codex', '--cwd', str(self.work), '--prompt', 'check only',
               '--resume', 'session name', '--sandbox', 'read-only')
        refused = self.run_tool(*cmd, '--task', 'refused', '--', '--config', 'sandbox_mode="workspace-write"')
        self.assertEqual(refused.returncode, 2, refused.stderr + refused.stdout)
        self.assertIn('extra worker flags are not supported', refused.stderr)
        self.assertFalse(self.args_file.exists())
        self.assertFalse((self.work / '.dispatch' / 'refused').exists())
        out = self.run_tool(*cmd, '--task', 'read-only')
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[:6], ['exec', '-C', str(self.work.resolve()), '-s', 'read-only', 'resume'])
        self.assertEqual(args[-3:], ['--', 'session name', '-'])

    def test_a_failing_worker_reports_the_log_tail(self):
        out = self.run_tool('run', '--to', 'codex', '--task', 'bad', '--cwd', str(self.work), '--prompt', 'x',
                            env=dict(self.env, FAKE_FAIL='1'))
        self.assertEqual(out.returncode, 1)
        self.assertIn('FAILED', out.stdout)
        self.assertIn('model is not supported', out.stdout)
        self.assertEqual(self.status('bad')['state'], 'failed')

    def test_timeout_stops_the_worker_and_its_children(self):
        out = self.run_tool('run', '--to', 'codex', '--task', 'slow', '--cwd', str(self.work), '--prompt', 'x',
                            '--timeout', '0.2' if os.name == 'nt' else '0.05', env=dict(self.env, FAKE_SLEEP='60'))
        self.assertEqual(out.returncode, 124, out.stdout + out.stderr)
        self.assertIn('TIMEOUT', out.stdout)
        self.assertIn('exit code 124 (stopped by --timeout', out.stdout)
        child = int(Path(self.env['FAKE_CHILD']).read_text())
        time.sleep(0.2)
        with self.assertRaises(OSError):
            os.kill(child, 0)

    @unittest.skipIf(os.name == 'nt', 'requires a POSIX process group')
    def test_timeout_covers_a_worker_that_never_reads_a_large_prompt(self):
        prompt = Path(self.tmp.name) / 'large-prompt.md'
        prompt.write_bytes(b'x' * (2 * 1024 * 1024))
        # Synchronize the fixture at wait_worker, not on Python startup speed.
        # If dispatch ever blocks writing stdin, it never reaches this gate and
        # the outer timeout still fails the regression.
        harness = '''
import os, runpy, sys, time
from pathlib import Path
main = runpy.run_path(sys.argv[1])['main']
real_wait = main.__globals__['wait_worker']
def ready_then_wait(proc, deadline, cancelled):
    until = time.monotonic() + 4
    ready = Path(os.environ['FAKE_CHILD'])
    while not ready.exists() and proc.poll() is None and time.monotonic() < until:
        time.sleep(0.01)
    return real_wait(proc, deadline, cancelled)
main.__globals__['wait_worker'] = ready_then_wait
raise SystemExit(main(sys.argv[2:]))
'''
        out = subprocess.run([sys.executable, '-c', harness, str(TOOL), 'run', '--to', 'codex', '--task',
                              'blocked', '--cwd', str(self.work), '--prompt-file', str(prompt), '--timeout', '0.02'],
                             env=dict(self.env, FAKE_NO_READ='1'), capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 124, out.stdout + out.stderr)
        self.assertEqual(self.status('blocked')['state'], 'timeout')
        self.assertEqual(self.status('blocked')['exitCode'], 124)
        self.assertTrue(self.status('blocked')['cleanupConfirmed'])
        self.assert_process_stopped(self.status('blocked')['pid'])
        self.assert_process_stopped(int(Path(self.env['FAKE_CHILD']).read_text()))

    def assert_process_stopped(self, pid):
        # On Linux PID 1 may retain a dead grandchild as a zombie.
        until = time.monotonic() + 3
        while time.monotonic() < until:
            result = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True, timeout=2)
            if not result.stdout.strip() or result.stdout.strip().startswith('Z'):
                return
            time.sleep(0.02)
        self.fail('owned process %d is still running' % pid)

    @unittest.skipIf(os.name == 'nt', 'exercises catchable POSIX process cancellation')
    def test_signals_cancel_without_a_timeout_and_reap_worker_tree(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum):
                task = 'cancel-%s' % signum.name
                pid_file = Path(self.tmp.name) / (task + '.pid')
                env = dict(self.env, FAKE_NO_READ='1', FAKE_CHILD=str(pid_file))
                argv = [sys.executable, str(TOOL), 'run', '--to', 'codex', '--task', task,
                        '--cwd', str(self.work), '--prompt', 'wait for cancellation', '--timeout', '0']
                proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                worker = None
                try:
                    until = time.monotonic() + 5
                    while not pid_file.exists() and proc.poll() is None and time.monotonic() < until:
                        time.sleep(0.02)
                    worker = self.status(task).get('pid')
                    self.assertTrue(pid_file.is_file(), 'fake worker did not start')
                    proc.send_signal(signum)
                    stdout, stderr = proc.communicate(timeout=6)
                    self.assertEqual(proc.returncode, 128 + signum, stdout + stderr)
                    status = self.status(task)
                    self.assertEqual((status['state'], status['signal'], status['exitCode']),
                                     ('cancelled', signum.name, 128 + signum))
                    self.assertTrue(status['cleanupConfirmed'])
                    self.assertIn('endedAt', status)
                    self.assert_process_stopped(worker)
                    self.assert_process_stopped(int(pid_file.read_text()))
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=3)
                        if worker:
                            try:
                                os.killpg(worker, signal.SIGKILL)
                            except ProcessLookupError:
                                pass

    def test_agy_task_returns_the_answer_and_conversation_id(self):
        out = self.run_tool('run', '--to', 'agy', '--task', 'a1', '--cwd', str(self.work), '--prompt', 'review it')
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertIn('agy says: review it', out.stdout)
        self.assertIn('c0ffee00-1111-4222-8333-444455556666', out.stdout)
        raw = json.loads((self.work / '.dispatch' / 'a1' / 'raw.json').read_text())
        self.assertEqual(raw['stdin'], '')
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[:2], ['-p', 'review it'])
        self.assertIn('json', args)
        self.assertEqual((self.work / '.dispatch' / 'a1' / 'result.md').read_text(), 'agy says: review it')

    def test_agy_status_other_than_success_is_a_failure(self):
        out = self.run_tool('run', '--to', 'agy', '--task', 'a3', '--cwd', str(self.work), '--prompt', 'x',
                            env=dict(self.env, FAKE_AGY_STATUS='ERROR'))
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertEqual(self.status('a3')['agyStatus'], 'ERROR')

    def test_task_names_are_checked_and_never_reused(self):
        self.assertEqual(self.run_tool('run', '--to', 'agy', '--task', '../x', '--cwd', str(self.work), '--prompt', 'x').returncode, 2)
        self.assertEqual(self.run_tool('run', '--to', 'agy', '--task', 'same', '--cwd', str(self.work), '--prompt', 'x').returncode, 0)
        again = self.run_tool('run', '--to', 'agy', '--task', 'same', '--cwd', str(self.work), '--prompt', 'x')
        self.assertEqual(again.returncode, 2)
        self.assertIn('already exists', again.stderr)

    def test_status_and_result(self):
        self.run_tool('run', '--to', 'agy', '--task', 'a2', '--cwd', str(self.work), '--prompt', 'hello')
        out = self.run_tool('status', '--cwd', str(self.work))
        self.assertRegex(out.stdout, r'a2\s+agy\s+done')
        out = self.run_tool('result', '--task', 'a2', '--cwd', str(self.work))
        self.assertIn('agy says: hello', out.stdout)

    def test_an_answer_the_console_cannot_encode_is_still_printed(self):
        """2026-12-26: a Chinese answer ended the run with UnicodeEncodeError and exit code 1 on Windows."""
        task = self.work / '.dispatch' / 'zh'
        task.mkdir(parents=True)
        (task / 'status.json').write_text('{"task": "zh", "to": "agy", "state": "done"}')
        (task / 'result.md').write_text('写好了', encoding='utf-8')
        out = subprocess.run([sys.executable, str(TOOL), 'result', '--task', 'zh', '--cwd', str(self.work)],
                             capture_output=True, env=dict(self.env, PYTHONIOENCODING='cp1252', PYTHONUTF8='0'), timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('写好了', out.stdout.decode('utf-8'))

    def test_missing_cli_is_a_clear_error(self):
        env = dict(self.env, PATH='/usr/bin:/bin')
        out = self.run_tool('run', '--to', 'agy', '--task', 'n', '--cwd', str(self.work), '--prompt', 'x', env=env)
        self.assertEqual(out.returncode, 2)
        self.assertIn('not found on PATH', out.stderr)


    def test_check_finds_a_codex_model_the_login_accepts_and_run_uses_it(self):
        (Path(self.env['CODEX_HOME']) / 'models_cache.json').write_text(json.dumps(
            {'models': [{'slug': 'bad-one'}, {'slug': 'codex-auto-review'}, {'slug': 'good-one'}]}))
        env = dict(self.env, FAKE_NEED_MODEL='good-one')
        out = self.run_tool('check', '--to', 'codex', env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('default model was refused', out.stdout)
        self.assertIn('WORKS with --model good-one', out.stdout)
        self.assertEqual(json.loads(self.settings.read_text())['codex']['model'], 'good-one')
        out = self.run_tool('run', '--to', 'codex', '--task', 'after', '--cwd', str(self.work), '--prompt', 'x', env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('good-one', self.args_file.read_text().splitlines())

    def test_check_agy_reports_answer_field_and_conversation_id(self):
        out = self.run_tool('check', '--to', 'agy', timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('WORKS with its default model', out.stdout)
        self.assertIn('conversation id for follow-ups: found', out.stdout)
        self.assertNotIn('not recognized', out.stdout)

    def test_check_reports_a_missing_cli(self):
        out = self.run_tool('check', env=dict(self.env, PATH='/usr/bin:/bin'), timeout=60)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout.count('not found on PATH'), 2)


if __name__ == '__main__':
    unittest.main()
