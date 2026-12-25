#!/usr/bin/env python3
"""Install Agent Msg Inbox as a local Cursor plugin (a copy, so later edits here do not change it).

    python3 install.py --store-code <folder with inbox_store.py> --runtime <inbox folder> [--dest DIR]

Writes config.json and hooks/hooks.json with absolute paths into the copy. Remove the plugin by deleting DIR
(default ~/.cursor/plugins/local/agent-inbox) and restarting Cursor.

Also adds the hooks to ~/.cursor/hooks.json, because the new Agents Window ignores a plugin's own hooks; entries of other
tools stay, and the file as it was is kept as hooks.json.before-agent-inbox.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).expanduser().resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from update import Failed, Skip, install_copied  # noqa: E402

PARTS = ['bin', 'commands', 'panel.html', 'README.md', 'LICENSE']
EVENTS = ['sessionStart', 'beforeSubmitPrompt', 'postToolUse', 'beforeMCPExecution', 'stop']


def command_line(argv, platform=sys.platform):
    if platform != 'win32':
        return shlex.join(argv)
    # Write a cmd.exe command with all path arguments quoted, including paths
    # with spaces, ampersands, or parentheses. Reject cmd environment expansion.
    if any(any(ch in arg for ch in '\0\r\n"%!') for arg in argv):
        raise ValueError('Windows hook paths cannot contain quotes, %, !, or line breaks')
    return ' '.join(subprocess.list2cmdline([arg]) if not arg or any(ch in arg for ch in ' \t')
                    else '"' + arg + '\\' * (len(arg) - len(arg.rstrip('\\'))) + '"' for arg in argv)


def mcp_config(python):
    config = json.loads((HERE / 'mcp.json').read_text(encoding='utf-8'))
    config['mcpServers']['agent-inbox']['command'] = python
    return config


def hooks_config(dest, python, platform=sys.platform):
    hook = dest / 'bin' / 'hook.py'
    def entry(event):
        e = {'command': command_line([python, str(hook), event], platform), 'timeout': 10}
        if event == 'stop':
            e['loop_limit'] = 10  # hook.py stays below this, so Cursor never drops a followup it handed over
        return e
    return {'version': 1, 'hooks': {event: [entry(event)] for event in EVENTS}}


# A deleted plugin must not leave a hook that fails: Python ends with code 2 for a missing file, and Cursor takes 2 as
# "block this prompt".
IF_PRESENT = "import os,runpy,sys;del sys.argv[0];p=sys.argv[0];os.path.exists(p) and runpy.run_path(p,run_name='__main__')"


def user_hooks_config(dest, python, current=None, platform=sys.platform):
    """~/.cursor/hooks.json with this plugin's hooks added, or None when they are in it already."""
    current = {'version': 1, 'hooks': {}} if current is None else current
    if not isinstance(current, dict) or not isinstance(current.get('hooks', {}), dict) \
            or not all(isinstance(rows, list) for rows in current.get('hooks', {}).values()):
        raise Skip('~/.cursor/hooks.json has an unknown form; nothing was added to it.')
    hook = str(dest / 'bin' / 'hook.py')
    if json.dumps(hook)[1:-1] in json.dumps(current):
        return None
    ours = hooks_config(dest, python, platform)['hooks']
    hooks = {event: list(rows) for event, rows in current.get('hooks', {}).items()}
    for event, rows in ours.items():
        command = command_line([python, '-c', IF_PRESENT, hook, event, 'user'], platform)
        hooks.setdefault(event, []).append(dict(rows[0], command=command))
    return dict({'version': 1}, **dict(current, hooks=hooks))


def install_user_hooks(dest, python):
    if [p.name for p in list(dest.parents)[:2]] != ['local', 'plugins']:
        return None  # not under a .cursor folder
    path = (dest.parents[2] / 'hooks.json').resolve()
    before = path.read_text(encoding='utf-8') if path.exists() else None
    try:
        merged = user_hooks_config(dest, python, None if before is None else json.loads(before))
    except ValueError:
        raise Skip('Cannot read %s as JSON; nothing was added to it.' % path) from None
    if merged is not None:
        if before is not None:
            path.with_name('hooks.json.before-agent-inbox').write_text(before, encoding='utf-8')
        tmp = path.with_name('.hooks.json.tmp')
        tmp.write_text(json.dumps(merged, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--store-code', help='shared core directory (keep existing when omitted)')
    ap.add_argument('--runtime', help='inbox path (keep existing when omitted)')
    ap.add_argument('--python', help='interpreter for a fresh install; existing hooks are preserved')
    ap.add_argument('--dest', default=str(Path.home() / '.cursor' / 'plugins' / 'local' / 'agent-inbox'))
    args = ap.parse_args()
    if args.python and (Path(args.dest).expanduser() / 'hooks/hooks.json').exists():
        ap.error('existing hook declarations are preserved; set the interpreter in the installed hook configuration explicitly')
    try:
        dest = install_copied(HERE, args.dest, PARTS, '.cursor-plugin/plugin.json', {
            'mcp.json': lambda _: mcp_config(args.python or sys.executable),
            'hooks/hooks.json': lambda dest: hooks_config(dest, args.python or sys.executable),
        }, store_code=args.store_code, runtime=args.runtime)
        user_hooks = install_user_hooks(dest, args.python or sys.executable)
    except (Skip, Failed, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print('installed to', dest)
    if user_hooks:
        print('hooks are in', user_hooks)
    print('quit Cursor completely and open it again, then type /inbox in a chat')


if __name__ == '__main__':
    main()
