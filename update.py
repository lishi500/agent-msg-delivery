#!/usr/bin/env python3
"""Preview or refresh the Agent Msg Delivery plugins already installed on this machine."""
import argparse
import ast
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent
HOSTS = ('claude', 'codex', 'cursor', 'antigravity', 'dsh', 'copilot', 'opencode', 'doubao-work', 'workbuddy')
PULL_HOSTS = frozenset(('copilot', 'opencode', 'doubao-work', 'workbuddy'))
PLUGIN = 'agent-inbox@agent-msg-delivery'
CLAUDE_MANUAL = 'Review its marketplace and scope with `claude plugin marketplace list` and `claude plugin list`; then use `claude plugin update agent-inbox@agent-msg-delivery --scope <scope>` from the owning project.'
CODEX_MANUAL = 'Review `codex plugin marketplace list` and the plugin state in Codex; use `codex plugin add agent-inbox@agent-msg-delivery` only after checking the staged plugin configuration and enable state.'
DSH_MANUAL = 'Check the Agent Msg Inbox source in DSH Plugins. For an independently maintained local link use `--dsh-profile <profile> --dsh-source <directory>`; this script never removes or reinstalls a bundle.'


class Skip(Exception):
    """The update cannot be proved safe; do not try it."""


class Failed(Exception):
    """An attempted operation failed; tell the user rather than trying another route."""


@dataclass
class Plan:
    host: str
    detail: str
    apply: object = None
    unchanged: bool = False


def read_json(path):
    # Do not echo JSON fragments, even on validation errors. Config files may contain unrelated settings.
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        raise Skip('Cannot read recognized metadata: ' + str(path)) from None


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d+\.\d+\.\d+', value):
        raise Skip('Unrecognized plugin release version; compare versions before updating.')
    return tuple(map(int, value.split('.')))


def check_version(old, new):
    if version_tuple(old) > version_tuple(new):
        raise Skip('Installed release is newer than this checkout; refusing to downgrade.')


def run_json(command, cwd):
    try:
        result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=45)
    except FileNotFoundError:
        raise Skip('%s CLI is not available on PATH.' % command[0]) from None
    except subprocess.TimeoutExpired:
        raise Failed('%s timed out; inspect its plugin state before retrying.' % ' '.join(command)) from None
    except OSError:
        raise Failed('Could not execute %s.' % ' '.join(command)) from None
    if result.returncode:
        # CLI diagnostics can contain unrelated config values; always report the failed command and exit code.
        raise Failed('%s exited %s; inspect that CLI’s diagnostics before retrying.' % (' '.join(command), result.returncode))
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise Failed('%s did not return machine-readable JSON; check the CLI version.' % ' '.join(command)) from None


def product_home(env, home):
    """The folder with the core and the inbox (the rule of core/inbox_store.py home_dir)."""
    chosen = env.get('AGENT_MSG_DELIVERY_HOME')
    if chosen:
        return Path(chosen)
    return home / '.agent-msg-delivery'


def codex_cli():
    """The Codex command. On Windows npm installs codex.cmd, which a bare name does not start."""
    return (os.name == 'nt' and shutil.which('codex')) or 'codex'


def check_not_in_use(path, app):
    """Windows only: a folder that a running program works in cannot be replaced (Codex keeps one inbox process per open
    conversation there). Find out before anything is changed, by renaming the folder and back."""
    if os.name != 'nt' or not path.is_dir():
        return
    probe = path.with_name('.%s.agent-msg-delivery-in-use-check' % path.name)
    try:
        os.rename(path, probe)
    except OSError:
        raise Skip('%s is open and is using the installed plugin. Quit %s completely, then run this again. '
                   'Nothing was changed.' % (app, app)) from None
    for attempt in range(20):       # a virus scanner can hold a file for a moment
        try:
            os.rename(probe, path)
            return
        except OSError as error:
            failure = error
            time.sleep(0.25)
    raise Failed('Could not rename %s back to %s: %s' % (probe, path.name, failure))


def same_path(value, actual):
    if os.name == 'nt' and isinstance(value, str) and value.startswith('\\\\?\\') and value[5:6] == ':':
        value = value[4:]       # Codex reports the extended form of a local path
    return (isinstance(value, str) and Path(value).is_absolute()
            and Path(value).resolve() == actual.resolve())


def directory_is_plain(path):
    return path.is_dir() and path.resolve() == path


def manifest(path, name, required=False):
    value = read_json(path)
    if not isinstance(value, dict) or value.get('name') != name:
        raise Skip('Unexpected plugin identity in ' + str(path))
    if required:
        version_tuple(value.get('version'))
    return value


def sources(root, names):
    """Enumerate only checked-in asset groups, without taking config or runtime files with them."""
    files = []
    for name in names:
        path = root / name
        if path.is_symlink() or not path.exists():
            raise Skip('Missing or linked source asset: ' + name)
        selected = sorted(path.rglob('*')) if path.is_dir() else [path]
        for item in selected:
            if '__pycache__' in item.relative_to(root).parts or item.suffix == '.pyc':
                continue
            if item.is_symlink():
                raise Skip('Unexpected linked source asset: ' + str(item.relative_to(root)))
            if item.is_file():
                files.append((item, item.relative_to(root)))
            elif not item.is_dir():
                raise Skip('Unexpected non-file source asset: ' + str(item.relative_to(root)))
    return files


def check_targets(dest, assets):
    if not directory_is_plain(dest):
        raise Skip('The installed directory is missing or linked unexpectedly.')
    for _, rel in assets:
        path = dest / rel
        if path.resolve() != path or any(p.is_symlink() for p in (path, *path.parents)):
            raise Skip('Plugin asset is a symlink or escapes its install directory: ' + str(rel))
        if path.exists() and not path.is_file():
            raise Skip('Plugin asset is not a regular file: ' + str(rel))
        if path.is_file() and path.stat().st_nlink != 1:
            raise Skip('Plugin asset is unexpectedly hard-linked: ' + str(rel))


def changed(dest, assets):
    return [(src, rel) for src, rel in assets
            if not (dest / rel).is_file() or src.read_bytes() != (dest / rel).read_bytes()]


