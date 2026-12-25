#!/usr/bin/env python3
"""Install the Agent Msg Inbox plugin for Codex Desktop.

    python3 hosts/codex/install.py            # stage only: prints the two codex commands to run
    python3 hosts/codex/install.py --register # stage, then run them

Staging copies this marketplace to ~/.agent-msg-delivery/codex-marketplace, puts the core files (inbox_store.py,
notify.py, relay_client.py) next to the plugin's server, and writes the plugin's .mcp.json with this Python and the inbox folder.
Registering runs Codex's own commands:

    codex plugin marketplace add ~/.agent-msg-delivery/codex-marketplace
    codex plugin add agent-inbox@agent-msg-delivery

Run core/install.py first. Restart Codex afterwards.
"""
import argparse
from contextlib import ExitStack
import os
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent.parent / 'core'


ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from update import (Failed, Skip, TreeUpdate, check_targets, check_version, codex_cli, default_runtime,
                    manifest, plan_codex, product_home, put_install_json, read_json, reject_tree_overlap,
                    sources, stage_assets)  # noqa: E402


def prepare(txn, home, runtime=None):
    source = HERE / 'plugins' / 'agent-inbox'
    prefix = Path('plugins/agent-inbox')
    catalog_path = Path('.agents/plugins/marketplace.json')
    package_path = prefix / '.codex-plugin/plugin.json'
    cfg_path = prefix / '.mcp.json'
    source_manifest = manifest(source / '.codex-plugin/plugin.json', 'agent-inbox', True)
    if txn.existed and any(txn.staged.iterdir()):
        check_targets(txn.staged, [(None, x) for x in (catalog_path, package_path, cfg_path)])
        catalog = manifest(txn.staged / catalog_path, 'agent-msg-delivery')
        if not any(isinstance(x, dict) and x.get('name') == 'agent-inbox' and
                   x.get('source') == {'source': 'local', 'path': './plugins/agent-inbox'}
                   for x in catalog.get('plugins', ())):
            raise Skip('Unrecognized Codex marketplace; inspect its registration before updating.')
        installed = manifest(txn.staged / package_path, 'agent-inbox', True)
        check_version(installed['version'], source_manifest['version'])
        if installed.get('mcpServers') != './.mcp.json':
            raise Skip('Custom Codex MCP declaration: update it manually.')
        cfg = read_json(txn.staged / cfg_path)
        try:
            env = cfg['mcpServers']['inbox_probe']['env']
        except (TypeError, KeyError):
            raise Skip('Unrecognized existing Codex MCP configuration.') from None
        if not isinstance(env, dict):
            raise Skip('Unrecognized existing Codex MCP environment.')
        selected = env.get('AGENT_INBOX_RUNTIME') or env.get('POC_RUNTIME_DIR')
        if not selected and runtime is None:
            raise Skip('Existing Codex inbox location is implicit; use --runtime to select the existing inbox explicitly.')
        if runtime is None and not isinstance(selected, str):
            raise Skip('Existing Codex inbox location is not a path.')
        inbox = Path(runtime if runtime is not None else selected).expanduser()
        if runtime is None and not inbox.is_absolute():
            raise Skip('Existing Codex inbox location is relative; review it before restaging.')
        if runtime is not None:
            env['AGENT_INBOX_RUNTIME'] = str(inbox.resolve())
            put_install_json(txn.staged, cfg_path, cfg)
        pkg = dict(installed, version=source_manifest['version'])
        if pkg != installed:
            put_install_json(txn.staged, package_path, pkg)
    else:
        inbox = Path(runtime).expanduser().resolve() if runtime is not None else default_runtime(home)
        stage_assets(txn.staged, sources(HERE, ('.agents',)))
        put_install_json(txn.staged, package_path, source_manifest)
        put_install_json(txn.staged, cfg_path, {'mcpServers': {'inbox_probe': {
            'command': sys.executable, 'args': ['./server.py', '--mcp'], 'cwd': '.',
            'env': {'AGENT_MSG_DELIVERY_HOME': str(home), 'AGENT_INBOX_RUNTIME': str(inbox),
                    **({'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'} if os.name == 'nt' else {})},
            'startup_timeout_sec': 10, 'tool_timeout_sec': 60}}})
    reject_tree_overlap(txn.dest, inbox.resolve())
    assets = sources(source, ('server.py', 'inbox_impl.py', 'panel.html'))
    assets += sources(CORE, ('inbox_store.py', 'notify.py', 'relay_client.py'))
    stage_assets(txn.staged, [(path, prefix / rel) for path, rel in assets])


