#!/usr/bin/env python3
"""Install the shared Agent Msg Inbox core into ~/.agent-msg-delivery/core and
creates the shared inbox folder ~/.agent-msg-delivery/inbox. Every host plugin uses these two folders by default.

    python3 core/install.py [--home DIR]

Set AGENT_MSG_DELIVERY_HOME to use another folder than ~/.agent-msg-delivery (the plugins read it too).
Re-run after pulling a new version; the inbox and its messages are kept.
"""
import argparse
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ('inbox_store.py', 'send.py', 'notify.py', 'relay_client.py', 'connector.py', 'autostart.py', 'doctor.py',
         'cli_encoding.py', 'onboarding.py', 'connector_health.py', 'health_watch.py', 'local_forward.py',
         'relay_socket.py', 'watchdog.py', 'codex_headless.py', 'perplexity_cli.py', 'observe.py', 'connect.py', 'spawn.py', 'claude_cli.py')


def install(home):
    home = Path(home).expanduser().resolve()
    core, inbox = home / 'core', home / 'inbox'
    core.mkdir(parents=True, exist_ok=True)
    inbox.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy2(HERE / name, core / name)
    return core, inbox


def main():
    parser = argparse.ArgumentParser()
    from inbox_store import home_dir
    parser.add_argument('--home', default=str(home_dir()))
    opts = parser.parse_args()
    core, inbox = install(opts.home)
    print('core:  %s' % core)
    print('inbox: %s' % inbox)
    print('Send a message:  %s "%s" --list' % ('python' if os.name == 'nt' else 'python3', core / 'send.py'))


if __name__ == '__main__':
    from cli_encoding import utf8_stdio
    utf8_stdio()
    main()
