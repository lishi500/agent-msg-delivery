"""Updater regressions: fake user homes, fixtures and CLI responses, no live profile."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import update

# update.py skips Claude Code, dsh and Copilot on Windows (see docs/windows-agent-guide.md)
not_on_windows = unittest.skipIf(os.name == 'nt', 'update.py does not update this app on Windows')


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, dict):
        value = json.dumps(value)
    path.write_text(value, encoding='utf-8')


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='agent-msg-delivery-update-test-')
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.home = base / 'home'
        self.home.mkdir()
        self.root = base / 'checkout'
        self.root.mkdir()
        put(self.root / 'ui/build.py', 'raise SystemExit(0)')
        self.env = {}

    def invoke(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            status = update.main(list(args), root=self.root, home=self.home, env=self.env)
        return status, out.getvalue()

    def make_copied(self, host):
        src = self.root / 'hosts' / host
        if host == 'cursor':
            dest = self.home / '.cursor/plugins/local/agent-inbox'
            man = {'name': 'agent-inbox', 'version': '0.3.1', 'displayName': 'Agent Msg Inbox', 'mcpServers': './mcp.json',
                   'hooks': './hooks/hooks.json', 'commands': './commands'}
            put(src / '.cursor-plugin/plugin.json', man)
            put(dest / '.cursor-plugin/plugin.json', dict(man, version='0.3.0', displayName='Agent Inbox'))  # the title then
            put(src / 'commands/inbox.md', 'new command')
            for custom in ('hooks/hooks.json', 'mcp.json'):
                put(dest / custom, 'custom registration')
            runtime = 'cursor_inbox.py'
        else:
            dest = self.home / '.gemini/config/plugins/agent-inbox'
            put(src / 'plugin.json', {'name': 'agent-inbox', 'author': 'Agent Msg Delivery'})
            shutil.copytree(src, dest)
            put(src / 'rules/AGENTS.md', 'new rule')
            for custom in ('hooks.json', 'sidecars/inbox/sidecar.json'):
                put(dest / custom, 'custom registration')
            runtime = 'ag_inbox.py'
        for f in ('README.md', 'LICENSE'):
            put(src / f, 'new ' + f)
        for asset in ('server.py', runtime):
            put(src / 'bin' / asset, 'new code')
            put(dest / 'bin' / asset, 'old code')
        put(src / 'panel.html', 'new html')
        put(dest / 'panel.html', 'old html')
        for name in ('inbox_store.py', 'relay_client.py'):
            core = (update.ROOT / 'core' / name).read_text(encoding='utf-8')
            put(self.home / 'custom-core' / name, 'raise RuntimeError("must not import from an updater")\n' + core)
        put(dest / 'config.json', {'runtime': str(self.home / 'custom-inbox'),
                                   'storeCode': str(self.home / 'custom-core'), 'retained': 'extra'})
        put(dest / 'untouched.txt', 'not an updater-owned asset')
        return dest

    def test_default_preview_and_repeatable_host_are_nonmutating(self):
        cu, ag = (self.make_copied(n) for n in ('cursor', 'antigravity'))
        code, out = self.invoke('--host', 'cursor', '--host', 'cursor', '--host', 'antigravity')
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count('WOULD UPDATE'), 2, out)
        self.assertEqual((cu / 'panel.html').read_text(), 'old html')
        self.assertEqual((ag / 'panel.html').read_text(), 'old html')
        self.assertNotIn('codex:', out)

    def test_apply_copied_hosts_preserves_runtime_store_hooks_and_other_files(self):
        cu, ag = (self.make_copied(n) for n in ('cursor', 'antigravity'))
        retained = {p: p.read_bytes() for p in (cu/'config.json', cu/'hooks/hooks.json', cu/'mcp.json',
                                                ag/'config.json', ag/'sidecars/inbox/sidecar.json', ag/'hooks.json',
                                                cu/'untouched.txt', ag/'untouched.txt')}
        result, out = self.invoke('--apply', '--host', 'cursor', '--host', 'antigravity')
        self.assertEqual(result, 0, out)
        self.assertEqual(out.count('UPDATED'), 2, out)
        for p, old in retained.items():
            self.assertEqual(p.read_bytes(), old)
        self.assertEqual((cu / 'panel.html').read_text(), 'new html')
        self.assertEqual((ag / 'panel.html').read_text(), 'new html')
        self.assertFalse((self.home / 'custom-inbox').exists())
        self.assertIn('UNCHANGED', self.invoke('--host', 'cursor')[1])

    def test_the_former_antigravity_panel_title_is_replaced_and_nothing_else(self):
        ag = self.make_copied('antigravity')
        self.invoke('--apply', '--host', 'antigravity')
        sidecar = ag / 'sidecars/inbox/sidecar.json'
        put(sidecar, '{"command": "mine", "display_name": "Agent Inbox", "views": [{"title": "Agent Inbox"}]}')
        self.assertIn('UPDATED', self.invoke('--apply', '--host', 'antigravity')[1])
        self.assertEqual(sidecar.read_text(),
                         '{"command": "mine", "display_name": "Agent Msg Inbox", "views": [{"title": "Agent Msg Inbox"}]}')
        self.assertIn('UNCHANGED', self.invoke('--host', 'antigravity')[1])

    def test_a_cursor_update_says_when_its_user_level_hooks_are_missing(self):
        dest = self.make_copied('cursor')
        self.assertIn('hosts/cursor/install.py', self.invoke('--apply', '--host', 'cursor')[1])
        put(dest / 'panel.html', 'old html')
        put(self.home / '.cursor/hooks.json', '{"command": "plugins/local/agent-inbox/bin/hook.py"}')
        out = self.invoke('--apply', '--host', 'cursor')[1]
        self.assertIn('UPDATED', out)
        self.assertNotIn('hosts/cursor/install.py', out)

    def test_linked_asset_does_not_write_outside_plugin(self):
        ag = self.make_copied('antigravity')
        file = self.home / 'destination.txt'
        put(file, 'original')
        panel = ag / 'panel.html'
        panel.unlink()
        panel.symlink_to(file)
        status, out = self.invoke('--apply', '--host', 'antigravity')
        self.assertEqual(status, 0, out)
        self.assertIn('SKIPPED', out)
        self.assertEqual(file.read_text(), 'original')
        self.assertEqual((ag / 'bin/server.py').read_text(), 'old code')

    def test_old_core_is_skipped_without_writing_any_plugin_assets(self):
        dest = self.make_copied('antigravity')
        put(self.home / 'custom-core/inbox_store.py', 'class Store: pass')
        status, out = self.invoke('--apply', '--host', 'antigravity')
        self.assertEqual(status, 0, out)
        self.assertIn('shared core is incompatible', out)
        self.assertEqual((dest / 'panel.html').read_text(), 'old html')
        self.assertFalse(update.TreeUpdate(dest).journal.exists())

    def test_pre_recovery_core_signatures_are_not_treated_as_compatible(self):
        self.make_copied('cursor')
        module = self.home / 'custom-core/inbox_store.py'
        original = module.read_text(encoding='utf-8')
        old = original.replace('*, thread_id=None, reason=None', '*, owner=None').replace(
            'def resume_reservation(', 'def prior_generation_reserve(')
        self.assertNotEqual(old, original)
        put(module, old)
        self.assertIn('shared core is incompatible', self.invoke('--host', 'cursor')[1])

    def test_failed_publish_restores_the_entire_original_tree(self):
        dest = self.make_copied('cursor')
        journal = update.TreeUpdate(dest).journal
        real_replace = update.os.replace

        def fail_publish(src, target):
            if src == journal / 'staged' and target == dest:
                raise OSError('injected failure during directory publication')
            return real_replace(src, target)

        with patch.object(update.os, 'replace', side_effect=fail_publish):
            status, out = self.invoke('--apply', '--host', 'cursor')
        self.assertEqual(status, 1, out)
        self.assertEqual((dest / 'panel.html').read_text(), 'old html')
        self.assertEqual((dest / 'bin/server.py').read_text(), 'old code')
        self.assertFalse(journal.exists())

    def test_existing_journal_blocks_new_write(self):
        dest = self.make_copied('cursor')
        journal = update.TreeUpdate(dest).journal
        put(journal / 'status.json', {'phase': 'publishing'})
        code, out = self.invoke('--apply', '--host', 'cursor')
        self.assertEqual(code, 1, out)
        self.assertIn('needs recovery', out)
        self.assertTrue(journal.is_dir())
        self.assertEqual((dest / 'panel.html').read_text(), 'old html')

    def test_missing_plugins_are_never_installed(self):
        with patch.object(update, 'run_json', return_value=[]):
            status, out = self.invoke('--apply')
        self.assertEqual(status, 0, out)
        self.assertEqual(out.count('SKIPPED'), len(update.HOSTS), out)
        self.assertFalse(list(self.home.iterdir()))

    def pull_args(self, host, *, wrapped=False):
        mid = 'pull-' + host + '-' + 'a' * 32
        runtime = self.home / ('inbox ' + host)
        put(runtime/'state.json', {'sessions': {mid: {'name': 'inbox', 'host': host, 'pullMailbox': True}}})
        put(runtime/'.store.lock', '')
        core = self.root/'core/inbox_store.py'
        put(core, 'raise RuntimeError("updater must not execute store code")')
        rel = 'hosts/workbuddy/server.py' if wrapped else 'hosts/pull_mcp/server.py'
        server = self.root/rel
        put(server, 'raise RuntimeError("updater must not execute endpoint")')
        return [str(server), *([] if wrapped else ['--host', host]), '--store-code', str(core.parent),
                '--runtime', str(runtime), '--mailbox-id', mid]

    def files_under(self, root):
        return {p.relative_to(root): p.read_bytes() for p in root.rglob('*') if p.is_file()}

    def test_pull_hosts_verify_in_place_config_without_executing_or_writing(self):
        args = {host: self.pull_args(host, wrapped=host == 'workbuddy') for host in update.PULL_HOSTS}
        home = self.home
        put(home/'.copilot/mcp-config.json', {'mcpServers': {'agent-msg-inbox': {'type': 'stdio', 'command': sys.executable, 'args': args['copilot']}}})
        put(home/'.workbuddy-ai/mcp.json', {'mcpServers': {'agent-msg-inbox': {'command': sys.executable, 'args': args['workbuddy']}}})
        launch = home/'.agent-msg-delivery/bin/doubao-inbox-mcp'
        put(launch, '#!/bin/sh\n# Generated Agent Msg Delivery Doubao Work launcher\nexec ' + shlex.join([sys.executable, *args['doubao-work']]) + '\n')
        launch.chmod(0o700)
        gui = self.root/'hosts/opencode/gui'
        put(gui/'package.json', {'name': 'agent-msg-opencode-inbox', 'exports': {'./gui-experimental': './dist/gui-experimental.cjs'}})
        put(gui/'dist/gui-experimental.cjs', 'existing build')
        a = args['opencode']
        oc = {'mcp': {'servers': {'agent-msg-inbox': {'type': 'local', 'protocol': 'legacy', 'codemode': False, 'command': [sys.executable, *a]}}},
              'plugins': [{'package': str(gui), 'options': {'python': sys.executable, 'server': a[0], 'storeCode': a[4], 'runtime': a[6], 'mailboxId': a[8]}}]}
        put(home/'.config/opencode/opencode.json', oc)
        files = self.files_under(home), self.files_under(self.root)
        code, out = self.invoke('--apply', *(arg for h in sorted(update.PULL_HOSTS) for arg in ('--host', h)))
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count('UNCHANGED'), 4, out)
        self.assertIn('freshness not verified', out)
        self.assertIn('not the host registration', out)
        self.assertEqual(files, (self.files_under(home), self.files_under(self.root)))
        del oc['mcp']
        put(home/'.config/opencode/opencode.json', oc)
        (gui/'dist/gui-experimental.cjs').unlink()
        self.assertIn('build it explicitly', self.invoke('--apply', '--host', 'opencode')[1])
        self.assertFalse((gui/'dist/gui-experimental.cjs').exists())

    def test_pull_binding_rejects_wrong_host_duplicate_keys_and_other_checkout(self):
        args = self.pull_args('copilot')
        config = self.home/'.copilot/mcp-config.json'
        put(config, '{"mcpServers":{},"mcpServers":{}}')
        self.assertIn('Unrecognized', self.invoke('--apply', '--host', 'copilot')[1])
        args[2] = 'opencode'
        put(config, {'mcpServers': {'agent-msg-inbox': {'type': 'stdio', 'command': sys.executable, 'args': args}}})
        self.assertIn('different host', self.invoke('--apply', '--host', 'copilot')[1])
        args[2] = 'copilot'
        args[0] = str(self.home/'other/server.py')
        put(config, {'mcpServers': {'agent-msg-inbox': {'type': 'stdio', 'command': sys.executable, 'args': args}}})
        self.assertIn('not linked to this checkout', self.invoke('--apply', '--host', 'copilot')[1])

    @not_on_windows
    def test_batch_copilot_upgrades_only_owned_tree_and_never_mcp(self):
        from hosts.copilot import install_canvas
        a = self.pull_args('copilot')
        put(self.root/'hosts/pull_mcp/browser.py', 'new browser')
        dest = self.home/'.copilot/extensions/agent-msg-inbox'
        source = self.root/'hosts/copilot/canvas'
        for name in install_canvas.ASSETS:
            put(source/name, 'new ' + name)
        files = {name: ('old ' + name).encode() for name in install_canvas.ASSETS}
        files['package.json'] = install_canvas._encode(install_canvas.PACKAGE)
        files['config.json'] = install_canvas._encode({'python': sys.executable, 'mailbox': 'old-label',
                                                      'runtime': a[6], 'mailboxId': a[8], 'browser': str(self.root/'hosts/pull_mcp/browser.py')})
        dest.mkdir(parents=True)
        for name, data in install_canvas._with_receipt(files).items():
            (dest/name).write_bytes(data)
        config = self.home/'.copilot/mcp-config.json'
        put(config, {'mcpServers': {'agent-msg-inbox': {'type': 'stdio', 'command': sys.executable, 'args': a},
                                    'outside': {'command': 'unrelated'}}})
        baseline = self.files_under(self.home)
        self.assertIn('WOULD UPDATE', self.invoke('--host', 'copilot')[1])
        self.assertEqual(self.files_under(self.home), baseline)
        code, out = self.invoke('--apply', '--host', 'copilot')
        self.assertEqual(code, 0, out)
        self.assertIn('UPDATED', out)
        self.assertEqual((dest/'config.json').read_bytes(), files['config.json'])
        self.assertEqual(config.read_bytes(), baseline[config.relative_to(self.home)])
        self.assertIn('UNCHANGED', self.invoke('--apply', '--host', 'copilot')[1])
        put(dest/'runtime.mjs', 'locally customized')
        self.assertIn('receipt does not match', self.invoke('--apply', '--host', 'copilot')[1])
        self.assertEqual((dest/'runtime.mjs').read_text(), 'locally customized')

    def test_build_check_failure_stops_all_hosts_before_changes(self):
        cu = self.make_copied('cursor')
        put(self.root / 'ui/build.py', 'raise SystemExit(12)')
        code, out = self.invoke('--host', 'cursor', '--apply')
        self.assertEqual(code, 1, out)
        self.assertIn('UI: FAILED', out)
        self.assertEqual((cu / 'panel.html').read_text(), 'old html')

    @not_on_windows
    def test_each_host_is_reported_and_failure_exit_is_nonzero(self):
        self.make_copied('cursor')
        with patch.object(update, 'run_json', side_effect=update.Failed('tested CLI command exited 22')):
            code, out = self.invoke('--apply', '--host', 'claude', '--host', 'cursor')
        self.assertEqual(code, 1, out)
        self.assertIn('claude: FAILED', out)
        self.assertIn('22', out)
        self.assertIn('cursor: UPDATED', out)

    def claude_responses(self):
        src = self.root / 'hosts/claude-code'
        put(src / '.claude-plugin/marketplace.json', {'name': 'agent-msg-delivery', 'plugins': [
            {'name': 'agent-inbox', 'source': './agent-inbox'}]})
        put(src / 'agent-inbox/.claude-plugin/plugin.json', {'name': 'agent-inbox', 'version': '0.9.2'})
        installed = {'id': update.PLUGIN, 'enabled': False, 'scope': 'user', 'version': '0.9.1'}
        market = {'name': 'agent-msg-delivery', 'source': 'directory', 'path': str(src), 'installLocation': str(src)}
        return [installed], [market]

    @not_on_windows
    def test_claude_rejects_nonlocal_marketplace_or_project_scope(self):
        installed, market = self.claude_responses()
        market[0]['path'] = str(self.home / 'other')
        with patch.object(update, 'run_json', side_effect=(installed, market)) as cli:
            self.assertIn('SKIPPED', self.invoke('--apply', '--host', 'claude')[1])
            self.assertEqual(cli.call_count, 2)
            self.assertFalse(any('update' in x.args[0] for x in cli.call_args_list))
        installed[0]['scope'] = 'project'
        with patch.object(update, 'run_json', return_value=installed) as cli:
            self.assertIn('SKIPPED', self.invoke('--apply', '--host', 'claude')[1])
            self.assertEqual(cli.call_count, 1)

    @not_on_windows
    def test_claude_preserves_disabled_user_scope_through_official_cli(self):
        installed, market = self.claude_responses()
        final = [dict(installed[0], version='0.9.2')]
        with patch.object(update, 'run_json', side_effect=(installed, market, installed, market, {'outcome': 'ok', 'newVersion': '0.9.2'}, final)) as cli:
            status, out = self.invoke('--apply', '--host', 'claude')
        self.assertEqual(status, 0, out)
        self.assertIn('claude: UPDATED', out)
        self.assertEqual(cli.call_args_list[4].args[0], ('claude', 'plugin', 'update', update.PLUGIN, '--scope', 'user', '--json'))

    def make_claude_mirror(self):
        installed, _ = self.claude_responses()
        source = self.root / 'hosts/claude-code/agent-inbox'
        market = self.home / 'local-mirror'
        plugin = market / 'agent-inbox'
        catalog = market / '.claude-plugin/marketplace.json'
        put(catalog, {'name': 'agent-msg-delivery-local', 'owner': {'name': 'Agent Msg Delivery'}, 'plugins': [
            {'name': 'agent-inbox', 'source': './agent-inbox'}]})
        for folder in (source, plugin):
            for f in ('bin/inbox_bridge.py', 'types/index.d.ts', 'hooks/register.tsx'):
                put(folder / f, 'new' if folder == source else 'old')
            put(folder / 'hooks/hooks.json', {'modules': ['./register.tsx']})
        put(plugin / '.claude-plugin/plugin.json', {'name': 'agent-inbox', 'version': '0.9.1'})
        installed = [dict(installed[0], id='agent-inbox@agent-msg-delivery-local',
                          readFromFolder=str(plugin), folderVersion='0.9.1')]
        markets = [{'name': 'agent-msg-delivery-local', 'source': 'directory', 'path': str(market), 'installLocation': str(market)}]
        return plugin, catalog, installed, markets

    @not_on_windows
    def test_explicit_claude_mirror_preserves_identity_and_custom_files(self):
        plugin, catalog, installed, markets = self.make_claude_mirror()
        catalog_before = catalog.read_bytes()
        put(plugin / 'other.json', {'configuration': 'not updater owned'})
        final = [dict(installed[0], version='0.9.2', folderVersion='0.9.2')]
        args = ('--host', 'claude', '--claude-source', str(plugin))
        with patch.object(update, 'run_json', side_effect=(installed, markets)) as cli:
            status, out = self.invoke(*args)
            self.assertEqual(status, 0, out)
            self.assertIn('WOULD UPDATE', out)
            self.assertEqual(cli.call_count, 2)
        self.assertEqual((plugin / 'hooks/register.tsx').read_text(), 'old')
        with patch.object(update, 'run_json', side_effect=(installed, markets, installed, markets,
                                                           {'outcome': 'ok', 'newVersion': '0.9.2'}, final)) as cli:
            status, out = self.invoke(*args, '--apply')
            self.assertEqual(status, 0, out)
            self.assertIn('agent-inbox@agent-msg-delivery-local', cli.call_args_list[4].args[0])
        self.assertIn('claude: UPDATED', out)
        self.assertEqual((plugin / 'hooks/register.tsx').read_text(), 'new')
        self.assertEqual(catalog.read_bytes(), catalog_before)
        self.assertEqual(json.loads((plugin / 'other.json').read_text())['configuration'], 'not updater owned')

    @not_on_windows
    def test_claude_mirror_cli_failure_restores_original_assets(self):
        plugin, catalog, installed, markets = self.make_claude_mirror()
        original = catalog.read_bytes()
        replies = (installed, markets, installed, markets, update.Failed('CLI failure'))
        with patch.object(update, 'run_json', side_effect=replies):
            code, out = self.invoke('--apply', '--host', 'claude', '--claude-source', str(plugin))
        self.assertEqual(code, 1, out)
        self.assertIn('Plugin files restored', out)
        self.assertEqual((plugin / 'hooks/register.tsx').read_text(), 'old')
        self.assertEqual(catalog.read_bytes(), original)
        self.assertTrue(update.TreeUpdate(plugin).journal.is_dir())

    @not_on_windows
    def test_explicit_claude_mirror_with_custom_hooks_is_not_updated(self):
        plugin, _, installed, markets = self.make_claude_mirror()
        put(plugin / 'hooks/hooks.json', {'modules': ['./custom.tsx']})
        with patch.object(update, 'run_json', side_effect=(installed, markets)) as cli:
            status, out = self.invoke('--host', 'claude', '--claude-source', str(plugin), '--apply')
            self.assertEqual(status, 0, out)
            self.assertIn('custom hook registration', out)
            self.assertEqual(cli.call_count, 2)
        self.assertEqual((plugin / 'hooks/register.tsx').read_text(), 'old')

    def codex_responses(self, same=True):
        stage = self.home / '.agent-msg-delivery/codex-marketplace'
        plug = stage / 'plugins/agent-inbox'
        cache = self.home / '.codex/plugins/cache/agent-msg-delivery/agent-inbox/0.6.0'
        source = self.root / 'hosts/codex/plugins/agent-inbox'
        put(stage / '.agents/plugins/marketplace.json', {'name': 'agent-msg-delivery', 'plugins': [
            {'name': 'agent-inbox', 'source': {'source': 'local', 'path': './plugins/agent-inbox'}}]})
        for p, v in ((plug, '0.6.0'), (cache, '0.6.0'), (source, '0.6.0' if same else '0.6.1')):
            put(p / '.codex-plugin/plugin.json', {'name': 'agent-inbox', 'version': v, 'mcpServers': './.mcp.json'})
            for name in ('server.py', 'inbox_impl.py', 'panel.html'):
                put(p / name, 'new' if p == source else 'old')
        for name in ('inbox_store.py', 'notify.py', 'relay_client.py'):
            put(self.root / 'core' / name, 'new core')
        conf = {'mcpServers': {'inbox_probe': {'command': '/usr/bin/python3', 'args': ['./server.py', '--mcp'],
                 'cwd': '.', 'env': {'AGENT_INBOX_RUNTIME': '/custom/inbox', 'AGENT_INBOX_STORE_CODE': '/custom/code'}}}}
        for p in (plug, cache):
            put(p / '.mcp.json', conf)
        row = {'pluginId': update.PLUGIN, 'installed': True, 'enabled': True, 'version': '0.6.0',
               'source': {'source': 'local', 'path': str(plug)},
               'marketplaceSource': {'sourceType': 'local', 'source': str(stage)}}
        return plug, cache, {'installed': [row]}

    def test_codex_same_version_refreshes_cache_and_preserves_exact_mcp(self):
        plug, cache, inv = self.codex_responses()
        config = (cache / '.mcp.json').read_bytes()
        invoked = []
        def cli(command, _cwd):
            invoked.append(command)
            if 'add' not in command:
                return inv
            for path in plug.rglob('*'):
                if path.is_file():
                    out = cache / path.relative_to(plug)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, out)
            return {'pluginId': update.PLUGIN, 'version': '0.6.0', 'installedPath': str(cache)}
        with patch.object(update, 'run_json', side_effect=cli):
            status, out = self.invoke('--apply', '--host', 'codex')
        self.assertEqual(status, 0, out)
        self.assertIn('codex: UPDATED', out)
        self.assertEqual(len(invoked), 4)
        self.assertEqual((cache / 'panel.html').read_text(), 'new')
        self.assertEqual((cache / '.mcp.json').read_bytes(), config)
        self.assertEqual((plug / '.mcp.json').read_bytes(), config)

    @unittest.skipUnless(os.name == 'nt', 'only Windows locks a folder that a program works in')
    def test_codex_open_on_windows_is_reported_before_anything_changes(self):
        plug, cache, inv = self.codex_responses()
        inv['installed'][0]['marketplaceSource']['source'] = '\\\\?\\' + str(plug.parents[1])
        running = subprocess.Popen([sys.executable, '-c', 'print(1, flush=True); input()'], cwd=cache,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            running.stdout.readline()
            with patch.object(update, 'run_json', return_value=inv) as cli:
                status, out = self.invoke('--apply', '--host', 'codex')
        finally:
            running.communicate(b'\n')
        self.assertIn('Quit Codex completely', out)
        self.assertFalse([c for c in cli.call_args_list if 'add' in c.args[0]])
        self.assertEqual(((plug / 'panel.html').read_text(), (cache / 'panel.html').read_text()), ('old', 'old'))
        self.assertEqual([p.name for p in cache.parent.iterdir()], [cache.name])
        self.assertFalse(update.TreeUpdate(plug).journal.exists())

    def test_codex_cli_failure_restores_stage_and_partial_new_cache(self):
        plug, cache, inv = self.codex_responses(same=False)
        config = (cache / '.mcp.json').read_bytes()
        new_cache = cache.with_name('0.6.1')

        def cli(command, _cwd):
            if 'add' not in command:
                return inv
            self.assertEqual((plug / 'panel.html').read_text(), 'new')
            put(new_cache / 'panel.html', 'partially copied')
            put(cache / 'panel.html', 'partially changed')
            raise update.Failed('CLI failed after changing cache')

        with patch.object(update, 'run_json', side_effect=cli):
            status, out = self.invoke('--apply', '--host', 'codex')
        self.assertEqual(status, 1, out)
        self.assertIn('Plugin files restored', out)
        self.assertEqual((plug / 'panel.html').read_text(), 'old')
        self.assertEqual((cache / 'panel.html').read_text(), 'old')
        self.assertEqual((cache / '.mcp.json').read_bytes(), config)
        self.assertFalse(new_cache.exists())
        self.assertTrue(update.TreeUpdate(plug).journal.is_dir())

    def test_codex_skips_disabled_and_different_installed_mcp(self):
        plug, cache, inv = self.codex_responses()
        inv['installed'][0]['enabled'] = False
        with patch.object(update, 'run_json', return_value=inv) as cli:
            self.assertIn('disabled', self.invoke('--host', 'codex', '--apply')[1])
            self.assertEqual(cli.call_count, 1)
        inv['installed'][0]['enabled'] = True
        put(cache / '.mcp.json', {'custom': True})
        with patch.object(update, 'run_json', return_value=inv) as cli:
            self.assertIn('configuration differ', self.invoke('--host', 'codex', '--apply')[1])
            self.assertEqual(cli.call_count, 1)
        self.assertEqual((plug / 'panel.html').read_text(), 'old')

    def test_codex_refuses_enable_state_or_mcp_changes_before_writing_assets(self):
        plug, cache, inv = self.codex_responses()
        disabled = {'installed': [dict(inv['installed'][0], enabled=False)]}
        with patch.object(update, 'run_json', side_effect=(inv, disabled)) as cli:
            code, out = self.invoke('--apply', '--host', 'codex')
            self.assertEqual(code, 1, out)
            self.assertIn('enabled state changed', out)
            self.assertEqual(cli.call_count, 2)
        def mutated(command, _cwd):
            if mutated.calls == 1:
                put(cache / '.mcp.json', {'local edit': True})
            mutated.calls += 1
            return inv
        mutated.calls = 0
        with patch.object(update, 'run_json', side_effect=mutated):
            code, out = self.invoke('--apply', '--host', 'codex')
            self.assertEqual(code, 1, out)
            self.assertIn('MCP configuration changed', out)
        self.assertEqual((plug / 'panel.html').read_text(), 'old')

    def test_all_desktop_installers_preserve_userdata_and_fresh_install_uses_recorded_inbox(self):
        ac = self.home / '.agent-msg-delivery'
        recorded = self.home / 'recorded-inbox'
        custom = self.home / 'existing-custom-inbox'
        put(ac / 'inbox-location', str(recorded) + '\n')
        for filename in ('inbox_store.py', 'relay_client.py'):
            put(ac / 'core' / filename, (update.ROOT / 'core' / filename).read_text(encoding='utf-8'))
        env = {**os.environ, 'AGENT_MSG_DELIVERY_HOME': str(ac), 'PYTHONDONTWRITEBYTECODE': '1'}
        for key in ('AGENT_INBOX_RUNTIME', 'POC_RUNTIME_DIR'):
            env.pop(key, None)
        for host, declarations in {
            'cursor': ('hooks/hooks.json', 'mcp.json'),
            'antigravity': ('hooks.json', 'sidecars/inbox/sidecar.json'),
            'codex': ('.agents/plugins/marketplace.json', 'plugins/agent-inbox/.mcp.json'),
        }.items():
            with self.subTest(host=host):
                dest = ac / 'codex-marketplace' if host == 'codex' else self.home / (host + ' plugin')
                cmd = [sys.executable, str(update.ROOT / 'hosts' / host / 'install.py')]
                cmd += ['--home', str(ac)] if host == 'codex' else ['--dest', str(dest)]
                for run in ('fresh', 'rerun'):
                    done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=12)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    config = dest / (declarations[-1] if host == 'codex' else 'config.json')
                    doc = json.loads(config.read_text())
                    path = doc['mcpServers']['inbox_probe']['env'] if host == 'codex' else doc
                    key = 'AGENT_INBOX_RUNTIME' if host == 'codex' else 'runtime'
                    self.assertEqual(path[key], str(recorded if run == 'fresh' else custom))
                    if run == 'fresh':
                        path[key] = str(custom)
                        path['kept'] = 'custom config'
                        put(config, doc)
                        for rel in declarations:
                            p = dest / rel
                            value = json.loads(p.read_text())
                            put(p, dict(value, retained='custom declaration'))
                        put(dest / 'keep.txt', 'keep this file')
                        preserved = {f: f.read_bytes() for f in [config, *(dest / x for x in declarations), dest / 'keep.txt']}
                    else:
                        self.assertTrue(all(f.read_bytes() == old for f, old in preserved.items()))

    def test_missing_ui_builder_stops_all_operations(self):
        (self.root / 'ui/build.py').unlink()
        with patch.object(update, 'run_json') as cli:
            status, out = self.invoke('--host', 'claude', '--apply')
        self.assertEqual(status, 1, out)
        self.assertIn('Missing or linked ui/build.py', out)
        cli.assert_not_called()

    def test_codex_wont_modify_legacy_poc_or_remote_mirror(self):
        poc = self.home / '.codex/plugins/cache/desktop-widget-poc/desktop-inbox-probe'
        put(poc / 'do-not-touch', 'legacy')
        with patch.object(update, 'run_json') as cli:
            self.assertIn('proof-of-concept', self.invoke('--apply', '--host', 'codex')[1])
            cli.assert_not_called()
        self.assertEqual((poc / 'do-not-touch').read_text(), 'legacy')
        _, _, inv = self.codex_responses()
        inv['installed'][0]['marketplaceSource']['sourceType'] = 'git'
        with patch.object(update, 'run_json', return_value=inv) as cli:
            self.assertIn('unrecognized marketplace', self.invoke('--apply', '--host', 'codex')[1])
            self.assertEqual(cli.call_count, 1)

    def make_dsh(self, use_mirror=True):
        src = self.root / 'hosts/dsh'
        loc = self.home / 'custom-dsh' if use_mirror else src
        profile = self.home / '.dsh/profiles/work'
        man = {'name': 'dsh-agent-inbox', 'version': '0.2.1'}
        put(src / 'package.json', man)
        for f in ('lib/index.js', 'lib/client.js', 'bin/inbox_bridge.py', 'locale/en.json', 'icon.svg', 'README.md', 'LICENSE'):
            put(src / f, 'new ' + f)
        if use_mirror:
            put(loc / 'package.json', dict(man, version='0.2.0'))
            put(loc / 'lib/index.js', 'old')
            put(loc / 'cordis.patch.yml', 'configured patch')
        put(profile / 'package.json', {'dependencies': {'dsh-agent-inbox': 'link:' + str(loc)}})
        p = profile / 'node_modules/dsh-agent-inbox'
        p.parent.mkdir()
        p.symlink_to(loc, target_is_directory=True)
        return loc, profile

    @not_on_windows
    def test_dsh_checkout_link_requires_no_writes(self):
        _, profile = self.make_dsh(False)
        self.env.update({'DSH_PROFILE': 'work', 'DSH_PROFILE_DIR': str(profile)})
        self.assertIn('links to this checkout already', self.invoke('--apply', '--host', 'dsh')[1])

    @not_on_windows
    def test_dsh_explicit_link_mirror_preserves_bundle_patch_and_profile(self):
        loc, profile = self.make_dsh()
        data = (profile / 'package.json').read_bytes()
        self.assertIn('SKIPPED', self.invoke('--apply', '--host', 'dsh', '--dsh-profile', 'work')[1])
        self.assertEqual((loc / 'lib/index.js').read_text(), 'old')
        args = ('--host', 'dsh', '--dsh-profile', 'work', '--dsh-source', str(loc))
        self.assertIn('WOULD UPDATE', self.invoke(*args)[1])
        self.assertEqual((loc / 'lib/index.js').read_text(), 'old')
        code, out = self.invoke(*args, '--apply')
        self.assertEqual(code, 0, out)
        self.assertIn('dsh: UPDATED', out)
        self.assertEqual((loc / 'lib/index.js').read_text(), 'new lib/index.js')
        self.assertEqual((loc / 'cordis.patch.yml').read_text(), 'configured patch')
        self.assertEqual((profile / 'package.json').read_bytes(), data)

    def test_dsh_packed_copy_never_removed_or_reinstalled(self):
        loc, profile = self.make_dsh()
        put(profile / 'package.json', {'dependencies': {'dsh-agent-inbox': 'file:' + str(loc)}})
        code, out = self.invoke('--apply', '--host', 'dsh', '--dsh-profile', 'work', '--dsh-source', str(loc))
        self.assertEqual(code, 0, out)
        self.assertIn('SKIPPED', out)
        self.assertEqual((loc / 'lib/index.js').read_text(), 'old')


if __name__ == '__main__':
    unittest.main()
