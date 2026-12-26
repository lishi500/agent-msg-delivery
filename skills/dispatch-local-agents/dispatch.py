#!/usr/bin/env python3
"""Hand one task to Codex (`codex exec`) or Antigravity (`agy -p`) on this machine and wait until it is done.

Run it as a Claude Code background task. It exits when the worker exits, which wakes Claude up; the result is
printed at the end and kept in files. macOS, Linux and Windows; Python 3.8+, standard library only.

    python dispatch.py run --to codex --task fix-tests --cwd C:/work/repo --prompt-file task.md
    python dispatch.py run --to agy --task review --prompt "Review src/api for missing error handling"
    python dispatch.py run --to codex --task fix-tests-2 --resume <session id> --prompt "Also update the docs"
    python dispatch.py status [--cwd DIR] [TASK]
    python dispatch.py result --task fix-tests [--cwd DIR]
    python dispatch.py check [--to codex|agy]      # first use on a machine: find what works, remember it

Each task gets `<cwd>/.dispatch/<task>/`: prompt.md, result.md, output.log, status.json (and raw.json for agy).
Exit code: 0 done, 1 the worker failed, 2 bad usage, 124 timed out, 128 + signal on cancellation.

`check` runs a one-word task on each worker, finds a model the login accepts (Codex lists them in
models_cache.json) and saves what works to dispatch-settings.json next to this file; `run` uses it by default.

Handled here so a prompt cannot get it wrong:
- the worker's stdin is closed (`codex exec` otherwise waits for more input and never exits);
- the prompt never goes through a shell: Codex reads it from stdin; agy gets it as an argument, except when
  agy is a .cmd/.bat shim on Windows, where it gets a one-line pointer to prompt.md instead (cmd.exe would
  re-parse quotes and & | < > in the prompt);
- the timeout covers the worker reading the prompt as well as its execution; timeout and catchable cancellation
  stop the owned process group (Windows uses best-effort tree cleanup);
- the Codex session id / agy conversation id is recorded for follow-ups (`--resume`).
"""
import argparse
from contextlib import ExitStack
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

TASK_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
PRINT_LIMIT = 6000  # characters of the result printed at the end (the full result stays in result.md)
WINDOWS = os.name == 'nt'


def fail(message, code=2):
    print('dispatch: %s' % message, file=sys.stderr)
    sys.exit(code)


def write_json(path, data):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(str(tmp), str(path))


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


SETTINGS = Path(os.environ.get('DISPATCH_SETTINGS') or Path(__file__).resolve().with_name('dispatch-settings.json'))


def settings():
    data = read_json(SETTINGS)
    return data if isinstance(data, dict) else {}


def save_setting(worker, **values):
    data = settings()
    data.setdefault(worker, {}).update({k: v for k, v in values.items() if v})
    write_json(SETTINGS, data)


def find_exe(name, override):
    exe = override or shutil.which(name)
    if not exe:
        fail('%s was not found on PATH (set --exe to its full path)' % name)
    return exe


def is_cmd_shim(exe):
    return WINDOWS and Path(exe).suffix.lower() in ('.cmd', '.bat')


def find_id(data, keys):
    """First string value under any of `keys`, searching nested JSON."""
    if isinstance(data, dict):
        for k in keys:
            if isinstance(data.get(k), str) and data[k]:
                return data[k]
        data = list(data.values())
    if isinstance(data, list):
        for v in data:
            found = find_id(v, keys)
            if found:
                return found
    return None


# agy 1.5.9 prints {"conversation_id", "status": "SUCCESS", "response", "duration_seconds", "num_turns", "usage"}.
ANSWER_KEYS = ('response', 'result', 'text', 'output', 'content', 'message', 'answer')


