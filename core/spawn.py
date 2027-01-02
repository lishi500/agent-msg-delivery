#!/usr/bin/env python3
"""Start a conversation in another app on this computer, for a task, and let it write back by itself.

    spawn.py codex --cwd <folder> [--from <your session>] [--name <name>] [--title <title>] "<task>"
    spawn.py codex --cwd <folder> --task-file <file>            a long task
    spawn.py claude --cwd <folder> --from <your session> "<task>"
    spawn.py handoff <claude session name>                        import into Desktop from a terminal
    spawn.py status <name>                                      did it get its task, did it answer?

`--from` is the session that gives the task and gets the answers; in a Claude Code session it may be left out.

What happens, in this order:
1. everything is checked first: the folder, the app, its sign-in, the connector. Nothing is made when something is missing;
2. an empty conversation is made in that folder, in the app's project for it. Its ID comes from that very call;
3. Auto is on in the new conversation, as it is the user's own. In the session that asked, only its answers go in without a
   click;
4. the task goes in as an ordinary message. From then on it is a conversation like any other: the app runs it with the
   user's own settings, the user can open it and write in it, and corrections go to the same conversation with send.py.

The same command again starts nothing new, also when the first one was cut off: it goes on where that one ended. --new
starts another conversation for the same task."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart  # noqa: E402
import codex_headless  # noqa: E402
import relay_client  # noqa: E402
from inbox_store import Refused, Store, StoreError, answer_command, default_runtime  # noqa: E402

ANSWER = 30             # seconds the app's own server may take for one call
TAKEN = 40              # seconds to wait for the app to begin with the task, only to report it
QUIET = 15 * 60         # a turn that writes nothing for this long may have been cut off, as when the app was closed
LOCK_OLD = 180          # a start takes seconds; a lock this old was left by one that was ended
PROJECTS = uuid.UUID('6f1c1f0e-6c0e-4b8e-9d0c-3a3f5f0f7b21')     # one request ID per folder: a repeated request makes no second project


class Problem(Exception):
    """Nothing was started, and why."""


class Codex:
    host, label = 'codex', 'Codex'

    def __init__(self, server=None):
        self.server = server or codex_headless.AppServer

    def _open(self):
        argv = codex_headless.codex_command()
        if not argv:
            raise Problem('Codex is not installed here (no `codex` command found; or set AGENT_MSG_DELIVERY_CODEX)')
        try:
            return self.server(argv, wait=ANSWER)
        except Exception as error:  # noqa: BLE001
            raise Problem('Codex does not start: %s' % (str(error)[:200] or type(error).__name__))

    def check(self):
        if sys.platform == 'darwin' and not self._app():
            raise Problem('no Codex desktop app is registered to open codex:// links on this Mac; open the app once and retry')
        if os.name == 'nt' and not self._app():
            raise Problem('the Codex desktop app is not installed here; it is what runs the conversation')
        server = self._open()
        try:
            account = server.call('account/read', {})
        except codex_headless.RpcError:
            return      # an older Codex cannot say
        except Exception as error:  # noqa: BLE001
            raise Problem('Codex does not answer: %s' % (str(error)[:200] or type(error).__name__))
        finally:
            server.close()
        if account.get('requiresOpenaiAuth') and not account.get('account'):
            raise Problem('Codex is not signed in; the user signs in there (the app, or `codex login`), then run this again')

    @staticmethod
    def _app():
        if sys.platform == 'darwin':
            # Ask Launch Services about the actual wake URL without opening it. On some Macs
            # the Codex bundle is named ChatGPT.app; checking /Applications/Codex.app is wrong.
            script = ('ObjC.import("AppKit"); '
                      'const url = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL('
                      '$.NSURL.URLWithString("codex://threads/wake/00000000-0000-0000-0000-000000000000")); '
                      'ObjC.unwrap(url.path) ? ObjC.unwrap($.NSBundle.bundleWithURL(url).bundleIdentifier) : ""')
            try:
                result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script],
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)
                return result.returncode == 0 and result.stdout.strip() == 'com.openai.codex'
            except (OSError, subprocess.TimeoutExpired):
                return False
        import winreg
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, 'codex'))      # who opens codex:// links
            return True
        except OSError:
            return False

    def start(self, cwd, title):
        """An empty conversation: (its ID, what is known about it). It has run nothing yet."""
        server = self._open()
        try:
            project = self._project(server, cwd)
            made = server.call('thread/start', dict({'cwd': cwd}, **({'projectId': project['id']} if project else {})))
            thread = made['thread']['id']
            try:
                server.call('thread/name/set', {'threadId': thread, 'name': title})
            except Exception:  # noqa: BLE001 - only its title
                pass
            sandbox = made.get('sandbox')
            return thread, {'project': (project or {}).get('name'), 'access': sandbox.get('type') if isinstance(sandbox, dict) else sandbox,
                            'approval': made.get('approvalPolicy') if isinstance(made.get('approvalPolicy'), str) else None}
        except Exception as error:  # noqa: BLE001 - at worst an empty conversation is left, which does nothing
            raise Problem('Codex did not make a conversation: %s' % (str(error)[:200] or type(error).__name__))
        finally:
            server.close()      # while this process holds the conversation, the app cannot run it

    @staticmethod
    def _project(server, cwd):
        """The project of this folder in the app (else the nearest one around it), made when there is none."""
        def key(path):
            return os.path.normcase(os.path.abspath(path))
        here, best, cursor = key(cwd), None, None
        try:
            for _ in range(20):
                page = server.call('project/list', dict({'cursor': cursor} if cursor else {}))
                for p in page.get('data') or []:
                    for root in p.get('roots') or []:
                        path = key(root['path']) if isinstance(root, dict) and root.get('path') else None
                        if path and (here == path or here.startswith(path.rstrip(os.sep) + os.sep)) and len(path) > len(best[0] if best else ''):
                            best = (path, p)
                cursor = page.get('nextCursor')
                if not cursor:
                    break
            if best:
                return best[1]
            return server.call('project/create', {'idempotencyKey': str(uuid.uuid5(PROJECTS, here)), 'name': Path(cwd).name or cwd,
                                                  'roots': [{'path': cwd}]})['project']
        except (codex_headless.RpcError, KeyError, TypeError):
            return None     # a Codex without projects: the folder still counts

    @staticmethod
    def link(thread):
        return 'codex://threads/%s' % thread

    def turns(self, thread):
        """(how many turns, the last one's status, its error, seconds since it wrote anything), or None when unreadable."""
        try:
            server = self._open()
        except Problem:
            return None
        try:
            seen = server.call('thread/read', {'threadId': thread, 'includeTurns': True})['thread']
            turns = seen.get('turns') or []
        except Exception:  # noqa: BLE001
            return None
        finally:
            server.close()
        last = turns[-1] if turns else {}
        error, status = last.get('error'), last.get('status')
        if status == 'interrupted' and not last.get('completedAt'):
            status = 'inProgress'       # what a turn that runs in the app looks like from another process
        try:
            quiet = time.time() - os.path.getmtime(seen['path'])
        except (OSError, KeyError, TypeError):
            quiet = 0
        return len(turns), status, (error.get('message') if isinstance(error, dict) else error) or None, quiet


class Claude:
    host, label = 'claude', 'Claude Code'

    def check(self):
        import claude_cli
        exe = claude_cli.command()
        if not exe:
            raise Problem('Claude Code CLI is not installed here')
        try:
            good = claude_cli.authenticated(exe)
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            raise Problem('Claude Code could not report its sign-in state') from None
        if not good:
            raise Problem('Claude Code is not signed in; sign in with claude auth login first')

    @staticmethod
    def start(cwd, title):
        # Only allocate an ID here; the exclusively reserved first request creates its CLI history.
        import claude_cli
        return str(uuid.uuid4()), {'access': 'claudeAsksNothing' if claude_cli.asks_nothing() else 'claudeOwn'}

    @staticmethod
    def link(thread):
        return None  # Claude Desktop cannot open this ID until the user imports its CLI history.

    @staticmethod
    def turns(thread):
        store = Store(default_runtime())
        with store._locked():
            msgs, state = store._load()
        session = state['sessions'].get(thread) or {}
        sent = [m for m in msgs if m.get('to') == thread and (m.get('attempt') or {}).get('threadId') == thread]
        if session.get('claudeSpawnFlight'):
            return len(sent), 'inProgress', None, 0
        return len(sent), ('failed' if session.get('claudeSpawnPaused') else 'completed'), session.get('hostProblem'), 0


TOOLS = {'codex': Codex, 'claude': Claude}


class Records:
    """What was started, one file per request, so that a repeated or cut-off command makes no second conversation."""

    def __init__(self, root, key):
        self.folder = Path(root) / 'spawn'
        self.path, self.lock = self.folder / (key + '.json'), self.folder / (key + '.lock')

    def __enter__(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        for last in (False, True):
            try:
                os.close(os.open(str(self.lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                return self
            except FileExistsError:
                try:
                    old = time.time() - self.lock.stat().st_mtime > LOCK_OLD
                except FileNotFoundError:
                    continue
                if last or not old:
                    break
                self._drop()
        raise Problem('this very task is being started right now; look with: spawn.py status, in a few seconds')

    def __exit__(self, *_):
        self._drop()

    def _drop(self):
        try:
            self.lock.unlink()
        except OSError:
            pass

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def write(self, data):
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        os.replace(str(tmp), str(self.path))


def inbox(store):
    """(messages, thread ID -> session)"""
    with store._locked():
        msgs, state = store._load()
    return msgs, state['sessions']


def sender(store, name):
    """(thread ID, name) of the session that gives the task."""
    sessions = inbox(store)[1]
    if name:
        found = next((t for t, s in sessions.items() if name in (t, s.get('name'))), None)
        if found is None:
            raise Problem('no session named %r on this computer; send.py --list shows them' % name)
        return found, sessions[found]['name']
    own = os.environ.get('CLAUDE_CODE_SESSION_ID')
    if own in sessions:
        return own, sessions[own]['name']
    raise Problem('say with --from which session gives the task and gets the answers (send.py --list shows the names)')


def spawn(store, tool, cwd, task, by=None, name=None, title=None, new=False, home=None):
    """Returns the record of the conversation; record['again'] says that it was there already."""
    cwd = os.path.abspath(os.path.expanduser(cwd))
    if not os.path.isdir(cwd):
        raise Problem('there is no folder %s' % cwd)
    if not task.strip():
        raise Problem('the task is empty')
    source, by = sender(store, by)
    key = hashlib.sha256('\0'.join((source, tool.host, os.path.normcase(cwd), task.strip())).encode('utf-8')).hexdigest()[:24]
    with Records(store.root, key) as records:
        record = {} if new else records.read()
        if record.get('message') and record.get('thread') in inbox(store)[1]:
            return dict(record, again=True)
        if autostart.running(home or relay_client.home()) is None:
            raise Problem('the connector is not running, and it is what hands over the messages. Start it: connector.py autostart install')
        if not record.get('thread') or record.get('message'):       # else: cut off after the conversation was made
            tool.check()
            if name and any(s.get('name') == name.strip().lower() for s in inbox(store)[1].values()):
                raise Problem('the name %s is taken' % name)
            title = (title or next(line for line in task.strip().splitlines() if line.strip()).strip())[:60]
            thread, facts = tool.start(cwd, title)
            record = dict(facts, tool=tool.host, thread=thread, cwd=cwd, link=tool.link(thread), at=time.time(), task=uuid.uuid4().hex[:24])
            if tool.host == 'codex':
                record['spawnReply'] = 'codex-final'
            elif tool.host == 'claude':
                record['spawnReply'] = 'claude-cli-final'
            records.write(record)
        binding = {'cwd': cwd}
        if record.get('spawnReply'):
            binding['spawnReply'] = record['spawnReply']
        if record.get('spawnReply') == 'claude-cli-final' and record['thread'] not in inbox(store)[1]:
            binding['spawnRunner'] = 'claude-cli'
        paired = store.pair_spawned(record['thread'], source, host=tool.host, name=name, link=record['link'], facts=binding)
        store.add(by, task, to=record['thread'], msg_id=record['task'])     # the same ID again adds nothing
        record.update(message=record['task'], name=paired['name'], by=paired['by'])
        records.write(record)
        return record


def view(store, tool, name):
    """How far a started conversation is, from the inbox and the app itself."""
    msgs, sessions = inbox(store)
    thread = next((t for t, s in sessions.items() if name in (t, s.get('name'))), None)
    s = sessions.get(thread) or {}
    if not s.get('spawnedBy'):
        raise Problem('%s was not started with spawn.py' % name)
    given = [m for m in msgs if m.get('to') == thread and not m.get('noAuto')       # not those of others
             and store.spawn_requester({'sessions': sessions}, m) == s['spawnedBy']]
    answers = [m for m in msgs if m.get('to') == s['spawnedBy'] and (m.get('senderSessionId') or m.get('sender')) in (thread, s['name'])
               and not m.get('origin') and not m.get('spawnWakeNoticeFor') and m.get('receivedAt', 0) >= s.get('spawnedAt', 0)]
    turns = tool.turns(thread)
    last = given[-1] if given else {}
    terminal = next((m for m in reversed(answers) if m.get('spawnReplyTo') and m['spawnReplyTo'] == last.get('id')), None)
    if terminal:
        outcome = terminal.get('spawnReplyOutcome', 'answered')
        state = 'it has answered' if outcome == 'answered' else 'a terminal notice was returned (%s)' % outcome
    elif last.get('status') == 'pending':
        state = 'its last message still waits: ' + (store.consumer(thread).get('reason') or 'it goes in when the turn before it ends')
    elif last.get('status') == 'unknown':
        state = 'it is not known whether its last message got in; look into the conversation before you send it again'
    elif turns and turns[1] == 'failed':
        state = 'its last turn FAILED: %s' % (turns[2] or 'the app gave no reason')
    elif turns and turns[1] == 'inProgress':
        state = 'it is working' if turns[3] < QUIET else \
            'it began, but nothing has come from it for %d minutes; look into the conversation' % (turns[3] // 60)
    elif answers and answers[-1].get('seq', 0) > last.get('seq', 0):
        outcome = answers[-1].get('spawnReplyOutcome', 'answered')
        state = 'it has answered' if outcome == 'answered' else 'a terminal notice was returned (%s)' % outcome
    elif turns and turns[0]:
        state = 'its last turn ended (%s) without an answer to you; look into the conversation' % turns[1]
    else:
        state = 'the app has not begun yet'
    return {'name': s['name'], 'thread': thread, 'link': s.get('link'), 'cwd': s.get('cwd'), 'state': state, 'answers': len(answers),
            'twoWay': bool(answers), 'turns': turns[0] if turns else None}


def access(record):
    kind = record.get('access')
    if kind == 'dangerFullAccess':
        return 'full access to this computer (the user\'s own Codex setting)'
    if kind == 'claudeAsksNothing':
        return 'full access to this computer, it asks for nothing (the user\'s own Claude Code setting)'
    if kind == 'claudeOwn':
        return 'the user\'s own Claude Code settings; what these would ask about is refused, as nobody is there to answer'
    said = {'workspaceWrite': 'may write in its folder', 'readOnly': 'may only read'}.get(kind, 'the user\'s own settings')
    return said + '; the user may have to allow its answer to you in the app, as that writes outside its folder'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('tool', choices=sorted(TOOLS) + ['status', 'handoff'])
    parser.add_argument('text', nargs='?', help='the task; with status: the name of the started session')
    parser.add_argument('--cwd', help='the folder it works in')
    parser.add_argument('--from', dest='by', help='the session that gives the task and gets the answers')
    parser.add_argument('--name', help='its name in Agent Msg Inbox (default: made up)')
    parser.add_argument('--title', help='the title in the app (default: the first line of the task)')
    parser.add_argument('--task-file', help='read the task from this file (UTF-8)')
    parser.add_argument('--new', action='store_true', help='another conversation, although this very task was started before')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_intermixed_args(argv)       # the task comes after the options
    store = Store(default_runtime())
    try:
        if args.tool == 'handoff':
            import claude_cli
            exe = claude_cli.command()
            if not args.text or not exe:
                raise Problem('handoff needs a spawned Claude session name and the Claude CLI')
            sid = next((t for t, s in inbox(store)[1].items() if args.text in (t, s.get('name'))), '')
            if not claude_cli.UUID.fullmatch(sid):
                raise Problem('no Claude CLI session to open by that name')
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise Problem('run handoff from a real terminal: Claude Desktop import requires a TTY')
            cwd = store.fence_claude_spawn(sid)
            rc = subprocess.call([exe, '--desktop', '--resume', sid], cwd=cwd, env=claude_cli.environment())
            if rc:
                raise Problem('Claude Desktop import failed; CLI remains fenced. Retry handoff in a real terminal.')
            print('Desktop import requested; the connector will no longer write this conversation via CLI.')
            return 0
        if args.tool == 'status':
            if not args.text:
                parser.error('status needs the name of the session')
            host = next((s.get('host') for t, s in inbox(store)[1].items() if args.text in (t, s.get('name'))), None)
            if host not in TOOLS:
                raise Problem('%s was not started with spawn.py' % args.text)
            got = view(store, TOOLS[host](), args.text)
            if args.json:
                print(json.dumps(got, ensure_ascii=False))
            else:
                print('%s: %s\n  answers so far: %d' % (got['name'], got['state'], got['answers']))
                if got.get('link'):
                    print('  ' + got['link'])
            return 0
        if bool(args.text) == bool(args.task_file) or not args.cwd:
            parser.error('a folder (--cwd) and one task are required: as text, or with --task-file')
        task = Path(args.task_file).read_text(encoding='utf-8-sig') if args.task_file else args.text
        tool = TOOLS[args.tool]()
        record = spawn(store, tool, args.cwd, task, args.by, args.name, args.title, args.new)
        begun = None
        if not record.get('again'):
            end = time.time() + TAKEN
            while begun is None and time.time() < end:
                time.sleep(3)
                turns = tool.turns(record['thread'])
                begun = turns if turns and turns[0] else None
    except (Problem, Refused, StoreError, OSError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False) if args.json else 'NOT STARTED: %s' % error)
        return 1
    if args.json:
        print(json.dumps(dict(record, ok=True, begun=bool(begun)), ensure_ascii=False))
        return 0
    me = answer_command()
    if record.get('again'):
        print('ALREADY STARTED at %s, nothing new was made (--new starts another one)' % time.strftime('%Y-%m-%d %H:%M', time.localtime(record['at'])))
    else:
        print('STARTED%s' % (': %s works on it' % tool.label if begun else ', but %s has not begun yet; look with: spawn.py status %s' % (tool.label, record['name'])))
    print('  session   %s, in %s%s' % (record['name'], record['cwd'], ' (project %s)' % record['project'] if record.get('project') else ''))
    if record['tool'] == 'claude':
        print('  open it   run spawn.py handoff %s in a terminal after the first successful reply' % record['name'])
    else:
        print('  open it   %s' % record['link'])
    print('  access    %s' % access(record))
    print('  auto      on in %s: every session on this computer reaches it without a click' % record['name'])
    print('  answers   come into %s by themselves; its other messages still wait for the user there, unless Auto was on already' % record['by'])
    print('  more work %s --to %s %s "..."' % (me, record['name'], record['by']))
    print('It has only answered when its message is here. Do not report the task as done before.')
    return 0


if __name__ == '__main__':
    from cli_encoding import utf8_stdio
    utf8_stdio()
    sys.exit(main())
