#!/usr/bin/env python3
"""Add the built Agent Msg Delivery side panel to OpenCode Desktop's global plugins."""
import argparse
import fnmatch
import json
import os
from pathlib import Path
import sys
import tempfile

from install import CORE, SERVER, Store, Refused, StoreError, default_runtime, read_config, decode_config

PLUGIN = Path(__file__).resolve().parent / 'gui'


def configure(path, runtime=None, mailbox='opencode', *, apply=False):
    path = Path(path).expanduser().absolute()
    raw, mode = read_config(path)
    data = decode_config(raw)
    runtime = Path(runtime or default_runtime()).expanduser().resolve()
    if not (runtime/'state.json').is_file() or not (runtime/'.store.lock').is_file():
        raise ValueError('existing Agent Msg Delivery inbox required')
    store = Store(runtime)
    mid = store.find(mailbox)
    if not mid:
        raise ValueError('configure the OpenCode mailbox first')
    store.pull_waiting(mid, 'opencode')
    if not (PLUGIN/'dist/gui-experimental.cjs').is_file():
        raise ValueError('build the GUI plugin first: npm run build --prefix hosts/opencode/gui')
    entry = {'package': str(PLUGIN), 'options': {'python': sys.executable, 'server': str(SERVER),
              'storeCode': str(CORE), 'runtime': str(runtime), 'mailboxId': mid}}
    plugins = data.setdefault('plugins', [])
    if not isinstance(plugins, list):
        raise ValueError('OpenCode plugins must be an array')
    existing = [p for p in plugins if p == str(PLUGIN) or isinstance(p, dict) and p.get('package') == str(PLUGIN)]
    if existing:
        if existing != [entry]:
            raise ValueError('plugin already has different options; review before updating')
        return entry
    if any(isinstance(p, str) and p.startswith('-') and fnmatch.fnmatchcase('agent-msg-opencode-inbox', p[1:]) for p in plugins):
        raise ValueError('plugin is explicitly disabled; do not re-enable automatically')
    if apply:
        plugins.append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.agent-msg-delivery-gui-', delete=False) as f:
            stage = Path(f.name)
        try:
            stage.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            stage.chmod(mode & 0o600)
            if read_config(path)[0] != raw:
                raise ValueError('OpenCode config changed during preparation')
            if raw is None:
                os.link(stage, path)
            else:
                os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--name', default='opencode')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'opencode'
    if args.config:
        path = args.config
    else:
        candidates = [p for p in (base/'opencode.json', base/'opencode.jsonc') if p.exists()]
        if len(candidates)>1:
            parser.error('multiple global configs exist; choose --config')
        path = candidates[0] if candidates else base/'opencode.json'
    try:
        configure(path, args.runtime, args.name, apply=args.apply)
    except (ValueError, OSError, Refused, StoreError) as error:
        parser.exit(1, 'Agent Msg Delivery: '+str(error)+'\n')
    print(('Configured' if args.apply else 'Preview only:')+' Agent Msg Delivery native side panel in '+str(path))
    print('OpenCode Desktop: Settings → Extensions → Plugins; then use the Inbox tab or Open Agent Msg Inbox command.')


if __name__ == '__main__':
    from cli_encoding import utf8_stdio
    utf8_stdio()
    main()