def agy_text(raw):
    """The answer text from `agy -p --output-format json` output; the raw text if it is not JSON."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
        for line in raw.splitlines():  # stream-json / JSON lines: keep the last object
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                data = obj
    if data is None:
        return raw.strip(), None, False, None
    text = find_id(data, ANSWER_KEYS)
    conv = find_id(data, ('conversation_id', 'conversationId', 'sessionId', 'session_id'))
    status = data.get('status') if isinstance(data, dict) and isinstance(data.get('status'), str) else None
    return (text if text is not None else raw.strip()), conv, text is not None, status


def build(opts, d, prompt):
    """(argv, stdin bytes or None, where stdout goes: 'log' or 'raw')."""
    result = str(d / 'result.md')
    if opts.to == 'codex':
        exe = find_exe('codex', opts.exe)
        # Sandbox and cwd are parent `exec` options, not `exec resume` options.
        argv = [exe, 'exec', '-C', str(opts.cwd), '-s', opts.sandbox]
        if opts.resume:
            argv.append('resume')
        argv += ['--skip-git-repo-check', '-o', result]
        if opts.model:
            argv += ['-m', opts.model]
        argv += opts.extra
        if opts.resume:
            argv += ['--', opts.resume]
        argv.append('-')  # read the prompt from the finite stdin file
        return argv, 'log'
    exe = find_exe('agy', opts.exe)
    text = prompt
    if is_cmd_shim(exe):
        text = ('Your task is written in the file %s. Read that file and do the task exactly as it says. '
                'Your final answer is collected as the result.' % (d / 'prompt.md').as_posix())
    argv = [exe, '-p', text, '--output-format', 'json']
    if opts.model:
        argv += ['--model', opts.model]
    if opts.resume:
        argv += ['--conversation', opts.resume]
    argv += opts.extra
    return argv, 'raw'


def stop_worker(proc):
    """Best-effort tree cleanup; reap the worker within a bounded grace period."""
    if WINDOWS:
        # A process group can accept CTRL_BREAK_EVENT when it shares our console.
        # In a headless launcher this may fail; fall through to taskkill.
        if proc.poll() is None:
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
                proc.wait(timeout=1)
                return False  # The root stopped gracefully; descendant cleanup is unverified.
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        if proc.poll() is None:
            try:
                result = subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)],
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
                tree_stopped = result.returncode == 0
            except (OSError, subprocess.SubprocessError):
                tree_stopped = False
        else:
            return False  # The root is gone; taskkill cannot enumerate descendants by its PID.
    else:
        # start_new_session=True makes this a task-owned process group. Signal
        # the group even if the leader is exiting and still needs to be reaped.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            tree_stopped = True
        except ProcessLookupError:
            tree_stopped = True
        except OSError:
            tree_stopped = False
    try:
        if proc.poll() is None and not tree_stopped:
            proc.kill()
        proc.wait(timeout=5)
        return tree_stopped
    except (OSError, subprocess.TimeoutExpired):
        return False


class Cancelled(Exception):
    def __init__(self, signum):
        self.signum = signum


def wait_worker(proc, deadline, cancelled):
    while True:
        if cancelled():
            raise Cancelled(cancelled())
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, 0)
        try:
            return proc.wait(timeout=min(0.2, remaining) if remaining is not None else 0.2)
        except subprocess.TimeoutExpired:
            pass


def run(opts):
    if not TASK_NAME.match(opts.task):
        fail('task name must be letters, digits, . _ - (up to 64)')
    saved = settings().get(opts.to) or {}
    opts.model = opts.model or saved.get('model')
    opts.exe = opts.exe or saved.get('exe')
    opts.cwd = Path(opts.cwd).resolve()
    if not opts.cwd.is_dir():
        fail('no such folder: %s' % opts.cwd)
    if opts.prompt_file:
        prompt = Path(opts.prompt_file).read_text(encoding='utf-8')
    elif opts.prompt is not None:
        prompt = opts.prompt
    else:
        fail('give --prompt or --prompt-file')
    if not prompt.strip():
        fail('the prompt is empty')
    if opts.to == 'codex' and opts.resume and opts.extra:
        fail('extra worker flags are not supported with Codex --resume; use --model and --sandbox on dispatch')
    if opts.timeout < 0 or not math.isfinite(opts.timeout * 60):
        fail('--timeout must be a finite non-negative number')
    d = opts.cwd / '.dispatch' / opts.task
    argv, stdout_to = build(opts, d, prompt)
    stop_signal = None

    def cancel(signum, _frame):
        nonlocal stop_signal
        # Remember the signal rather than raising from inside Popen: the worker
        # handle must be assigned before we can clean up its process group.
        if stop_signal is None:
            stop_signal = signum

    handlers = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    if WINDOWS:
        handlers[signal.SIGBREAK] = signal.getsignal(signal.SIGBREAK)
    try:
        for signum in handlers:
            signal.signal(signum, cancel)
        return run_task(opts, d, prompt, argv, stdout_to, lambda: stop_signal)
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)


def run_task(opts, d, prompt, argv, stdout_to, cancelled):
    try:
        d.mkdir(parents=True)
    except FileExistsError:
        fail('task %r already exists in %s; use a new name (a follow-up: --resume with a new task name)' % (opts.task, d.parent))
    prompt_file = d / 'prompt.md'
    prompt_file.write_bytes(prompt.encode('utf-8'))
    status = {'task': opts.task, 'to': opts.to, 'cwd': str(opts.cwd), 'state': 'running', 'startedAt': time.time(),
              'dispatcherPid': os.getpid(), 'resume': opts.resume,
              'command': [Path(argv[0]).name] + argv[1:-1 if stdout_to == 'log' else None]}
    if stdout_to == 'raw':
        status['command'] = [Path(argv[0]).name, '-p', '<prompt>'] + argv[3:]
    write_json(d / 'status.json', status)
    deadline = time.monotonic() + opts.timeout * 60 if opts.timeout else None
    session, text, proc = None, '', None
    state, code = 'failed', 1
    kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {'start_new_session': True}
    try:
        with ExitStack() as stack:
            log = stack.enter_context((d / 'output.log').open('wb'))
            out = stack.enter_context((d / 'raw.json').open('wb')) if stdout_to == 'raw' else log
            # Read from the private task copy of the prompt until EOF; the
            # parent has no pipe write that a non-reading CLI can block.
            stdin = stack.enter_context(prompt_file.open('rb')) if opts.to == 'codex' else subprocess.DEVNULL
            if cancelled():
                raise Cancelled(cancelled())
            proc = subprocess.Popen(argv, cwd=str(opts.cwd), stdin=stdin, stdout=out, stderr=log, **kwargs)
            status['pid'] = proc.pid
            write_json(d / 'status.json', status)
            worker_code = wait_worker(proc, deadline, cancelled)
        if cancelled():
            raise Cancelled(cancelled())
        if opts.to == 'codex':
            m = re.search(r'session id:\s*([0-9a-fA-F-]{8,})', (d / 'output.log').read_text(encoding='utf-8', errors='replace'))
            session = m.group(1) if m else None
            text = (d / 'result.md').read_text(encoding='utf-8', errors='replace') if (d / 'result.md').exists() else ''
        else:
            text, session, recognized, agy_status = agy_text((d / 'raw.json').read_text(encoding='utf-8', errors='replace'))
            status['answerFieldRecognized'] = recognized
            status['agyStatus'] = agy_status
            if agy_status and agy_status.upper() != 'SUCCESS' and worker_code == 0:
                worker_code = 1  # agy said the turn did not succeed
            if text:
                (d / 'result.md').write_text(text, encoding='utf-8')
        if cancelled():
            raise Cancelled(cancelled())
        if worker_code == 0 and text.strip():
            state, code = 'done', 0
    except subprocess.TimeoutExpired:
        state, code = 'timeout', 124
    except (Cancelled, KeyboardInterrupt) as error:
        signum = error.signum if isinstance(error, Cancelled) else signal.SIGINT
        state, code = 'cancelled', 128 + signum
        status['signal'] = signal.Signals(signum).name
    except Exception as error:
        status['error'] = str(error)
    finally:
        if proc is not None:
            if state in ('timeout', 'cancelled') or proc.returncode is None:
                status['cleanupConfirmed'] = stop_worker(proc)
            status['workerExitCode'] = proc.returncode
        result = d / 'result.md'
        status.update(state=state, exitCode=code, endedAt=time.time(), sessionId=session or opts.resume,
                      result=str(result) if result.is_file() else None)
        write_json(d / 'status.json', status)

    minutes = (status['endedAt'] - status['startedAt']) / 60
    shown = '%s (stopped by --timeout; worker exit %s)' % (code, status.get('workerExitCode')) if state == 'timeout' else code
    print('task %s (%s): %s after %.1f min, exit code %s' % (opts.task, opts.to, state.upper(), minutes, shown))
    if status.get('cleanupConfirmed') is False:
        print('Could not confirm full worker cleanup; check for remaining processes.', file=sys.stderr)
    if status.get('error'):
        print('dispatch: %s' % status['error'], file=sys.stderr)
    if session:
        print('%s id for follow-ups (--resume): %s' % ('session' if opts.to == 'codex' else 'conversation', session))
    print('files: %s' % d)
    if state == 'done':
        print('--- result ---')
        print(text if len(text) <= PRINT_LIMIT else text[:PRINT_LIMIT] + '\n... (cut; full result in result.md)')
        return 0
    if state == 'timeout':
        print('Stopped after %s min (--timeout). Partial output is in output.log.' % opts.timeout)
        return code
    if state == 'cancelled':
        print('Stopped by %s. Partial output is in output.log.' % status['signal'])
        return code
    log_path = d / 'output.log'
    if log_path.is_file():
        tail = log_path.read_text(encoding='utf-8', errors='replace').strip().splitlines()[-15:]
        print('--- last lines of output.log ---')
        print('\n'.join(tail))
    return code


def show_status(opts):
    root = Path(opts.cwd).resolve() / '.dispatch'
    names = [opts.task] if opts.task else sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    if not names:
        print('no tasks in %s' % root)
    for name in names:
        s = read_json(root / name / 'status.json') or {}
        if s.get('state') == 'running':
            owner, worker = s.get('dispatcherPid'), s.get('pid')
            if owner and not alive(owner):
                s['state'] = ('dispatcher stopped; worker may still be running' if worker and alive(worker)
                              else 'dispatcher stopped without a terminal status')
            elif worker and not alive(worker) and not owner:
                s['state'] = 'ended without a status (the dispatcher was stopped)'
        print('%-24s %-6s %s' % (name, s.get('to', '?'), s.get('state', 'unknown')))
    return 0


def alive(pid):
    if WINDOWS:
        out = subprocess.run(['tasklist', '/FI', 'PID eq %d' % pid, '/NH'], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def show_result(opts):
    d = Path(opts.cwd).resolve() / '.dispatch' / opts.task
    s = read_json(d / 'status.json')
    if not s:
        fail('no task %r in %s' % (opts.task, d.parent))
    print('task %s (%s): %s' % (opts.task, s.get('to'), s.get('state')))
    if s.get('sessionId'):
        print('id for follow-ups (--resume): %s' % s['sessionId'])
    r = d / 'result.md'
    print(r.read_text(encoding='utf-8', errors='replace') if r.exists() else '(no result)')
    return 0


MODEL_REFUSED = re.compile(r'model[^\n]*(not supported|does not exist|not found|unknown|invalid|not available)', re.I)


def codex_models():
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    data = read_json(home / 'models_cache.json')
    items = data.get('models', []) if isinstance(data, dict) else (data or [])
    names = []
    for m in items if isinstance(items, list) else []:
        name = (m.get('slug') or m.get('id') or m.get('model')) if isinstance(m, dict) else m
        if isinstance(name, str) and 'review' not in name:
            names.append(name)
    return names


def smoke(worker, model, exe, timeout):
    """Run a one-word task. Returns (state, status dict, log tail)."""
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix='dispatch-check-'))
    argv = [sys.executable, str(Path(__file__).resolve()), 'run', '--to', worker, '--task', 'check', '--cwd', str(tmp),
            '--timeout', str(timeout), '--prompt', 'Reply with exactly one word: ok']
    if worker == 'codex':
        argv += ['--sandbox', 'read-only']
    if model:
        argv += ['--model', model]
    if exe:
        argv += ['--exe', exe]
    env = dict(os.environ, DISPATCH_SETTINGS=str(tmp / 'none.json'))  # test exactly these settings
    subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
    d = tmp / '.dispatch' / 'check'
    s = read_json(d / 'status.json') or {}
    log = (d / 'output.log').read_text(encoding='utf-8', errors='replace') if (d / 'output.log').exists() else ''
    shutil.rmtree(str(tmp), ignore_errors=True)
    return s.get('state', 'failed'), s, log


def check(opts):
    workers = ['codex', 'agy'] if opts.to == 'all' else [opts.to]
    working = 0
    for worker in workers:
        saved = settings().get(worker) or {}
        exe = opts.exe or saved.get('exe') or shutil.which(worker)
        print('== %s' % worker)
        if not exe:
            print('   not found on PATH (install it, or run check with --exe <full path>)')
            continue
        try:
            version = subprocess.run([exe, '--version'], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                     timeout=60).stdout.strip().splitlines()
        except (OSError, subprocess.SubprocessError) as error:
            print('   %s does not run: %s' % (exe, error))
            continue
        print('   %s  %s' % (exe, version[0] if version else ''))
        first = opts.model or saved.get('model')
        tried = [first]
        state, s, log = smoke(worker, first, exe, opts.timeout)
        if state != 'done' and worker == 'codex' and not opts.model and MODEL_REFUSED.search(log):
            print('   the default model was refused: %s' % MODEL_REFUSED.search(log).group(0))
            for name in [m for m in codex_models() if m != first][:3]:
                print('   trying --model %s' % name)
                tried.append(name)
                state, s, log = smoke(worker, name, exe, opts.timeout)
                if state == 'done':
                    break
        model = tried[-1]
        if state != 'done':
            print('   NOT WORKING (%s). Last lines of its log:' % state)
            print('\n'.join('     ' + l for l in log.strip().splitlines()[-8:]))
            continue
        working += 1
        print('   WORKS%s' % (' with --model %s' % model if model else ' with its default model'))
        if worker == 'agy':
            if not s.get('answerFieldRecognized'):
                print('   note: the answer field in agy\'s JSON was not recognized; results will be the raw JSON')
            print('   conversation id for follow-ups: %s' % ('found' if s.get('sessionId') else 'NOT found (--resume will not work)'))
        if not opts.no_save:
            save_setting(worker, model=model, exe=opts.exe)
            print('   saved to %s' % SETTINGS)
    return 0 if working else 1


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # a Windows pipe may be cp1252: a Chinese answer must not end in an error
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = p.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run', help='run one task and wait for it')
    r.add_argument('--to', choices=['codex', 'agy'], required=True)
    r.add_argument('--task', required=True, help='short name; files go to <cwd>/.dispatch/<task>/')
    r.add_argument('--cwd', default='.', help='folder the worker works in (default: current)')
    r.add_argument('--prompt')
    r.add_argument('--prompt-file')
    r.add_argument('--timeout', type=float, default=60, help='minutes; 0 = no limit (default 60)')
    r.add_argument('--model')
    r.add_argument('--sandbox', default='workspace-write', choices=['read-only', 'workspace-write'], help='Codex only')
    r.add_argument('--resume', help='Codex session id or agy conversation id of an earlier task')
    r.add_argument('--exe', help='full path to codex/agy if it is not on PATH')
    r.add_argument('extra', nargs='*', help='more worker flags, after --')
    s = sub.add_parser('status', help='list tasks and their state')
    s.add_argument('task', nargs='?')
    s.add_argument('--cwd', default='.')
    g = sub.add_parser('result', help='print a task result')
    g.add_argument('--task', required=True)
    g.add_argument('--cwd', default='.')
    c = sub.add_parser('check', help='first use on a machine: try each worker, find a model that works, save it')
    c.add_argument('--to', choices=['codex', 'agy', 'all'], default='all')
    c.add_argument('--model', help='try only this model')
    c.add_argument('--exe', help='full path to the CLI if it is not on PATH')
    c.add_argument('--timeout', type=float, default=5, help='minutes per try (default 5)')
    c.add_argument('--no-save', action='store_true')
    opts = p.parse_args(argv)
    if opts.cmd == 'check':
        return check(opts)
    if opts.cmd == 'run':
        return run(opts)
    if opts.cmd == 'status':
        return show_status(opts)
    return show_result(opts)


if __name__ == '__main__':
    sys.exit(main())
