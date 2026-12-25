#!/usr/bin/env python3
"""Configure the local WorkBuddy pull-only Agent Msg Delivery MCP (no app restart)."""
import argparse
import importlib.util
import json
import os
import stat
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1] / 'core'
KEY = 'agent-msg-inbox'


def decode_config(raw):
    if raw is None:
        return {}
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate key in WorkBuddy config')
            result[key] = value
        return result
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (UnicodeError, ValueError):
        raise ValueError('WorkBuddy MCP config is not unambiguous UTF-8 JSON; no changes made') from None
    if not isinstance(data, dict) or not isinstance(data.get('mcpServers', {}), dict):
        raise ValueError('WorkBuddy MCP config must contain an mcpServers object')
    return data


def read_config(path):
    if path.is_symlink():
        raise ValueError('WorkBuddy MCP config is a symlink; configure it through WorkBuddy instead')
    try:
        st = path.stat()
    except FileNotFoundError:
        return None, 0o600
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError('WorkBuddy MCP config is not a standalone regular file')
    return path.read_bytes(), stat.S_IMODE(st.st_mode)


def write_config(path, original, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.agent-msg-delivery-mcp-', delete=False) as f:
        temp = Path(f.name)
    try:
        with temp.open('w', encoding='utf-8') as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
            f.flush()
            os.fsync(f.fileno())
        temp.chmod(mode & 0o600)
        if read_config(path)[0] != original:
            raise ValueError('WorkBuddy MCP config changed concurrently; rerun installation')
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def user_profile(home, requested=None):
    if requested:
        return home / ('.' + requested)
    active = [profile for profile in (home / '.workbuddy', home / '.workbuddy-ai')
              if (profile / 'mcp-tool-list.json').is_file()]
    if len(active) > 1:
        raise ValueError('two WorkBuddy profiles have a tool registry; choose --profile explicitly')
    return active[0] if active else home / '.workbuddy'


def install(config, runtime=None, name='workbuddy', *, store_code=CORE, reuse_from=None):
    config = Path(config).expanduser().absolute()
    if any(p.is_symlink() for p in (config, config.parent)):
        raise ValueError('WorkBuddy MCP config or its directory is a symlink')
    code = Path(store_code).resolve()
    spec = importlib.util.spec_from_file_location('agent_msg_store', code / 'inbox_store.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    runtime = Path(runtime or module.default_runtime()).expanduser().resolve()
    server = HERE / 'server.py'
    if not server.is_file():
        raise ValueError('the local Agent Msg Delivery server is missing')
    saved, mode = read_config(config)
    data = decode_config(saved)
    entries = data.setdefault('mcpServers', {})
    prefix = [str(server), '--store-code', str(code), '--runtime', str(runtime), '--mailbox-id']
    existing = KEY in entries
    entry = entries.get(KEY)
    if not existing and reuse_from is not None:
        source = Path(reuse_from).expanduser().absolute()
        if source.parent.is_symlink():
            raise ValueError('cannot reuse a symlinked WorkBuddy profile')
        entry = decode_config(read_config(source)[0]).get('mcpServers', {}).get(KEY)
        if entry is None:
            raise ValueError('no existing Agent Msg Delivery entry in the reuse source')
    if existing or entry is not None:
        # Never replace an unrelated server or silently switch the configured runtime.
        args = entry.get('args') if isinstance(entry, dict) else None
        if not isinstance(args, list) or len(args) != len(prefix) + 1 or args[:-1] != prefix:
            raise ValueError('Agent Msg Delivery key is already in use with another command or inbox')
        if entry.get('command') != sys.executable:
            raise ValueError('the configured Agent Msg Delivery Python differs; review it in WorkBuddy')
        mailbox = args[-1]
        if not existing:
            entries[KEY] = {'command': sys.executable, 'args': [*prefix, mailbox]}
    else:
        mailbox = 'pull-workbuddy-' + uuid.uuid5(uuid.NAMESPACE_URL, 'agentconnect:workbuddy:%s:%s' % (config.resolve(), name)).hex
        entries[KEY] = {'command': sys.executable, 'args': [*prefix, mailbox]}
    config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        module.Store(runtime).register_pull(name, 'workbuddy', mailbox)
    except module.Refused as error:
        raise ValueError(str(error)) from None
    if KEY not in decode_config(saved).get('mcpServers', {}):
        write_config(config, saved, data, mode)
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mutually_exclusive = parser.add_mutually_exclusive_group(required=True)
    mutually_exclusive.add_argument('--user', action='store_true', help='configure local WorkBuddy for all projects')
    mutually_exclusive.add_argument('--project', type=Path, help='configure only this WorkBuddy project directory')
    parser.add_argument('--profile', choices=('workbuddy', 'workbuddy-ai'), help='explicit user-level profile directory')
    parser.add_argument('--reuse-from', type=Path, help='reuse only the existing Agent Msg Delivery mailbox from this MCP config')
    parser.add_argument('--runtime', type=Path, help='existing Agent Msg Delivery inbox (defaults to the recorded inbox path)')
    parser.add_argument('--name', default='workbuddy', help='dedicated local mailbox address')
    opts = parser.parse_args(argv)
    if opts.project is not None and not opts.project.is_dir():
        parser.error('--project must be an existing directory')
    if opts.profile and not opts.user:
        parser.error('--profile requires --user')
    try:
        directory = user_profile(Path.home(), opts.profile) if opts.user else opts.project.resolve() / '.workbuddy'
        config = install(directory / 'mcp.json', opts.runtime, opts.name, reuse_from=opts.reuse_from)
    except (ValueError, OSError) as error:
        parser.exit(1, 'Agent Msg Delivery: %s\n' % error)
    print('Configured %s in %s. Local mailbox: %s.' % (KEY, config, opts.name))
    print('Use WorkBuddy Local mode. Reload MCP servers or reopen WorkBuddy to load it.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
