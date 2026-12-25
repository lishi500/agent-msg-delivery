#!/usr/bin/env python3
"""Plan or add a read-only Agent Msg Delivery MCP server to a local Copilot host."""
import argparse
import importlib.util
import json
import os
import stat
import sys
import tempfile
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CORE = REPO / 'core'
SERVER = REPO / 'hosts' / 'pull_mcp' / 'server.py'
HOST = 'copilot'
KEY = 'agent-msg-inbox'
TOOLS = ['agent_msg_list', 'agent_msg_read', 'agent_msg_open', 'agent_msg_view', 'agent_msg_message',
         'agent_msg_team', 'agent_msg_settings', 'agent_msg_action',
         'agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto']


def destination(workspace, legacy_vscode):
    if workspace is None:
        if legacy_vscode:
            raise ValueError('--legacy-vscode requires --workspace')
        home = Path(os.environ.get('COPILOT_HOME') or Path.home() / '.copilot').expanduser().absolute()
        return home / 'mcp-config.json', 'mcpServers'
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise ValueError('--workspace must name an existing directory')
    if legacy_vscode:
        return root / '.vscode' / 'mcp.json', 'servers'
    return root / '.mcp.json', 'mcpServers'


def read_config(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('refusing a symlink MCP config or config directory')
    try:
        info = path.stat()
    except FileNotFoundError:
        return None, 0o600
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('MCP config must be a standalone regular file')
    return path.read_bytes(), stat.S_IMODE(info.st_mode)


def decode_config(raw, field):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('duplicate key')
        return result

    def invalid_constant(_):
        raise ValueError('non-JSON constant')

    try:
        data = {} if raw is None else json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                                                parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError('existing MCP config is not unambiguous UTF-8 JSON; merge manually') from None
    if not isinstance(data, dict) or not isinstance(data.get(field, {}), dict):
        raise ValueError(f'existing MCP config must contain a {field} object')
    if field not in data and data:
        # Native Copilot also accepts a bare map; adding mcpServers to one can hide its entries.
        raise ValueError(f'existing JSON has no {field} object; merge manually')
    return data


def write_config(path, original, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.agent-msg-delivery-mcp-', delete=False) as staged:
        temp = Path(staged.name)
    try:
        with temp.open('w', encoding='utf-8') as staged:
            staged.write(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
            staged.flush()
            os.fsync(staged.fileno())
        temp.chmod(mode & 0o600)
        if read_config(path)[0] != original:
            raise ValueError('MCP config changed during setup; no existing config was replaced')
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def load_core():
    spec = importlib.util.spec_from_file_location('agent_msg_copilot_store', CORE / 'inbox_store.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def configure(path, field, runtime=None, name=HOST, *, apply=False):
    """Validate and optionally register; preserve all unrelated server entries."""
    core = load_core()
    if not core.NAME_RE.fullmatch(name):
        raise ValueError('mailbox names use 2–32 lowercase letters, digits or dashes')
    if not SERVER.is_file():
        raise ValueError('shared Agent Msg Delivery MCP server is missing')
    path = Path(path).expanduser().absolute()
    runtime = Path(runtime or core.default_runtime()).expanduser().resolve()
    raw, mode = read_config(path)
    data = decode_config(raw, field)
    entries = data.setdefault(field, {})
    mailbox = 'pull-copilot-' + uuid.uuid5(uuid.NAMESPACE_URL, f'agentconnect:copilot:{path.resolve()}:{name}').hex
    entry = {'type': 'stdio', 'command': sys.executable,
             'args': [str(SERVER), '--host', HOST, '--store-code', str(CORE), '--runtime', str(runtime),
                      '--mailbox-id', mailbox]}
    if field == 'mcpServers':
        entry['tools'] = list(TOOLS)
    exists = KEY in entries
    legacy = field == 'mcpServers' and exists and any(entries[KEY] == dict(entry, tools=TOOLS[:n]) for n in (2, 3, 5, 8))
    if exists and not legacy and entries[KEY] != entry:
        raise ValueError(f'{KEY} already has a different configuration; refusing to replace it')
    if apply:
        try:
            core.Store(runtime).register_pull(name, HOST, mailbox)
        except core.Refused as error:
            raise ValueError(str(error)) from None
        if not exists or legacy:
            entries[KEY] = entry
            write_config(path, raw, data, mode)
    return {field: {KEY: entry}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    scopes = parser.add_mutually_exclusive_group(required=True)
    scopes.add_argument('--user', action='store_true', help='use native Copilot global config shared by CLI and VS Code Copilot harness')
    scopes.add_argument('--workspace', type=Path, help='configure a local workspace only')
    parser.add_argument('--legacy-vscode', action='store_true', help='select editor-managed .vscode/mcp.json for an older Local harness')
    parser.add_argument('--name', default=HOST, help='dedicated local Agent Msg Delivery mailbox name (default: copilot)')
    parser.add_argument('--runtime', type=Path, help='existing Agent Msg Delivery inbox (defaults to the recorded path)')
    parser.add_argument('--apply', action='store_true', help='register the mailbox and merge the config; omitted means preview only')
    args = parser.parse_args(argv)
    try:
        path, field = destination(args.workspace, args.legacy_vscode)
        snippet = configure(path, field, args.runtime, args.name, apply=args.apply)
    except (ValueError, OSError) as error:
        parser.exit(1, f'Agent Msg Delivery: {error}\n')
    print(f'{"Configured" if args.apply else "Preview only:"} {KEY} in {path}', file=sys.stderr)
    print(json.dumps(snippet, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