def stage(home, runtime=None):
    """Stage locally, keeping prior MCP/profile declarations and inbox files unchanged."""
    home = Path(home).expanduser().resolve()
    dest = home / 'codex-marketplace'
    reject_tree_overlap(dest, HERE)
    if dest.is_symlink():
        raise ValueError('staging destination must be a real directory, not a symlink or file')
    with TreeUpdate(dest) as txn:
        prepare(txn, home, runtime)
        txn.publish()
    return dest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--home', default=str(product_home(os.environ, Path.home())))
    parser.add_argument('--runtime', help='explicit inbox path (keep existing when omitted)')
    parser.add_argument('--register', action='store_true', help='run the codex commands too')
    opts = parser.parse_args()
    try:
        home = Path(opts.home).expanduser().resolve()
        dest = home / 'codex-marketplace'
        codex_home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser().resolve()
        managed = codex_home / 'plugins/cache/agent-msg-delivery/agent-inbox'
        try:
            known = 'agent-inbox@agent-msg-delivery' in (codex_home / 'config.toml').read_text(encoding='utf-8', errors='replace')
        except OSError:
            known = False
        # The plugin's files can outlast its entry in config.toml (that file was lost or restored): register it again then.
        if opts.register and managed.exists() and known:
            if opts.runtime is not None:
                raise Skip('Existing Codex registration: use update.py to retain the configured inbox; runtime changes require a manual migration.')
            plan = plan_codex(ROOT, Path.home().resolve(), {**os.environ, 'AGENT_MSG_DELIVERY_HOME': str(home)})
            print(plan.detail if plan.unchanged else plan.apply())
            return 0
        commands = [['codex', 'plugin', 'marketplace', 'add', str(dest)], ['codex', 'plugin', 'add', 'agent-inbox@agent-msg-delivery']]
        if not opts.register:
            print('staged: %s' % stage(home, opts.runtime))
            print('Now run:')
            for cmd in commands:
                print('  ' + (subprocess.list2cmdline(cmd) if os.name == 'nt' else shlex.join(cmd)))
            return 0
        if opts.register and (codex_home / 'plugins/cache/desktop-widget-poc/desktop-inbox-probe').exists():
            raise Skip('Legacy Codex Inbox detected; review its runtime and migrate it explicitly before registering a second plugin.')
        reject_tree_overlap(dest, HERE)
        with ExitStack() as stack:
            txn = stack.enter_context(TreeUpdate(dest))
            prepare(txn, home, opts.runtime)
            version = manifest(txn.staged / 'plugins/agent-inbox/.codex-plugin/plugin.json', 'agent-inbox', True)['version']
            # `codex plugin add` clears everything else beside the version it installs, so the journal goes elsewhere.
            cache = stack.enter_context(TreeUpdate(managed / version, external=True, journal_in=codex_home))
            txn.publish()
            txn.before_cli()
            cache.before_cli()
            for cmd in commands:
                print('$ ' + shlex.join(cmd), flush=True)
                subprocess.run([codex_cli(), *cmd[1:]], check=True, timeout=45)
        print('Done. Restart Codex, then say "open the inbox" in a conversation (or New tab -> More tools -> Agent Msg Inbox).')
        return 0
    except (Skip, Failed, OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
