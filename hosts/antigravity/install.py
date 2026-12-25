#!/usr/bin/env python3
"""Install Agent Msg Inbox as an Antigravity plugin (a copy, with absolute paths).

    python3 install.py --store-code /folder/with/inbox_store.py --runtime /path/to/inbox [--dest DIR]

Copies the plugin to ~/.gemini/config/plugins/agent-inbox and writes config.json, hooks.json and
sidecars/inbox/sidecar.json. It does not touch ~/.gemini/config/config.json or ~/.gemini/settings.json:
turn the plugin and its sidecar on in Antigravity yourself.
"""
import argparse
import shlex
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).expanduser().resolve().parent
sys.path.insert(0, str(SRC.parents[1]))
from update import Failed, Skip, install_copied  # noqa: E402

PARTS = ['panel.html', 'bin', 'rules', 'LICENSE', 'README.md']


def command_line(argv, platform=sys.platform):
    if platform != 'win32':
        return shlex.join(argv)
    # This declaration is a shell command, unlike sidecar command/args.
    if any(any(ch in arg for ch in '\0\r\n"%!') for arg in argv):
        raise ValueError('Windows hook paths cannot contain quotes, %, !, or line breaks')
    return ' '.join(subprocess.list2cmdline([arg]) if not arg or any(ch in arg for ch in ' \t')
                    else '"' + arg + '\\' * (len(arg) - len(arg.rstrip('\\'))) + '"' for arg in argv)


def hooks(dest, python=None, platform=sys.platform):
    python = python or sys.executable
    def cmd(event):
        return {'type': 'command', 'command': command_line([python, str(dest / 'bin' / 'hook.py'), event], platform), 'timeout': 10}
    return {'agent-inbox': {
        'SessionStart': [cmd('SessionStart')],
        'PreInvocation': [cmd('PreInvocation')],
        'PostToolUse': [{'matcher': '*', 'hooks': [cmd('PostToolUse')]}],
        'Stop': [cmd('Stop')],
    }}


def sidecar(dest):
    return {
        'command': sys.executable,
        'args': [str(dest / 'bin' / 'server.py')],
        'restart_policy': 'always',
        'display_name': 'Agent Msg Inbox',
        'description': 'Messages from other agents, next to the conversation they are for. They go in when you press Deliver, or by themselves with Auto (off by default).',
        'has_web_ui': True,
        'ui_config': {'display_name': 'Agent Msg Inbox',
                      'views': [{'path': '/', 'title': 'Agent Msg Inbox', 'entrypoint': 'SIDECAR_UI_ENTRYPOINT_AUX_PANE'}]},
    }


def install(store_code, runtime, dest):
    return install_copied(SRC, dest, PARTS, 'plugin.json', {
        'hooks.json': hooks, 'sidecars/inbox/sidecar.json': sidecar,
    }, store_code=store_code, runtime=runtime)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--store-code', help='shared core directory (keeps the installed value if omitted)')
    parser.add_argument('--runtime', help='inbox directory (keeps the installed value if omitted)')
    parser.add_argument('--dest', default='~/.gemini/config/plugins/agent-inbox')
    opts = parser.parse_args()
    try:
        dest = install(opts.store_code, opts.runtime, opts.dest)
    except (Skip, Failed, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print('Installed to %s. In Antigravity, turn on the Agent Msg Inbox plugin and its sidecar.\n'
          'Automatic delivery is off until you turn it on for a conversation, in its Agent Msg Inbox panel or with: connector.py auto <session>' % dest)


if __name__ == '__main__':
    main()
