#!/usr/bin/env python3
"""Print the official Doubao Work STDIO connector fields for an existing inbox."""
import argparse
import json
import shlex
import subprocess
import sys
import os
import tempfile
from pathlib import Path

from inbox import HOST, Store, Refused, StoreError, default_runtime, mailbox_id, mailbox_name

ROOT = Path(__file__).resolve().parents[2]


def fields(runtime, name):
    path = Path(runtime).expanduser().resolve()
    if not (path / 'state.json').is_file() or not (path / '.store.lock').is_file():
        raise ValueError('The local inbox is not configured. Run inbox.py register first.')
    mailbox = mailbox_id(name)
    Store(path).pull_waiting(mailbox, HOST)
    args = [str(ROOT / 'hosts/pull_mcp/server.py'), '--host', HOST, '--store-code', str(ROOT / 'core'),
            '--runtime', str(path), '--mailbox-id', mailbox]
    return {'name': 'Agent Msg Inbox', 'type': 'stdio', 'command': sys.executable, 'args': args, 'env': {}}


def make_launcher(config, output, *, platform=sys.platform):
    if platform == 'win32':
        raise ValueError('--launcher requires a POSIX shell; on Windows use --json and configure the STDIO command and argument array directly')
    output = Path(output).expanduser().absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    command = shlex.join([config['command'], *config['args']])
    source = f'#!/bin/sh\n# Generated Agent Msg Delivery Doubao Work launcher\nexec {command}\n'
    if output.exists() or output.is_symlink():
        if output.is_symlink() or not output.is_file() or output.read_text(encoding='utf-8') != source:
            raise ValueError('launcher destination already exists with different contents')
        if not os.access(output, os.X_OK):
            raise ValueError('existing launcher is not executable; choose another destination')
        return output
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent,
                                     prefix='.doubao-launcher-', delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(source)
            f.flush()
            os.fsync(f.fileno())
            temp.chmod(0o700)
            os.link(temp, output)  # Publish without overwriting an existing file.
        finally:
            temp.unlink()
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', default=default_runtime())
    parser.add_argument('--mailbox', default=HOST, type=mailbox_name)
    parser.add_argument('--json', action='store_true', help='emit an argument array rather than the UI text fields')
    parser.add_argument('--launcher', type=Path, help='POSIX only: write an executable wrapper; no arguments needed in Doubao')
    opts = parser.parse_args(argv)
    try:
        config = fields(opts.runtime, opts.mailbox)
        if opts.launcher is not None:
            config['command'] = str(make_launcher(config, opts.launcher))
            config['args'] = []
    except (ValueError, OSError, Refused, StoreError) as error:
        parser.exit(1, f'Agent Msg Delivery: {error}\n')
    if opts.json:
        print(json.dumps(config, ensure_ascii=False, indent=2))
    else:
        print('服务器名称：' + config['name'])
        print('传输类型：STDIO')
        print('运行命令：' + config['command'])
        args_text = subprocess.list2cmdline(config['args']) if sys.platform == 'win32' else shlex.join(config['args'])
        print('参数：' + (args_text or '留空'))
        print('环境变量：留空')
    return 0


if __name__ == '__main__':
    # Windows redirects stdout through the active code page by default. Keep
    # config JSON and the Chinese form labels usable in pipes and files.
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
