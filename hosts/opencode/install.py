#!/usr/bin/env python3
"""Configure one project-local OpenCode v2 Agent Msg Delivery pull mailbox."""
import argparse
import json
import os
import stat
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1] / 'core'
SERVER = HERE.parent / 'pull_mcp' / 'server.py'
SERVER_KEY = 'agent-msg-inbox'
HOST = 'opencode'

sys.path.insert(0, str(CORE))
from inbox_store import NAME_RE, Refused, Store, StoreError, default_runtime  # noqa: E402


@dataclass
class Plan:
    path: Path
    original: Optional[bytes]
    mode: int
    config: dict
    runtime: Path
    mailbox: str
    name: str
    new_entry: bool


def config_path(project):
    if not project.is_dir():
        raise ValueError('OpenCode project directory must already exist')
    nested = project / '.opencode'
    if nested.is_symlink():
        raise ValueError('OpenCode project config directory is symlinked; merge manually')
    candidates = [path for folder in (project, nested) for name in ('opencode.json', 'opencode.jsonc')
                  if (path := folder / name).exists() or path.is_symlink()]
    if len(candidates) > 1:
        raise ValueError('multiple OpenCode project configs exist; merge into the intended config manually')
    return candidates[0] if candidates else project / 'opencode.json'


def read_config(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('OpenCode config or its directory is symlinked; merge manually')
    try:
        st = path.stat()
    except FileNotFoundError:
        return None, 0o600
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError('OpenCode config is not a standalone regular file; merge manually')
    return path.read_bytes(), stat.S_IMODE(st.st_mode)


def decode_config(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate config key')
            result[key] = value
        return result

    def invalid_constant(_value):
        raise ValueError('invalid JSON constant')

    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError('config is not unambiguous UTF-8 JSON; merge manually to preserve comments or formatting') from None
    if not isinstance(data, dict):
        raise ValueError('OpenCode config root must be an object')
    return data


def plan(project, runtime=None, name=HOST):
    if not NAME_RE.fullmatch(name):
        raise ValueError('mailbox name must contain 2–32 lowercase letters, digits or dashes')
    project = Path(project).expanduser().resolve()
    path = config_path(project)
    runtime = Path(runtime or default_runtime()).expanduser().resolve()
    if not SERVER.is_file():
        raise ValueError('shared Agent Msg Delivery MCP server is missing')
    original, mode = read_config(path)
    config = decode_config(original)
    mcp = config.setdefault('mcp', {})
    if not isinstance(mcp, dict):
        raise ValueError('OpenCode mcp config must be an object')
    if any(isinstance(value, dict) and value.get('type') in ('local', 'remote') for key, value in mcp.items()
           if key != 'servers'):
        raise ValueError('detected OpenCode v1 MCP layout; migrate to v2 before adding this adapter')
    servers = mcp.setdefault('servers', {})
    if not isinstance(servers, dict):
        raise ValueError('OpenCode v2 mcp.servers must be an object')
    mailbox = 'pull-opencode-' + uuid.uuid5(uuid.NAMESPACE_URL, f'agentconnect:opencode:{project}:{name}').hex
    command = [sys.executable, str(SERVER), '--host', HOST, '--store-code', str(CORE), '--runtime', str(runtime),
               '--mailbox-id', mailbox]
    entry = {'type': 'local', 'command': command, 'protocol': 'legacy', 'codemode': False}
    new_entry = SERVER_KEY not in servers
    if new_entry:
        servers[SERVER_KEY] = entry
    else:
        current = servers[SERVER_KEY]
        if not isinstance(current, dict) or any(current.get(k) != v for k, v in entry.items()):
            raise ValueError('Agent Msg Delivery server key is already in use with a different command, mailbox or protocol')
    return Plan(path, original, mode, config, runtime, mailbox, name, new_entry)


def apply_plan(update):
    if read_config(update.path)[0] != update.original:
        raise ValueError('OpenCode config changed since planning; retry')
    Store(update.runtime).register_pull(update.name, HOST, update.mailbox)
    if not update.new_entry:
        return
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=update.path.parent,
                                     prefix='.agent-msg-delivery-mcp-', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open('w', encoding='utf-8') as stream:
            stream.write(json.dumps(update.config, ensure_ascii=False, indent=2) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(update.mode & 0o600)
        if update.original is None:
            try:
                os.link(temporary, update.path)
            except FileExistsError:
                raise ValueError('OpenCode config appeared concurrently; retry') from None
        else:
            if read_config(update.path)[0] != update.original:
                raise ValueError('OpenCode config changed concurrently; retry')
            os.replace(temporary, update.path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path, help='existing OpenCode project directory')
    parser.add_argument('--runtime', type=Path, help='Agent Msg Delivery inbox (default: recorded inbox location)')
    parser.add_argument('--name', default=HOST, help='dedicated local mailbox address (default: opencode)')
    parser.add_argument('--apply', action='store_true', help='register and write the config; otherwise only show the plan')
    args = parser.parse_args(argv)
    try:
        update = plan(args.project, args.runtime, args.name)
        if args.apply:
            apply_plan(update)
            print(f'Configured {SERVER_KEY} in {update.path}; local mailbox: {update.name}.')
        else:
            print(f'Preview: {SERVER_KEY} in {update.path}; local mailbox: {update.name}. No changes made.')
    except (ValueError, OSError, Refused, StoreError) as error:
        parser.exit(1, f'Agent Msg Delivery: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