class TreeUpdate:
    """Stage a complete tree on its filesystem; retain a journal during the two renames.

    On exceptions restore our tree before reporting failure. A process crash can
    interrupt either rename; the sibling journal and backup then block upgrades
    until the operator inspects them. Never try to undo a host CLI's registry writes.
    """
    def __init__(self, dest, *, external=False, journal_in=None):
        """`journal_in`: another folder on the same drive for the journal, when the host clears the one beside `dest`."""
        self.dest = Path(os.path.abspath(dest))
        self.beside = self.dest.with_name(f'.{self.dest.name}.agent-msg-delivery-update')
        self.journal = self.beside if journal_in is None else Path(os.path.abspath(journal_in)) / (
            '.%s-%s.agent-msg-delivery-update' % (self.dest.parent.name, self.dest.name))
        self.home = self.journal.parent
        self.staged = self.journal / 'staged'
        self.previous = self.journal / 'previous'
        self.external = external
        self.existed = self.dest.exists()
        self.published = False
        self.cli_called = False

    def note(self, phase):
        data = dict(destination=str(self.dest), existed=self.existed, external=self.external,
                    cliMayHaveChangedInventory=self.cli_called, phase=phase)
        tmp = self.journal / 'status.tmp'
        with tmp.open('w', encoding='utf-8') as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, self.journal / 'status.json')

    def clean(self):
        if self.journal.resolve() != self.journal or self.journal.parent != self.home:
            raise Failed('Unsafe update journal path; inspect it manually.')
        shutil.rmtree(self.journal)

    def __enter__(self):
        if self.dest.is_symlink() or self.dest.resolve() != self.dest or (self.existed and not self.dest.is_dir()):
            raise Skip('Plugin destination is not a plain directory: ' + str(self.dest))
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        if self.beside != self.journal and self.beside.exists():
            raise Skip('An earlier update needs recovery; see ' + str(self.beside))
        try:
            self.journal.mkdir(mode=0o700)
        except FileExistsError:
            raise Skip('An update is running or needs recovery; see ' + str(self.journal)) from None
        try:
            self.note('preparing')
            if self.external:
                if self.existed:
                    shutil.copytree(self.dest, self.previous, symlinks=True)
            elif self.existed:
                shutil.copytree(self.dest, self.staged, symlinks=True)
            else:
                self.staged.mkdir()
            self.note('prepared')
        except BaseException:
            self.clean()  # no destination change has taken place yet
            raise
        return self

    def publish(self):
        if self.external or self.published:
            raise Failed('Invalid update transaction state.')
        self.note('publishing')
        if self.existed:
            os.replace(self.dest, self.previous)
        try:
            os.replace(self.staged, self.dest)
        except BaseException:
            if self.previous.is_dir() and not self.dest.exists():
                os.replace(self.previous, self.dest)
            raise
        self.published = True
        self.note('published')

    def before_cli(self):
        self.cli_called = True
        self.note('host-cli-running')

    def __exit__(self, kind, error, traceback):
        if error is None:
            self.note('committed')
            self.clean()
            return False
        try:
            self.note('rolling-back')
            if self.published or (self.external and self.cli_called):
                if self.dest.exists() or self.dest.is_symlink():
                    if not directory_is_plain(self.dest):
                        raise Failed('Host left an unexpected destination.')
                    os.replace(self.dest, self.journal / 'failed')
                if self.existed:
                    os.replace(self.previous, self.dest)
            elif self.previous.exists() and not self.external:
                if self.dest.exists():
                    raise Failed('Plugin destination changed during replacement.')
                os.replace(self.previous, self.dest)
        except (OSError, Failed) as rollback_error:
            raise Failed(f'Plugin rollback incomplete; see {self.journal}. {rollback_error}') from None
        if self.cli_called:
            # The CLI is the owner of registration. Keep evidence to prevent a
            # silent retry if it partially changed inventory before failing.
            self.note('files-restored-check-cli-inventory')
        else:
            self.clean()
        if self.cli_called and isinstance(error, Exception):
            raise Failed(f'{error} Plugin files restored; inspect host inventory and {self.journal} before retrying.') from None
        return False


def stage_assets(dest, assets):
    check_targets(dest, assets)
    for src, rel in changed(dest, assets):
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(out.stat().st_mode if out.exists() else src.stat().st_mode)
        shutil.copyfile(src, out)
        out.chmod(mode)


def copy_assets(dest, assets):
    check_targets(dest, assets)
    with TreeUpdate(dest) as txn:
        stage_assets(txn.staged, assets)
        txn.publish()


def default_runtime(home, env=None):
    """Same preference as the connector, without importing any installed code."""
    env = os.environ if env is None else env
    chosen = env.get('AGENT_INBOX_RUNTIME') or env.get('POC_RUNTIME_DIR')
    if not chosen:
        try:
            chosen = (home / 'inbox-location').read_text(encoding='utf-8').strip()
        except FileNotFoundError:
            pass
    return Path(chosen or home / 'inbox').expanduser().resolve()


