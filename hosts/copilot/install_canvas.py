#!/usr/bin/env python3
"""Preview, install or upgrade the personal Agent Msg Delivery Copilot Canvas."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'hosts/copilot/canvas'
ASSETS = ('extension.mjs', 'runtime.mjs', 'delivery.mjs')
RECEIPT = '.agent-msg-delivery-canvas.json'
OWNED = (*ASSETS, 'package.json', 'config.json')
LEGACY_PACKAGE = {'name': 'agentconnect-inbox-canvas', 'version': '0.1.0', 'private': True,
                  'type': 'module', 'description': 'Read-only AgentConnect Inbox in the native Copilot Canvas panel.'}
PACKAGE = dict(LEGACY_PACKAGE, name='agent-msg-inbox-canvas', version='0.1.3', description='Agent Msg Inbox in the native Copilot Canvas panel.')
# Exact bytes from the last pre-receipt distribution; no fuzzy matching or force-adoption.
LEGACY_HASHES = {
    'extension.mjs': '88199e717830bf2f7c3ec3704544a82967569995586342ed587c561ac212b11f',
    'runtime.mjs': 'df122350fbab41c72d4b4f76c6cc463b321a5e31a18a9b3a9cc6f3bee339fae5',
    'delivery.mjs': '9545caaafbf37986f3ebe7a275f1c18015e83ae590f4f206e3b0fadd447cec0f',
}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('duplicate Canvas metadata key')
        return result
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise ValueError('Canvas metadata is not unambiguous UTF-8 JSON') from None


def _encode(obj):
    return (json.dumps(obj, indent=2) + '\n').encode('utf-8')


def _directory(path):
    path = Path(os.path.abspath(Path(path).expanduser()))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Canvas destination is symlinked; select a plain extension directory')
    return path


def _read(path, limit=1024 * 1024):
    mode = path.lstat()
    if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1 or mode.st_size > limit:
        raise ValueError('Canvas file is linked, oversized, or not a standalone regular file: ' + path.name)
    return path.read_bytes(), stat.S_IMODE(mode.st_mode)


def _snapshot(destination):
    _directory(destination)
    if not destination.exists():
        return None
    if not destination.is_dir():
        raise ValueError('Canvas destination is not a directory')
    names = {path.name for path in destination.iterdir()}
    if names not in (set(OWNED), set(OWNED) | {RECEIPT}):
        raise ValueError('Unrecognized or customized Canvas layout; no files will be replaced')
    return {name: _read(destination / name) for name in sorted(names)}


def _sources(root):
    source = root / 'hosts/copilot/canvas'
    browser = root / 'hosts/pull_mcp/browser.py'
    if source.resolve() != source or browser.resolve() != browser or not browser.is_file():
        raise ValueError('Canvas source or local transport is missing or linked')
    return {name: _read(source / name)[0] for name in ASSETS}


def _validate_config(raw, root):
    config = _json(raw)
    if not isinstance(config, dict):
        raise ValueError('Invalid Canvas configuration')
    mid = config.get('mailboxId')
    if not isinstance(mid, str) or not re.fullmatch(r'pull-copilot-[0-9a-f]{32}', mid):
        raise ValueError('Canvas has no fixed Copilot mailbox ID; review it manually rather than rebinding by name')
    for name in ('python', 'browser', 'runtime'):
        value = config.get(name)
        if not isinstance(value, str) or not Path(value).is_absolute() or '\0' in value:
            raise ValueError('Canvas configuration must use absolute Python, browser and runtime paths')
    if Path(config['browser']) != root / 'hosts/pull_mcp/browser.py' or not Path(config['python']).is_file():
        raise ValueError('Canvas uses a different checkout or a missing Python interpreter')
    if not isinstance(config.get('mailbox'), str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,31}', config['mailbox']):
        raise ValueError('Canvas mailbox label is invalid')
    runtime = Path(config['runtime'])
    try:
        state = _json(_read(runtime / 'state.json', limit=32 * 1024 * 1024)[0])
        lock = (runtime / '.store.lock').lstat()
        session = state['sessions'][mid]
        if not stat.S_ISREG(lock.st_mode) or lock.st_nlink != 1 or session.get('pullMailbox') is not True or session.get('host') != 'copilot':
            raise ValueError('Mailbox does not match this host')
    except (KeyError, TypeError, AttributeError, OSError, ValueError):
        raise ValueError('The fixed Copilot mailbox is not registered in the configured runtime') from None
    return config


def plan_upgrade(destination, *, root=ROOT):
    """Compare receipt-owned bytes or an exact legacy release; do not change any files."""
    destination = _directory(destination)
    _check_journal(destination)
    old = _snapshot(destination)
    if old is None:
        raise ValueError('No installed Canvas; use the standalone installer to install it')
    assets = _sources(root)
    hashes = {name: _digest(old[name][0]) for name in OWNED}
    if RECEIPT in old:
        if _json(old[RECEIPT][0]) != {'schema': 1, 'sha256': hashes}:
            raise ValueError('Canvas ownership receipt does not match installed bytes; preserve local changes')
        installed = _json(old['package.json'][0])
        def version(value):
            if not isinstance(value, str) or not re.fullmatch(r'\d+\.\d+\.\d+', value):
                raise ValueError('Canvas release is not recognized; no writes made')
            return tuple(map(int, value.split('.')))
        if (not isinstance(installed, dict) or installed.get('name') != PACKAGE['name'] or
                installed.get('private') is not True or installed.get('type') != 'module' or
                set(installed) != set(PACKAGE) or version(installed.get('version')) > version(PACKAGE['version'])):
            raise ValueError('Canvas package identity is invalid or its release is newer than this checkout; no writes made')
    else:
        legacy = {name: hashes[name] for name in ASSETS}
        if _json(old['package.json'][0]) != LEGACY_PACKAGE or legacy not in (LEGACY_HASHES, {name: _digest(raw) for name, raw in assets.items()}):
            raise ValueError('Unowned or customized legacy Canvas; no files will be replaced')
    # In particular, preserve both the fixed mailbox ID and the old name hint verbatim;
    # mailbox renames do not require changing the install configuration.
    _validate_config(old['config.json'][0], root)
    return destination, old, _with_receipt(dict(assets, **{'config.json': old['config.json'][0], 'package.json': _encode(PACKAGE)}))


def _with_receipt(files):
    return dict(files, **{RECEIPT: _encode({'schema': 1, 'sha256': {name: _digest(raw) for name, raw in files.items()}})})


def _check_journal(destination):
    journal = destination.with_name(f'.{destination.name}.agent-msg-delivery-update')
    if journal.exists() or journal.is_symlink():
        raise ValueError('Canvas upgrade is running or needs recovery; inspect ' + str(journal))


def unchanged(plan):
    _, old, new = plan
    return old is not None and {name: value[0] for name, value in old.items()} == new


def validate_upgrade(plan, *, root=ROOT):
    """Recheck the pinned installed and desired bindings immediately before apply."""
    destination, old, files = plan
    _check_journal(destination)
    if old is None or _snapshot(destination) != old or files['config.json'] != old['config.json'][0]:
        raise ValueError('Canvas changed since preview; review the installation again')
    _validate_config(files['config.json'], root)


def apply_plan(plan, *, transaction=None):
    """Publish only the reviewed exact tree; journal/rollback shared with the batch updater."""
    if transaction is None:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from update import TreeUpdate, Skip, Failed
        try:
            return apply_plan(plan, transaction=TreeUpdate)
        except (Skip, Failed) as error:
            raise ValueError(str(error)) from None
    destination, old, files = plan
    if _snapshot(destination) != old:
        raise ValueError('Canvas changed since preview; review the installation again')
    if unchanged(plan):
        return destination
    with transaction(destination) as txn:
        if txn.existed != (old is not None) or _snapshot(destination) != old:
            raise ValueError('Canvas changed while preparing publication; no writes made')
        for name, raw in files.items():
            if old and name in old and old[name][0] == raw:
                continue
            output = txn.staged / name
            if output.is_symlink() or (output.exists() and not output.is_file()):
                raise ValueError('Canvas staging contains an unexpected file')
            with output.open('wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            output.chmod(old[name][1] if old and name in old else 0o600)
        if old is None:
            txn.staged.chmod(0o700)
        if _snapshot(destination) != old:
            raise ValueError('Canvas changed while preparing publication; no writes made')
        txn.publish()
        if {name: value[0] for name, value in _snapshot(destination).items()} != files:
            raise ValueError('Canvas publication verification failed')
    return destination


def plan_install(destination, runtime=None, mailbox='copilot'):
    destination = _directory(destination)
    _check_journal(destination)
    if destination.exists():
        raise ValueError('Canvas destination already exists; use --upgrade to verify ownership')
    files = _sources(ROOT)
    if str(ROOT / 'core') not in sys.path:
        sys.path.insert(0, str(ROOT / 'core'))
    import inbox_store
    runtime = Path(runtime or inbox_store.default_runtime()).expanduser().resolve()
    if not (runtime / 'state.json').is_file() or not (runtime / '.store.lock').is_file():
        raise ValueError('existing Agent Msg Delivery inbox is required')
    # Read only the installed runtime's metadata. Preview must never create a lock or register anything.
    try:
        state = _json(_read(runtime / 'state.json', limit=32 * 1024 * 1024)[0])
        matches = [key for key, value in state['sessions'].items() if value.get('name') == mailbox]
    except (KeyError, TypeError, AttributeError, OSError, ValueError):
        raise ValueError('Cannot read existing Copilot mailbox metadata') from None
    if len(matches) != 1 or not re.fullmatch(r'pull-copilot-[0-9a-f]{32}', matches[0]):
        raise ValueError('the dedicated Copilot mailbox is not registered')
    config = _encode({'python': sys.executable, 'browser': str(ROOT / 'hosts/pull_mcp/browser.py'),
                      'runtime': str(runtime), 'mailbox': mailbox, 'mailboxId': matches[0]})
    _validate_config(config, ROOT)
    return destination, None, _with_receipt(dict(files, **{'config.json': config, 'package.json': _encode(PACKAGE)}))


def install(destination, runtime=None, mailbox='copilot'):
    return apply_plan(plan_install(destination, runtime, mailbox))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    home = Path(os.environ.get('COPILOT_HOME') or Path.home() / '.copilot')
    parser.add_argument('--dest', type=Path, default=home / 'extensions/agent-msg-inbox')
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--name')
    parser.add_argument('--upgrade', action='store_true', help='upgrade a verified installed Canvas; keep its config')
    parser.add_argument('--apply', action='store_true', help='write changes; default is preview only')
    args = parser.parse_args(argv)
    if args.upgrade and (args.name is not None or args.runtime is not None):
        parser.error('--upgrade does not change the installed mailbox or runtime')
    try:
        plan = plan_upgrade(args.dest) if args.upgrade else plan_install(args.dest, args.runtime, args.name or 'copilot')
        if unchanged(plan):
            print('UNCHANGED — Canvas assets already match the checkout.')
        elif args.apply:
            if args.upgrade:
                if os.name == 'nt':
                    raise ValueError('Canvas tree replacement is not verified on Windows; no automatic upgrade')
                validate_upgrade(plan)
            print(('UPDATED' if args.upgrade else 'INSTALLED') + ' — ' + str(apply_plan(plan)))
            print('Open a new Copilot desktop session. Use Open in panel → Canvas → Agent Msg Inbox.')
        else:
            print(('WOULD UPDATE' if args.upgrade else 'WOULD INSTALL') + ' — ' + str(plan[0]) + ' (pass --apply to write).')
    except (ValueError, OSError) as error:
        parser.exit(1, 'Agent Msg Delivery: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