def check_shared_core(path):
    """Requiring known definitions/signatures catches stale cores without importing them."""
    def parse(filename):
        source = path / filename
        if not source.is_file() or source.stat().st_size > 2_000_000:
            raise ValueError(filename)
        return ast.parse(source.read_text(encoding='utf-8')).body

    def require_methods(body, name, required):
        classes = [n for n in body if isinstance(n, ast.ClassDef) and n.name == name]
        if len(classes) != 1:
            raise ValueError(name)
        allowed = {node.name: {arg.arg for arg in node.args.args + node.args.kwonlyargs}
                   for node in classes[0].body if isinstance(node, ast.FunctionDef)}
        if any(method not in allowed or not set(args) <= allowed[method] for method, args in required.items()):
            raise ValueError(name)

    try:
        store = parse('inbox_store.py')
        require_methods(store, 'Store', {'snapshot': ('host',), 'overview': (), 'set_spaces': (),
                                         'set_profile': ('summary', 'shared', 'space', 'by'), 'spaces': (),
                                         'set_front_desk': ('space', 'default'), 'published': ('space',),
                                         'reserve': ('epoch',), 'finish': ('thread_id', 'reason'),
                                         'resume_reservation': ('thread_id', 'now'), 'snapshot_auto': (),
                                         'rename': (), 'approve': (), 'restore': (), 'dismiss': (),
                                         'read_attachment': ('limit',), 'enable_auto': (), 'disable_auto': ()})
        symbols = {target.id for node in store if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
        symbols.update(node.name for node in store if isinstance(node, (ast.ClassDef, ast.FunctionDef)))
        if not {'PUBLISH_FRESH', 'StoreError', 'Refused', 'delivery_text'} <= symbols:
            raise ValueError('inbox_store.py')
        relay = parse('relay_client.py')
        if not any(isinstance(n, ast.FunctionDef) and n.name == 'load_spaces' and
                   'migrate' in {a.arg for a in n.args.args + n.args.kwonlyargs} for n in relay):
            raise ValueError('load_spaces')
        require_methods(relay, 'RelayClient', {'for_space': ('timeout',), 'from_config': ('space',),
                                               'me': (), 'directory': (), 'put_sessions': (), 'set_display_name': ()})
    except (OSError, ValueError, SyntaxError, UnicodeError):
        raise Skip('Configured shared core is incompatible or not recognized; upgrade that core explicitly before updating.') from None


def reject_tree_overlap(dest, *paths):
    dest = dest.resolve()
    if any(p.resolve().is_relative_to(dest) or dest.is_relative_to(p.resolve()) for p in paths):
        raise Skip('Plugin directory overlaps the checkout, inbox, or core; refusing to copy it.')


def put_install_json(folder, relative, value):
    path = folder / relative
    check_targets(folder, [(None, Path(relative))])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def install_copied(source, destination, names, identity, declarations, *, store_code=None, runtime=None, home=None):
    """Stage a local Cursor/Antigravity install; retain all existing declarations by default."""
    home = Path(home or product_home(os.environ, Path.home())).expanduser().resolve()
    dest_arg = Path(destination).expanduser()
    if dest_arg.is_symlink():
        raise Skip('Plugin destination is a symlink; inspect it before updating.')
    dest = dest_arg.parent.resolve() / dest_arg.name
    config_path = dest / 'config.json'
    source_manifest = manifest(source / identity, 'agent-inbox')
    previous = {}
    existing = dest.exists() and any(dest.iterdir()) if directory_is_plain(dest) else False
    if existing:
        check_targets(dest, [(None, Path(x)) for x in (identity, 'config.json', *declarations)])
        installed = manifest(dest / identity, 'agent-inbox')
        if identity == 'plugin.json' and installed.get('author') != 'Agent Msg Delivery':
            raise Skip('Destination is not a recognized Agent Msg Delivery installation.')
        if 'version' in installed and 'version' in source_manifest:
            check_version(installed['version'], source_manifest['version'])
        previous = read_json(config_path)
        if not isinstance(previous, dict) or not all(isinstance(previous.get(k), str) and Path(previous[k]).is_absolute()
                                                     for k in ('storeCode', 'runtime')):
            raise Skip('Existing config is not recognized; inspect it before updating.')
    core_path = Path(store_code or previous.get('storeCode') or home / 'core').expanduser().resolve()
    inbox_path = (Path(runtime or previous['runtime']).expanduser().resolve()
                  if runtime or 'runtime' in previous else default_runtime(home))
    reject_tree_overlap(dest, source, core_path, inbox_path)
    check_shared_core(core_path)
    assets = sources(source, names)
    check_not_in_use(dest, 'Cursor' if identity == '.cursor-plugin/plugin.json' else 'Antigravity')
    with TreeUpdate(dest) as txn:
        stage_assets(txn.staged, assets)
        if not existing:
            put_install_json(txn.staged, identity, source_manifest)
        elif identity == '.cursor-plugin/plugin.json' and installed != {**source_manifest, 'version': installed.get('version')}:
            # Preserve all non-version manifest settings from the host owner.
            if installed.get('version') != source_manifest.get('version'):
                raise Skip('Custom Cursor manifest requires a manual update; no declarations were changed.')
        elif identity == '.cursor-plugin/plugin.json' and installed.get('version') != source_manifest.get('version'):
            put_install_json(txn.staged, identity, {**installed, 'version': source_manifest['version']})
        for location, make_value in declarations.items():
            if not (txn.staged / location).exists():
                put_install_json(txn.staged, location, make_value(dest))
        if not existing or store_code is not None or runtime is not None:
            new_config = dict(previous)
            if not existing or store_code is not None:
                new_config['storeCode'] = str(core_path)
            if not existing or runtime is not None:
                new_config['runtime'] = str(inbox_path)
            put_install_json(txn.staged, 'config.json', new_config)
        txn.publish()
    return dest


def plan_copy(host, root, home):
    if host == 'cursor':
        dest = home / '.cursor/plugins/local/agent-inbox'
        identity = '.cursor-plugin/plugin.json'
        names = ('bin', 'commands', 'panel.html', 'README.md', 'LICENSE')
        required = ('hooks/hooks.json', 'mcp.json', 'bin/server.py', 'bin/cursor_inbox.py')
        reload = 'Quit Cursor completely and open it again.'
        try:
            hooked = 'agent-inbox' in (home / '.cursor/hooks.json').read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            hooked = False
        if not hooked:
            reload += ' For the new Agents Window also run hosts/cursor/install.py once: it adds the hooks to ~/.cursor/hooks.json.'
        author_needed = False
    else:
        dest = home / '.gemini/config/plugins/agent-inbox'
        identity = 'plugin.json'
        names = ('bin', 'rules', 'panel.html', 'README.md', 'LICENSE')
        required = ('hooks.json', 'sidecars/inbox/sidecar.json', 'bin/server.py', 'bin/ag_inbox.py')
        reload = 'Restart Antigravity so the sidecar reloads.'
        author_needed = True
    if not dest.exists() and not dest.is_symlink():
        raise Skip('Agent Msg Delivery is not installed in the standard local plugin directory.')
    if not directory_is_plain(dest):
        raise Skip('Nonstandard local plugin directory; inspect it before running the host installer.')
    installed = manifest(dest / identity, 'agent-inbox')
    if author_needed and installed.get('author') != 'Agent Msg Delivery':
        raise Skip('This plugin does not identify Agent Msg Delivery as its author.')
    source = root / 'hosts' / host
    source_metadata = manifest(source / identity, 'agent-inbox')
    # Do not replace custom MCP, hook or sidecar declarations, nor regenerate configuration.
    if not all((dest / x).is_file() and (dest / x).resolve() == dest / x for x in (identity, 'config.json', *required)):
        raise Skip('Unrecognized local Agent Msg Delivery layout; inspect its plugin files first.')
    if host == 'cursor':
        if any(installed.get(k) != source_metadata.get(k) for k in ('mcpServers', 'hooks', 'commands')):
            raise Skip('Custom Cursor registration; review it before using the host installer.')
        check_version(installed.get('version'), source_metadata.get('version'))
        # Keep any local manifest customization; only change the version if the rest is the known stock layout.
        def stock(data):  # the title was "Agent Inbox" up to 0.4.0
            title = data.get('displayName')
            return dict(data, version=None, displayName='Agent Msg Inbox' if title == 'Agent Inbox' else title)
        if stock(installed) == stock(source_metadata):
            names = (*names, identity)
        elif installed.get('version') != source_metadata.get('version'):
            raise Skip('Custom Cursor plugin manifest; review it before using the host installer.')
    config = read_json(dest / 'config.json')
    if not isinstance(config, dict) or not all(isinstance(config.get(k), str) and Path(config[k]).is_absolute() for k in ('runtime', 'storeCode')):
        raise Skip('Unrecognized runtime/storeCode; inspect the installed config before using the host installer.')
    config_path = dest / 'config.json'
    config_bytes = config_path.read_bytes()
    check_shared_core(Path(config['storeCode']))
    reject_tree_overlap(dest, Path(config['storeCode']), Path(config['runtime']))
    assets = sources(source, names)
    check_targets(dest, assets)
    # Antigravity shows the panel's title from here. Only the former stock title is changed.
    sidecar = Path('sidecars/inbox/sidecar.json')
    titled = (dest / sidecar).read_bytes() if host == 'antigravity' else b''
    retitled = titled.replace(b'"Agent Inbox"', b'"Agent Msg Inbox"')
    if not changed(dest, assets) and retitled == titled:
        return Plan(host, 'Installed assets already match this checkout.', unchanged=True)

    def perform():
        if config_path.resolve() != config_path or config_path.read_bytes() != config_bytes:
            raise Failed('Plugin config changed while planning the update; rerun the preview.')
        check_shared_core(Path(config['storeCode']))
        check_not_in_use(dest, host.capitalize())
        with TreeUpdate(dest) as txn:
            if (txn.staged / 'config.json').read_bytes() != config_bytes:
                raise Failed('Plugin config changed during staging; rerun the preview.')
            stage_assets(txn.staged, assets)
            if retitled != titled:
                if (txn.staged / sidecar).read_bytes() != titled:
                    raise Failed('The sidecar file changed while planning the update; rerun the preview.')
                (txn.staged / sidecar).write_bytes(retitled)
            txn.publish()
        return reload

    return Plan(host, 'Refresh plugin assets in place without changing runtime, storeCode, hooks, or enable settings. ' + reload, perform)


def plan_claude(root, home, mirror=None):
    cli = ('claude', 'plugin')
    source = root / 'hosts/claude-code/agent-inbox'
    explicit = Path(mirror).expanduser().resolve() if mirror else None
    plugin_root = explicit or source
    market = plugin_root.parent
    # Run from the user's home rather than walking other projects for scope overrides.
    items = run_json((*cli, 'list', '--json'), home)
    if not isinstance(items, list) or any(not isinstance(row, dict) for row in items):
        raise Skip('Unrecognized Claude plugin inventory. ' + CLAUDE_MANUAL)
    if explicit:
        if plugin_root.name != 'agent-inbox' or not directory_is_plain(plugin_root):
            raise Skip('--claude-source must be the installed local agent-inbox directory. ' + CLAUDE_MANUAL)
        found = [r for r in items if re.fullmatch(r'agent-inbox@agent-msg-delivery(?:-[A-Za-z0-9-]+)?', str(r.get('id', '')))
                 and same_path(r.get('readFromFolder'), plugin_root)]
    else:
        found = [r for r in items if r.get('id') == PLUGIN]
    if not found:
        if any(str(r.get('id', '')).split('@')[0] == 'agent-inbox' for r in items):
            raise Skip('Agent Msg Inbox is installed under another Claude marketplace or source. For a verified local mirror, pass --claude-source <agent-inbox-directory>. ' + CLAUDE_MANUAL)
        raise Skip('Agent Msg Delivery is not installed in the current Claude configuration.')
    if len(found) != 1 or found[0].get('scope') != 'user' or not isinstance(found[0].get('enabled'), bool):
        raise Skip('Ambiguous, non-user or unmanaged Claude scope. ' + CLAUDE_MANUAL)
    installed = found[0]
    plugin_id = installed['id']
    marketplace = plugin_id.partition('@')[2]
    markets = run_json((*cli, 'marketplace', 'list', '--json'), home)
    if not isinstance(markets, list) or any(not isinstance(r, dict) for r in markets):
        raise Skip('Unrecognized Claude marketplace inventory. ' + CLAUDE_MANUAL)
    matches = [r for r in markets if r.get('name') == marketplace]
    if (len(matches) != 1 or matches[0].get('source') != 'directory'
            or not same_path(matches[0].get('path'), market) or not same_path(matches[0].get('installLocation'), market)):
        raise Skip('Claude marketplace does not point to the expected local source. ' + CLAUDE_MANUAL)
    catalog_path = market / '.claude-plugin/marketplace.json'
    if catalog_path.resolve() != catalog_path:
        raise Skip('The Claude marketplace manifest is linked; review it manually. ' + CLAUDE_MANUAL)
    listing = manifest(catalog_path, marketplace)
    entries = listing.get('plugins')
    if not (isinstance(entries, list) and len(entries) == 1 and isinstance(entries[0], dict)
            and entries[0].get('name') == 'agent-inbox' and entries[0].get('source') == './agent-inbox'
            and not set(entries[0]) - {'name', 'description', 'source'}):
        raise Skip('Unexpected Claude marketplace registration. ' + CLAUDE_MANUAL)
    src_manifest_path = Path('.claude-plugin/plugin.json')
    src_manifest = manifest(source / src_manifest_path, 'agent-inbox', True)
    new = src_manifest['version']
    old = installed.get('version')
    check_version(old, new)
    assets = []
    local_compat = []
    if plugin_root != source:
        if listing.get('owner') != {'name': 'Agent Msg Delivery'} or plugin_root.is_relative_to(root) or root.is_relative_to(plugin_root):
            raise Skip('Unexpected Claude mirror owner or path; refusing to overwrite it. ' + CLAUDE_MANUAL)
        installed_manifest = manifest(plugin_root / src_manifest_path, 'agent-inbox', True)
        if ({k: v for k, v in installed_manifest.items() if k != 'version'} != {k: v for k, v in src_manifest.items() if k != 'version'}
                or installed_manifest['version'] != installed.get('folderVersion') or installed_manifest['version'] not in (old, new)):
            raise Skip('Claude mirror declares different plugin metadata; review it manually. ' + CLAUDE_MANUAL)
        hooks_path = Path('hooks/hooks.json')
        if (plugin_root / hooks_path).resolve() != plugin_root / hooks_path or read_json(plugin_root / hooks_path) != read_json(source / hooks_path):
            raise Skip('Claude mirror uses custom hook registration; review it manually. ' + CLAUDE_MANUAL)
        local_compat = [catalog_path, plugin_root / src_manifest_path, plugin_root / hooks_path]
        assets = sources(source, ('bin/inbox_bridge.py', 'types/index.d.ts', 'hooks/register.tsx', str(src_manifest_path)))
        check_targets(plugin_root, assets)
    initial = [(p, p.read_bytes()) for p in local_compat]
    if old == new and not changed(plugin_root, assets):
        if same_path(installed.get('readFromFolder'), plugin_root) and installed.get('folderVersion') == new:
            return Plan('claude', 'Claude reads the verified local source directly; start a new Claude session to load it.', unchanged=True)
        raise Skip('Claude may cache this exact version; use a checkout containing a newer plugin release. ' + CLAUDE_MANUAL)
    command = (*cli, 'update', plugin_id, '--scope', 'user', '--json')

    def perform():
        current = run_json((*cli, 'list', '--json'), home)
        current_markets = run_json((*cli, 'marketplace', 'list', '--json'), home)
        if not isinstance(current, list) or not isinstance(current_markets, list):
            raise Failed('Claude inventory changed while preparing the update; rerun the preview.')
        if ([r for r in current if isinstance(r, dict) and r.get('id') == plugin_id] != found
                or [r for r in current_markets if isinstance(r, dict) and r.get('name') == marketplace] != matches):
            raise Failed('Claude scope, enable state or marketplace changed; rerun the preview.')
        if any(p.resolve() != p or not p.is_file() or p.read_bytes() != old_bytes for p, old_bytes in initial):
            raise Failed('Claude mirror metadata changed while preparing the update; rerun the preview.')
        with ExitStack() as stack:
            if assets:
                txn = stack.enter_context(TreeUpdate(plugin_root))
                stage_assets(txn.staged, assets)
                txn.publish()
                txn.before_cli()
            outcome = run_json(command, home)
            if not isinstance(outcome, dict) or outcome.get('outcome') != 'ok' or outcome.get('newVersion') != new:
                raise Failed('Claude CLI did not confirm the expected plugin version.')
            refreshed = [r for r in run_json((*cli, 'list', '--json'), home) if r.get('id') == plugin_id]
            if len(refreshed) != 1 or any(refreshed[0].get(k) != v for k, v in
                                         {'scope': 'user', 'enabled': installed['enabled'], 'version': new}.items()):
                raise Failed('Claude CLI did not preserve the expected scope, enabled state or version.')
            if assets and (changed(plugin_root, assets) or not same_path(refreshed[0].get('readFromFolder'), plugin_root)
                           or refreshed[0].get('folderVersion') != new):
                raise Failed('Claude did not confirm the new mirror assets or folder version.')
        return 'Updated %s (%s → %s); start a new Claude session.' % (plugin_id, old, new)

    detail = 'Use the official CLI to update the user-scope plugin %s (%s → %s); preserve its enabled state.' % (plugin_id, old, new)
    if assets:
        detail = 'Refresh only Agent Msg Delivery code in the explicitly selected mirror, then use the official CLI to update %s (%s → %s).' % (plugin_id, old, new)
    return Plan('claude', detail, perform)


def plan_codex(root, home, env):
    cli = (codex_cli(), 'plugin')
    codex_home = Path(env.get('CODEX_HOME') or home / '.codex').expanduser().resolve()
    ac_home = product_home(env, home).expanduser().resolve()
    stage = ac_home / 'codex-marketplace'
    base = codex_home / 'plugins/cache/agent-msg-delivery/agent-inbox'
    probe = codex_home / 'plugins/cache/desktop-widget-poc/desktop-inbox-probe'
    if not base.is_dir():
        if probe.is_dir():
            raise Skip('Only a legacy proof-of-concept install is recognized. ' + CODEX_MANUAL)
        raise Skip('Agent Msg Delivery is not installed in the recognized Codex plugin cache.')
    available = run_json((*cli, 'list', '--marketplace', 'agent-msg-delivery', '--json'), home)
    if not isinstance(available, dict) or not isinstance(available.get('installed'), list):
        raise Skip('Unrecognized Codex plugin inventory. ' + CODEX_MANUAL)
    found = [r for r in available['installed'] if isinstance(r, dict) and r.get('pluginId') == PLUGIN]
    if len(found) != 1 or not found[0].get('installed'):
        raise Skip('Cannot confirm Codex’s active Agent Msg Delivery installation. ' + CODEX_MANUAL)
    row = found[0]
    if row.get('enabled') is not True:
        raise Skip('Codex is disabled or its enabled state is unknown; `codex plugin add` can enable a disabled plugin. ' + CODEX_MANUAL)
    plug = stage / 'plugins/agent-inbox'
    marketplace = row.get('marketplaceSource')
    source = row.get('source')
    if not (isinstance(marketplace, dict) and marketplace.get('sourceType') == 'local' and same_path(marketplace.get('source'), stage)
            and isinstance(source, dict) and source.get('source') == 'local' and same_path(source.get('path'), plug)
            and directory_is_plain(plug)):
        raise Skip('Codex uses an unrecognized marketplace or plugin source. ' + CODEX_MANUAL)
    catalog = manifest(stage / '.agents/plugins/marketplace.json', 'agent-msg-delivery')
    plugins = catalog.get('plugins')
    if not (isinstance(plugins, list) and len(plugins) == 1 and isinstance(plugins[0], dict)
            and plugins[0].get('name') == 'agent-inbox'
            and plugins[0].get('source') == {'source': 'local', 'path': './plugins/agent-inbox'}):
        raise Skip('Unexpected Codex marketplace registration. ' + CODEX_MANUAL)
    src = root / 'hosts/codex/plugins/agent-inbox'
    old = row.get('version')
    version_tuple(old)
    cache = base / old
    new = manifest(src / '.codex-plugin/plugin.json', 'agent-inbox', True)['version']
    check_version(old, new)
    if not directory_is_plain(cache) or manifest(cache / '.codex-plugin/plugin.json', 'agent-inbox', True)['version'] != old:
        raise Skip('Codex cache does not match its active inventory. ' + CODEX_MANUAL)
    staged_manifest = manifest(plug / '.codex-plugin/plugin.json', 'agent-inbox', True)
    if staged_manifest['version'] not in (old, new):
        raise Skip('The staged Codex plugin does not match the installed version or this checkout. ' + CODEX_MANUAL)
    source_manifest = manifest(src / '.codex-plugin/plugin.json', 'agent-inbox', True)
    if source_manifest.get('mcpServers') != './.mcp.json' or any(manifest(p / '.codex-plugin/plugin.json', 'agent-inbox').get('mcpServers') != './.mcp.json' for p in (plug, cache)):
        raise Skip('Custom Codex MCP registration. ' + CODEX_MANUAL)
    config_paths = (plug / '.mcp.json', cache / '.mcp.json')
    if any(not path.is_file() or path.resolve() != path for path in config_paths):
        raise Skip('Missing or linked Codex MCP configuration. ' + CODEX_MANUAL)
    original = config_paths[0].read_bytes()
    if config_paths[1].read_bytes() != original:
        raise Skip('Staged and installed Codex MCP configuration differ; updating would replace local settings. ' + CODEX_MANUAL)
    config = read_json(config_paths[0])
    servers = config.get('mcpServers') if isinstance(config, dict) else None
    server = servers.get('inbox_probe') if isinstance(servers, dict) else None
    if (not isinstance(server, dict) or set(servers) != {'inbox_probe'} or server.get('args') != ['./server.py', '--mcp']
            or server.get('cwd') != '.' or not isinstance(server.get('env'), dict)
            or not any(k in server['env'] for k in ('AGENT_INBOX_RUNTIME', 'POC_RUNTIME_DIR'))):
        raise Skip('Unrecognized Codex MCP setup; check which inbox it uses first. ' + CODEX_MANUAL)
    assets = sources(src, ('server.py', 'inbox_impl.py', 'panel.html', '.codex-plugin'))
    assets += sources(root / 'core', ('inbox_store.py', 'notify.py', 'relay_client.py'))
    check_targets(plug, assets)
    check_targets(cache, assets)
    if old == new and not changed(cache, assets) and not changed(plug, assets):
        return Plan('codex', 'Installed Codex cache and marketplace already match this checkout.', unchanged=True)
    target = base / new
    if target.is_symlink() or (target.exists() and not directory_is_plain(target)):
        raise Skip('New-version Codex cache has an unexpected target. ' + CODEX_MANUAL)
    if target.is_dir():
        check_targets(target, [*assets, (config_paths[0], Path('.mcp.json'))])
    command = (*cli, 'add', PLUGIN, '--json')

    def perform():
        latest = run_json((*cli, 'list', '--marketplace', 'agent-msg-delivery', '--json'), home)
        latest_rows = latest.get('installed') if isinstance(latest, dict) else None
        if (not isinstance(latest_rows, list) or
                [r for r in latest_rows if isinstance(r, dict) and r.get('pluginId') == PLUGIN] != found):
            raise Failed('Codex registration or enabled state changed; rerun the preview.')
        if any(not path.is_file() or path.resolve() != path or path.read_bytes() != original for path in config_paths):
            raise Failed('Codex MCP configuration changed while preparing the update; rerun the preview.')
        for path in dict.fromkeys((plug, cache, target)):
            check_not_in_use(path, 'Codex')
        # The host owns its registration, but these verified cache paths can be
        # restored if add mutates the filesystem and then fails or times out.
        with ExitStack() as stack:
            txn = stack.enter_context(TreeUpdate(plug))
            stage_assets(txn.staged, assets)
            caches = [stack.enter_context(TreeUpdate(p, external=True, journal_in=codex_home)) for p in dict.fromkeys((cache, target))]
            txn.publish()
            for tree in [txn, *caches]:
                tree.before_cli()
            result = run_json(command, home)
            if not (isinstance(result, dict) and result.get('pluginId') == PLUGIN and result.get('version') == new
                    and same_path(result.get('installedPath'), target) and directory_is_plain(target)):
                raise Failed('Codex CLI did not confirm the expected cache path and version.')
            check_targets(target, assets)
            if changed(target, assets) or (target / '.mcp.json').read_bytes() != original:
                raise Failed('Codex cached content or MCP settings do not match; inspect before restarting.')
            rows = run_json((*cli, 'list', '--marketplace', 'agent-msg-delivery', '--json'), home)['installed']
            matches = [r for r in rows if r.get('pluginId') == PLUGIN]
            if len(matches) != 1 or matches[0].get('enabled') is not True or matches[0].get('version') != new:
                raise Failed('Codex inventory did not confirm the updated enabled plugin.')
        return 'Verified installed version %s and refreshed cache bytes; restart Codex Desktop.' % new

    return Plan('codex', 'Refresh the existing local marketplace and copy cache (%s → %s) with the official CLI; keep .mcp.json.' % (old, new), perform)


def plan_dsh(root, home, env, profile, mirror):
    dsh_home = Path(env.get('DSH_HOME') or home / '.dsh').expanduser().resolve()
    active = env.get('DSH_PROFILE_DIR') if profile == env.get('DSH_PROFILE') else None
    if not profile or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', profile):
        raise Skip('Unknown DSH profile; pass --dsh-profile. ' + DSH_MANUAL)
    directory = Path(active).expanduser().resolve() if active else dsh_home / 'profiles' / profile
    path = directory / 'package.json'
    if not path.is_file():
        raise Skip('No installed plugin metadata for DSH profile %s.' % profile)
    metadata = read_json(path)
    depends = metadata.get('dependencies') if isinstance(metadata, dict) else None
    declared = depends.get('dsh-agent-inbox') if isinstance(depends, dict) else None
    if declared is None:
        raise Skip('Agent Msg Delivery is not installed in DSH profile %s.' % profile)
    link = directory / 'node_modules/dsh-agent-inbox'
    if not isinstance(declared, str) or not declared.startswith('link:') or not link.is_symlink():
        raise Skip('DSH profile %s does not use a verified directory link. ' % profile + DSH_MANUAL)
    location = Path(declared[5:])
    location = (directory / location).resolve()
    if not location.is_dir() or link.resolve() != location:
        raise Skip('DSH package declaration and installed link disagree. ' + DSH_MANUAL)
    source = root / 'hosts/dsh'
    installed = manifest(location / 'package.json', 'dsh-agent-inbox', True)
    new = manifest(source / 'package.json', 'dsh-agent-inbox', True)['version']
    check_version(installed['version'], new)
    if location == source.resolve() and not mirror:
        return Plan('dsh', 'Profile %s links to this checkout already; restart its web host to reload plugin files.' % profile, unchanged=True)
    if not mirror or Path(mirror).expanduser().resolve() != location:
        raise Skip('DSH profile %s links to a different directory. ' % profile + DSH_MANUAL)
    if location == source.resolve():
        return Plan('dsh', 'Profile %s already links directly to this checkout; restart its web host.' % profile, unchanged=True)
    if (not (location / 'cordis.patch.yml').is_file() or (location / 'cordis.patch.yml').resolve() != location / 'cordis.patch.yml'
            or not (location / 'lib/index.js').is_file()):
        raise Skip('The selected DSH link does not have the expected Agent Msg Delivery bundle layout. ' + DSH_MANUAL)
    old_manifest = installed.copy()
    current_manifest = manifest(source / 'package.json', 'dsh-agent-inbox', True)
    if any(old_manifest.get(k) != current_manifest.get(k) for k in ('main', 'exports', 'dsh', 'dependencies', 'scripts')):
        raise Skip('The mirror has a different DSH bundle contract; preserve it and review manually. ' + DSH_MANUAL)
    assets = sources(source, ('package.json', 'lib', 'bin', 'locale', 'icon.svg', 'README.md', 'LICENSE'))
    check_targets(location, assets)
    reload = 'Restart the DSH web host for profile %s; the profile and bundle patch were not changed.' % profile
    if not changed(location, assets):
        return Plan('dsh', 'The explicit DSH link target already matches the checkout assets. ' + reload, unchanged=True)
    return Plan('dsh', 'Refresh assets in the explicitly selected local mirror, preserving its cordis.patch.yml and profile. ' + reload,
                lambda: (copy_assets(location, assets), reload)[1])


def read_pull_config(path):
    """Read a known local configuration without running any host or configured command."""
    def pairs(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError('duplicate key')
        return obj

    try:
        file_stat = path.lstat()
        if path.resolve() != path or not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1 or file_stat.st_size > 2 * 1024 * 1024:
            raise ValueError('unexpected file')
        obj = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=pairs)
        if not isinstance(obj, dict):
            raise ValueError('not an object')
        return obj
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise Skip('Unrecognized or linked configuration; no writes made: ' + str(path)) from None


def object_at(obj, key):
    value = obj.get(key)
    return value if isinstance(value, dict) else {}


def configured_path(value, expected):
    return (isinstance(value, str) and Path(value).is_absolute() and Path(value) == expected
            and expected.resolve() == expected and expected.exists())


def verify_pull_binding(root, host, options):
    if not isinstance(options, dict):
        raise Skip('Unrecognized %s mailbox options; review the configured adapter.' % host)
    mid, runtime = options.get('mailboxId'), options.get('runtime')
    python = options.get('python')
    if not (isinstance(python, str) and Path(python).is_absolute() and Path(python).is_file()):
        raise Skip('The configured %s Python interpreter is not an existing absolute path.' % host)
    if not (configured_path(options.get('server'), root / 'hosts/pull_mcp/server.py') or
            (host == 'workbuddy' and configured_path(options.get('server'), root / 'hosts/workbuddy/server.py'))):
        raise Skip('The configured %s server is not linked to this checkout.' % host)
    if not configured_path(options.get('storeCode'), root / 'core') or not (root / 'core/inbox_store.py').is_file():
        raise Skip('The configured %s core is not this checkout’s core.' % host)
    if not (isinstance(mid, str) and re.fullmatch('pull-' + re.escape(host) + '-[0-9a-f]{32}', mid)
            and isinstance(runtime, str) and Path(runtime).is_absolute()):
        raise Skip('The configured %s mailbox is not a fixed host-scoped binding.' % host)
    runtime = Path(runtime)
    state = read_pull_config(runtime / 'state.json')
    session = object_at(object_at(state, 'sessions'), mid)
    lock = runtime / '.store.lock'
    if (session.get('host') != host or session.get('pullMailbox') is not True or
            not isinstance(session.get('name'), str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,31}', session['name']) or
            not lock.is_file() or lock.resolve() != lock or lock.stat().st_nlink != 1):
        raise Skip('The fixed %s mailbox is not registered in its configured local runtime.' % host)


def verify_stdio(root, host, command, args):
    if not isinstance(args, list) or not args or not all(isinstance(x, str) for x in args) or len(args) % 2 != 1:
        raise Skip('The %s MCP entry does not use the generated stdio argument layout.' % host)
    keys = args[1::2]
    expected = {'--store-code', '--runtime', '--mailbox-id'}
    if args[0] != str(root / 'hosts/workbuddy/server.py') or host != 'workbuddy':
        expected.add('--host')
    if set(keys) != expected or len(keys) != len(expected):
        raise Skip('The %s MCP entry uses unknown or repeated launch options.' % host)
    options = dict(zip(keys, args[2::2]))
    if '--host' in expected and options['--host'] != host:
        raise Skip('The %s MCP command targets a different host.' % host)
    verify_pull_binding(root, host, {'python': command, 'server': args[0], 'storeCode': options['--store-code'],
                                     'runtime': options['--runtime'], 'mailboxId': options['--mailbox-id']})


def plan_pull_host(host, root, home, env):
    """Only Canvas is copied. All other new-host checks are explicitly read-only."""
    diagnostics, verified = [], []

    def check(label, inspect):
        try:
            inspect()
            verified.append(label)
        except Skip as error:
            diagnostics.append(str(error))

    def stdio_file(config, nested=None):
        data = read_pull_config(config)
        if nested:
            data = object_at(data, nested)
        entry = object_at(object_at(data, 'servers' if nested else 'mcpServers'), 'agent-msg-inbox')
        if not entry:
            raise Skip('No Agent Msg Delivery MCP entry in ' + str(config))
        if nested:
            command = entry.get('command')
            if entry.get('type') != 'local' or entry.get('protocol') != 'legacy' or entry.get('codemode') is not False or not isinstance(command, list) or not command:
                raise Skip('OpenCode MCP entry does not use the generated legacy stdio layout.')
            verify_stdio(root, host, command[0], command[1:])
        else:
            if host == 'copilot' and entry.get('type') != 'stdio':
                raise Skip('Copilot MCP entry is not stdio.')
            verify_stdio(root, host, entry.get('command'), entry.get('args'))

    if host == 'copilot':
        from hosts.copilot import install_canvas
        base = Path(env.get('COPILOT_HOME') or home / '.copilot').expanduser()
        if not base.is_absolute():
            raise Skip('COPILOT_HOME must be absolute.')
        config, canvas = base / 'mcp-config.json', base / 'extensions/agent-msg-inbox'
        if config.exists() or config.is_symlink():
            check('user MCP binding', lambda: stdio_file(config))
        if canvas.exists() or canvas.is_symlink() or TreeUpdate(canvas).journal.exists():
            try:
                candidate = install_canvas.plan_upgrade(canvas, root=root)
            except (ValueError, OSError) as error:
                diagnostics.append('Canvas not changed: ' + str(error) if isinstance(error, ValueError) else 'Canvas assets not readable; no writes made.')
            else:
                status = (' Copilot user MCP config is never rewritten.' +
                          (' ' + ' '.join(diagnostics) if diagnostics else ''))
                if install_canvas.unchanged(candidate):
                    return Plan(host, 'Verified owned Canvas assets already match; reload only if needed.' + status, unchanged=True)
                if os.name == 'nt':
                    raise Skip('Canvas tree replacement is not verified on Windows; no automatic upgrade.' + status)

                def perform():
                    try:
                        # Recheck the runtime identity before publication; source bytes remain pinned to this plan.
                        install_canvas.validate_upgrade(candidate, root=root)
                        install_canvas.apply_plan(candidate, transaction=TreeUpdate)
                    except (OSError, ValueError) as error:
                        raise Failed('Copilot Canvas upgrade failed; original owned tree preserved unless the journal reports otherwise.') from error
                    return 'Canvas assets updated; mailbox binding and host config preserved. Open a new Copilot desktop session.'

                return Plan(host, 'Replace only verified owned Canvas assets; keep the fixed mailbox and runtime.' + status, perform)
    elif host == 'opencode':
        base = Path(env.get('XDG_CONFIG_HOME') or home / '.config').expanduser() / 'opencode'
        if not base.is_absolute():
            raise Skip('XDG_CONFIG_HOME must be absolute.')
        choices = [p for p in (base / 'opencode.json', base / 'opencode.jsonc') if p.exists() or p.is_symlink()]
        if len(choices) > 1:
            raise Skip('Multiple OpenCode global configurations; no configuration was changed.')
        if choices:
            config = choices[0]
            data = read_pull_config(config)
            if 'mcp' in data:
                check('global MCP binding', lambda: stdio_file(config, 'mcp'))
            if 'plugins' in data:
                def gui():
                    plugins = data.get('plugins')
                    dest = root / 'hosts/opencode/gui'
                    if not isinstance(plugins, list):
                        raise Skip('OpenCode plugin declarations are not recognized.')
                    import fnmatch
                    if any(isinstance(item, str) and item.startswith('-') and
                           fnmatch.fnmatchcase('agent-msg-opencode-inbox', item[1:]) for item in plugins):
                        raise Skip('OpenCode GUI adapter is disabled by a plugin rule.')
                    entries = [item for item in plugins if isinstance(item, dict) and item.get('package') == str(dest)]
                    mirrors = [item for item in plugins if item == str(dest)]
                    if len(entries) != 1 or mirrors or not configured_path(entries[0]['package'], dest):
                        raise Skip('No unambiguous OpenCode GUI binding to this checkout.')
                    verify_pull_binding(root, host, entries[0].get('options'))
                    pkg = read_pull_config(dest / 'package.json')
                    bundle = dest / 'dist/gui-experimental.cjs'
                    if (pkg.get('name') != 'agent-msg-opencode-inbox' or pkg.get('exports', {}).get('./gui-experimental') != './dist/gui-experimental.cjs' or
                            not bundle.is_file() or bundle.resolve() != bundle or not bundle.stat().st_size):
                        raise Skip('OpenCode GUI bundle is not verifiable; build it explicitly with npm run build --prefix hosts/opencode/gui. No build was run.')
                check('global GUI binding and built bundle (freshness not verified)', gui)
    elif host == 'workbuddy':
        for profile in ('.workbuddy', '.workbuddy-ai'):
            config = home / profile / 'mcp.json'
            if config.exists() or config.is_symlink():
                check(profile + ' MCP binding', lambda: stdio_file(config))
    elif host == 'doubao-work':
        launcher = product_home(env, home) / 'bin/doubao-inbox-mcp'
        if launcher.exists() or launcher.is_symlink():
            def inspect_launcher():
                try:
                    st = launcher.lstat()
                    if launcher.resolve() != launcher or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 16384:
                        raise ValueError('unexpected file')
                    raw = launcher.read_text(encoding='utf-8')
                    lines = raw.splitlines()
                    if (len(lines) != 3 or lines[:2] != ['#!/bin/sh', '# Generated Agent Msg Delivery Doubao Work launcher'] or
                            not lines[2].startswith('exec ') or not os.access(launcher, os.X_OK)):
                        raise ValueError('unexpected launcher')
                    argv = shlex.split(lines[2][5:])
                    if raw != '#!/bin/sh\n# Generated Agent Msg Delivery Doubao Work launcher\nexec ' + shlex.join(argv) + '\n' or not argv:
                        raise ValueError('unexpected command quoting')
                except (OSError, ValueError, UnicodeError):
                    raise Skip('Doubao launcher is customized, linked, or not executable; it was not run or changed.') from None
                verify_stdio(root, host, argv[0], argv[1:])
            check('local launcher (not the host registration)', inspect_launcher)
        else:
            diagnostics.append('Doubao’s host-managed MCP registration is not read or rewritten; check it in the app.')
    detail = ' '.join(diagnostics)
    if not verified:
        raise Skip(detail or 'No verified user-level binding found; project or host-managed config was not searched.')
    return Plan(host, 'Verified in-place ' + ', '.join(verified) + '; no files copied or registration changed. Reload in the host. ' + detail, unchanged=True)


def main(argv=None, *, root=ROOT, home=None, env=None):
    if sys.version_info < (3, 9):
        raise SystemExit('This needs Python 3.9 or newer; this one is %d.%d.' % sys.version_info[:2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='write changes; default is preview only')
    parser.add_argument('--host', choices=HOSTS, action='append', help='repeat to select multiple hosts (default: all)')
    parser.add_argument('--claude-source', help='explicit installed local Claude agent-inbox directory to refresh')
    parser.add_argument('--dsh-profile', help='installed DSH profile (defaults to the current DSH_PROFILE)')
    parser.add_argument('--dsh-source', help='explicit local link target to refresh, without editing the DSH profile')
    opts = parser.parse_args(argv)
    root = root.resolve()
    home = (home or Path.home()).resolve()
    env = os.environ if env is None else env
    selected = tuple(dict.fromkeys(opts.host or HOSTS))
    if opts.claude_source and 'claude' not in selected:
        parser.error('--claude-source requires --host claude (or the default all-host selection)')
    if (opts.dsh_profile or opts.dsh_source) and 'dsh' not in selected:
        parser.error('DSH options require --host dsh (or the default all-host selection)')
    build = root / 'ui/build.py'
    if not build.is_file() or build.resolve() != build:
        print('UI: FAILED — Missing or linked ui/build.py; use a complete Agent Msg Delivery checkout.')
        return 1
    try:
        result = subprocess.run([sys.executable, str(build), '--check'], cwd=root, stdin=subprocess.DEVNULL, timeout=45)
        if result.returncode:
            raise Failed('UI generated asset check exited %s; update nothing until it passes.' % result.returncode)
    except (OSError, subprocess.TimeoutExpired, Failed) as error:
        print('UI: FAILED — %s' % error)
        return 1
    print('Applying installed Agent Msg Delivery updates.' if opts.apply else 'Preview only. Pass --apply to write changes.')
    failed = False
    for host in selected:
        applying = False
        try:
            if os.name == 'nt' and host in ('claude', 'dsh'):
                raise Skip('Automatic desktop plugin updates are not supported on Windows; see docs/windows-agent-guide.md.')
            if host == 'claude':
                plan = plan_claude(root, home, opts.claude_source)
            elif host == 'codex':
                plan = plan_codex(root, home, env)
            elif host == 'dsh':
                plan = plan_dsh(root, home, env, opts.dsh_profile or env.get('DSH_PROFILE'), opts.dsh_source)
            elif host in PULL_HOSTS:
                plan = plan_pull_host(host, root, home, env)
            else:
                plan = plan_copy(host, root, home)
            if plan.unchanged:
                print('%s: UNCHANGED — %s' % (host, plan.detail))
            elif opts.apply:
                applying = True
                print('%s: UPDATING — %s' % (host, plan.detail), flush=True)
                print('%s: UPDATED — %s' % (host, plan.apply()))
            else:
                print('%s: WOULD UPDATE — %s' % (host, plan.detail))
        except Skip as error:
            print('%s: %s — %s' % (host, 'FAILED' if applying else 'SKIPPED', error))
            failed = failed or applying
        except Failed as error:
            print('%s: FAILED — %s' % (host, error))
            failed = True
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            print('%s: FAILED — %s while checking or replacing plugin assets; inspect the installation before retrying.' % (host, type(error).__name__))
            failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
