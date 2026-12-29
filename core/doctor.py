#!/usr/bin/env python3
"""Check this machine's Agent Msg Delivery setup and say what to run next. Reads only; changes nothing.

    python3 core/doctor.py            # from the repository (can compare the installed core with it)
    python3 ~/.agent-msg-delivery/core/doctor.py
    python3 core/doctor.py --json     # for agents: [{"check", "status", "detail", "fix", "who"}]
    python3 core/doctor.py --offline  # skip the relay (no network)

status: ok, todo (something to set up), warn (works, but worth fixing), fail (broken), info.
who: "agent" when an agent can run the fix itself, "person" when only a person can (an account, a sign-in,
a click in an app), "ask" when the agent should ask the person first (a name, a choice).
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True  # Diagnostic invocations do not create files in the install.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
REPO = HERE.parent if (HERE.parent / 'hosts').is_dir() and (HERE / 'install.py').exists() else None
CORE_FILES = ('inbox_store.py', 'send.py', 'notify.py', 'relay_client.py', 'connector.py', 'autostart.py', 'doctor.py',
              'cli_encoding.py', 'onboarding.py', 'connector_health.py', 'health_watch.py', 'local_forward.py',
              'relay_socket.py', 'watchdog.py', 'codex_headless.py', 'perplexity_cli.py', 'observe.py', 'connect.py')
WIN = os.name == 'nt'
PY = 'python' if WIN else 'python3'
APPS = Path(os.environ.get('AGENT_MSG_DELIVERY_APPS_DIR') or '/Applications')  # macOS apps (another folder for tests)


def repo(path):
    return str(REPO / path) if REPO else '<agent-msg-delivery repository>/%s' % path


def check(results, name, status, detail, fix=None, who='agent'):
    results.append({'check': name, 'status': status, 'detail': detail, 'fix': fix, 'who': who if fix else None})


def version(v):
    return [int(x) if x.isdigit() else 0 for x in str(v).split('.')]


def claude_executable(win=WIN, env=None):
    """Find the CLI on PATH, or a Windows Claude Desktop bundled executable."""
    command = shutil.which('claude')
    if command or not win:
        return command
    env = os.environ if env is None else env
    appdata = env.get('LOCALAPPDATA')
    if not appdata:
        return None
    candidates = [path for path in (Path(appdata) / 'Claude-Data').glob('claude_*/claude-code/*/*/claude.exe') if path.is_file()]
    winner = max(candidates, key=lambda path: (version(path.parents[1].name), version(path.parent.name), str(path)), default=None)
    return str(winner) if winner is not None else None


def perplexity(cli, offline=False, timeout=20):
    """What is missing until Perplexity can take messages: (status, detail, fix, who). Its plugins are in the account, so its
    CLI has to say what is there. Nothing it prints is shown: that has the account's email in it."""
    import subprocess
    import perplexity_cli

    def ask(*args):
        try:
            r = subprocess.run(cli + list(args) + ['--json'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=timeout, env=perplexity_cli.environment(),
                               **({'creationflags': subprocess.CREATE_NO_WINDOW} if WIN else {}))
            data = json.loads(r.stdout.decode('utf-8', 'replace'))
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
        return data if isinstance(data, dict) else {}

    if offline:
        return 'info', 'its CLI is here (sign-in and plugin not checked: --offline)', None, 'agent'
    skills = ask('computer', 'skills')
    if skills.get('code') == 'sign_in_required':
        return 'todo', 'its CLI is here, but not signed in (a sign-in ends after 30 days)', 'the person runs: perplexity login', 'person'
    if not isinstance(skills.get('skills'), list):
        return 'warn', 'its CLI does not say which plugins the account has', 'perplexity doctor', 'agent'
    device = ask('device', 'status').get('state')
    if device not in ('connected', 'offline'):
        return ('todo', 'signed in, but Perplexity may not use this computer, so its sessions cannot answer',
                'the person runs: perplexity connect -C <work folder>', 'person')
    if not any(isinstance(s, dict) and str(s.get('name')).split(':')[-1] == 'agent-inbox' for s in skills['skills']):
        return ('todo', 'connected, but the plugin is not in the account',
                '%s "%s"   (then the person uploads the file in Perplexity, under Plugins)' % (PY, repo('hosts/perplexity/install.py')),
                'agent')
    if device == 'offline':     # it does not come back after a restart; sessions in the desktop app work without it (2026-12-29)
        return ('warn', "the CLI's own connection to this computer is off, as after a restart; sessions can still work while the "
                'Perplexity app is open', 'the person runs: perplexity device restore', 'person')
    return 'ok', 'signed in, this computer connected, plugin in the account', None, 'agent'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_checks(offline=False):
    out = []
    import relay_client
    home = relay_client.home()
    core = home / 'core'
    c = '%s "%s"' % (PY, core / 'connector.py')

    # --- the basics ------------------------------------------------------------------------------------------
    v = sys.version_info
    check(out, 'python', 'ok' if v >= (3, 7) else 'fail', '%d.%d.%d at %s' % (v[0], v[1], v[2], sys.executable),
          None if v >= (3, 7) else 'install Python 3.7 or newer (python.org, or brew install python)', 'person')
    check(out, 'git', 'ok' if shutil.which('git') else 'warn', shutil.which('git') or 'not found (needed to update)',
          None if shutil.which('git') else 'install git (git-scm.com, or xcode-select --install on macOS)', 'person')

    missing = [f for f in CORE_FILES if not (core / f).exists()]
    if missing:
        check(out, 'core', 'todo', 'not installed in %s (missing %s)' % (core, ', '.join(missing)),
              '%s "%s"' % (PY, repo('core/install.py')))
    elif REPO and any(digest(core / f) != digest(HERE / f) for f in CORE_FILES if (HERE / f).exists()):
        check(out, 'core', 'warn', 'installed in %s, older than this repository' % core, '%s "%s"' % (PY, repo('core/install.py')))
    else:
        check(out, 'core', 'ok', 'installed in %s' % core)

    # --- the inbox -------------------------------------------------------------------------------------------
    import inbox_store
    from health_watch import snapshot
    runtime = Path(inbox_store.default_runtime())
    view = snapshot(runtime, home)
    state_status, queue_status = view['state']['status'], view['inbox']['status']
    if not runtime.is_dir():
        check(out, 'inbox', 'todo', '%s: not created yet' % runtime, '%s "%s"' % (PY, repo('core/install.py')))
    elif state_status in ('ok', 'uninitialized') and queue_status in ('ok', 'uninitialized'):
        check(out, 'inbox', 'ok', '%s: %d sessions, %d messages waiting' %
              (runtime, len(view['sessions']), view['inbox'].get('pending', 0)))
        for session in sorted(view['sessions'], key=lambda row: (-(row['oldestPendingSeconds'] or 0), -(row['pending'] or 0)))[:10]:
            if session['pending']:
                age = session['oldestPendingSeconds']
                check(out, 'inbox backlog', 'info', '%s: %d pending; oldest %s; Auto %s' %
                      (session['name'] or '(unnamed)', session['pending'], '%ds ago' % age if age is not None else 'unknown age', session['auto']))
        from health_watch import connections
        for name, link, waiting in connections(runtime):
            if waiting and link == 'address':
                check(out, 'not connected', 'warn', '%s is only an address: %d message(s) wait there and enter no conversation'
                      % (name, waiting), '%s connect %s --take-over   (inside the conversation it is meant for)' % (c, name))
            elif link == 'checking':
                check(out, 'not connected', 'warn', 'the check message has not entered the conversation %s yet' % name,
                      '%s connect %s   (inside it; says what is missing)' % (c, name))
    else:
        check(out, 'inbox', 'fail', 'state.json: %s; inbox.json: %s (not modified)' % (state_status, queue_status),
              'inspect connector.py health before making any recovery changes')

    # --- the relays (spaces) -----------------------------------------------------------------------------------
    spaces = relay_client.load_spaces(migrate=False)  # reads only, like everything here
    multi = len(spaces) > 1
    if not spaces:
        check(out, 'relay', 'info', 'not joined: sessions on this machine can message each other, other machines not yet',
              'to join: ask a master or admin of the relay for an invite and follow it (docs/agent-setup.md, step 4)', 'person')
    for cfg in spaces:
        label = 'relay %s' % cfg['space'] if multi else 'relay'
        if offline:
            check(out, label, 'info', 'joined %s as %s (not checked: --offline)' % (cfg['url'], cfg['device']))
            continue
        try:
            client = relay_client.RelayClient.for_space(cfg, timeout=10)
            relay_version = client.health().get('version')
            me = client.me()
            role = me.get('role') or ('admin' if me.get('admin') else 'member')
            check(out, label, 'ok', '%s (version %s) as %s, %s%s' % (cfg['url'], relay_version, me['device'], role,
                  ', display name "%s"' % me['displayName'] if me.get('displayName') else ''))
            if not me.get('displayName'):
                check(out, 'display name' + (' %s' % cfg['space'] if multi else ''), 'todo',
                      'other machines see only "%s"' % me['device'],
                      '%s set-name "<a name the user recognises>"%s' % (c, ' --space %s' % cfg['space'] if multi else ''), 'ask')
        except relay_client.RelayError as error:
            code = error.status if type(error.status) is int else None
            check(out, label, 'fail', 'Relay check failed (HTTP %d)' % code if code is not None else 'Relay network check failed',
                  'check the configured Relay and authorization; do not automatically rejoin' if code in (401, 403) else
                  'check the network and Relay', 'person')

    # --- the connector ---------------------------------------------------------------------------------------
    if not spaces:
        import autostart
        up, installed = autostart.running(home), autostart.target_path().exists()
        check(out, 'connector', 'ok' if up and installed else 'todo',
              'running, and starts at login' if up and installed else '%s: without it, Auto does not reach a Claude session '
              'that its app stopped, or a Codex conversation without an open panel' % (
                  'runs now, but not after a restart' if up else 'not running'),
              None if up and installed else '%s autostart install' % c)
    if spaces:
        import autostart
        pid = autostart.running(home)
        installed = autostart.target_path().exists()
        process_detail = 'running (pid %d)' % pid if pid and pid > 0 else (
            'connector lock held; process ID unavailable' if pid else 'not running: messages from other machines wait on the relay')
        check(out, 'connector', 'ok' if pid and pid > 0 else 'info' if pid else 'todo', process_detail,
              None if pid else '%s autostart install' % c)
        check(out, 'autostart', 'ok' if installed else 'todo',
              'starts at login (%s)' % autostart.target_path() if installed else 'not installed: the connector stops at a restart',
              None if installed else '%s autostart install' % c)
        if state_status == 'ok':
            desk = view.get('defaultFrontDesk')
            check(out, 'front desk', 'ok' if desk else 'todo',
                  '%s (default for Spaces without their own front desk)' % desk if desk else 'no default front desk',
                  None if desk else '%s front-desk <your session>' % c)
            for cfg in spaces:
                sp = cfg['space']
                detail = view['spaces'].get(sp, {})
                shared = [s['name'] for s in view['sessions'] if s['spaces'].get(sp, {}).get('eligibleForPublication') and
                          s['spaces'][sp]['visibility'] == 'shared']
                known = detail.get('publication') == 'local_policy_only'
                check(out, 'shared sessions' + (' %s' % sp if multi else ''), 'info',
                      (', '.join(shared) or 'none eligible for local publication') if known else 'local Space configuration not synchronized',
                      None if shared or not known else '%s share <session>%s   (only the ones the user wants reachable)' %
                      (c, ' --space %s' % sp if multi else ''), 'ask')
            if multi:
                both = [s['name'] for s in view['sessions'] if s['name'] and
                        sum(v['visibility'] == 'shared' for v in s['spaces'].values()) > 1]
                if both:
                    check(out, 'shared twice', 'warn', '%s shared in more than one space' % ', '.join(both),
                          '%s share <session> --space <space> --off   (if that was not meant)' % c, 'ask')

    # --- apps on this machine --------------------------------------------------------------------------------
    hdir = Path.home()
    claude = claude_executable()
    if claude:
        claude_cmd = ('& ' if WIN else '') + '"%s"' % claude
        found = list((hdir / '.claude' / 'plugins' / 'cache').glob('*/agent-inbox/*'))
        newest = max((p.name for p in found), key=version) if found else None
        want = None
        if REPO:
            try:
                want = json.loads((REPO / 'hosts/claude-code/agent-inbox/.claude-plugin/plugin.json').read_text())['version']
            except (OSError, ValueError, KeyError):
                pass
        def setup_commands(first, second):
            return f'{claude_cmd} {first}; if ($LASTEXITCODE -eq 0) {{ {claude_cmd} {second} }}' if WIN else f'{claude_cmd} {first} && {claude_cmd} {second}'

        if not found:
            check(out, 'Claude Code plugin', 'todo', 'Claude Code found, Agent Msg Inbox not installed',
                  setup_commands('plugin marketplace add "%s"' % repo('hosts/claude-code'),
                                 'plugin install agent-inbox@agent-msg-delivery --scope user'))
        elif want and version(newest) < version(want):
            check(out, 'Claude Code plugin', 'warn', 'installed %s, this repository has %s' % (newest, want),
                  setup_commands('plugin marketplace update agent-msg-delivery', 'plugin update agent-inbox@agent-msg-delivery --scope user'))
        else:
            check(out, 'Claude Code plugin', 'ok', 'installed (newest %s)' % newest)
        if found and not WIN:
            check(out, 'Claude Code sessions', 'info', 'the pane shows in sessions started after the install; mods must be enabled',
                  'restart the Claude Code sessions (and accept "turn on mods" if asked)', 'person')
    codex = shutil.which('codex') or ((APPS / 'Codex.app').exists() and 'Codex.app')
    if codex:
        try:  # Codex lists enabled plugins in its config; only the plugin's own section header is looked at
            text = (hdir / '.codex' / 'config.toml').read_text(encoding='utf-8', errors='replace')
        except OSError:
            text = ''
        import re
        staged = bool(re.search(r'^\[plugins\."(agent-inbox|desktop-inbox-probe)@[^"]+"\]', text, re.M))
        lost = not staged and (hdir / '.codex' / 'plugins' / 'cache' / 'agent-msg-delivery' / 'agent-inbox').is_dir()
        check(out, 'Codex plugin', 'ok' if staged else 'todo',
              'installed' if staged else 'its files are there, but Codex\'s config.toml does not list it any more, so no panel opens'
              if lost else 'Codex found, Agent Msg Inbox not installed',
              None if staged else '%s "%s" --register   (then the person restarts Codex)' % (PY, repo('hosts/codex/install.py')))
    if (hdir / '.cursor').exists() or (APPS / 'Cursor.app').exists():
        done = (hdir / '.cursor' / 'plugins' / 'local' / 'agent-inbox').exists()
        check(out, 'Cursor plugin', 'ok' if done else 'todo',
              'installed' if done else 'Cursor found, Agent Msg Inbox not installed',
              None if done else '%s "%s"   (then the person restarts Cursor)' % (PY, repo('hosts/cursor/install.py')))
    # Antigravity keeps its own data in ~/.gemini/antigravity (~/.gemini alone may be the Gemini CLI's)
    if (hdir / '.gemini' / 'antigravity').exists() or (APPS / 'Antigravity.app').exists() or shutil.which('agy'):
        done = (hdir / '.gemini' / 'config' / 'plugins' / 'agent-inbox').exists()
        check(out, 'Antigravity plugin', 'ok' if done else 'todo', 'copied (the person turns it and its sidecar on in Antigravity)'
              if done else 'Antigravity found, Agent Msg Inbox not installed',
              None if done else '%s "%s"   (then the person turns the plugin and its sidecar on)' % (PY, repo('hosts/antigravity/install.py')))
    import perplexity_cli
    found = perplexity_cli.cli()
    if found:
        check(out, 'Perplexity', *perplexity(found, offline))
    elif (hdir / '.perplexity').exists():
        check(out, 'Perplexity', 'todo', 'Perplexity found, but not its CLI, which carries the messages',
              'the person installs the CLI and signs in: see %s' % repo('hosts/perplexity/README.md'), 'person')
    if shutil.which('dsh'):
        check(out, 'dsh plugin', 'info', 'dsh found; check with: dsh plugin --profile web list',
              'dsh plugin --profile web add "file:%s"' % repo('hosts/dsh'))
    if claude and (shutil.which('codex') or shutil.which('agy')):
        skill = (hdir / '.claude' / 'skills' / 'dispatch-local-agents').exists()
        check(out, 'dispatch skill', 'ok' if skill else 'info', 'installed' if skill else
              'optional: lets Claude Code hand tasks to Codex or agy',
              None if skill else ('xcopy /E /I "%s" "%%USERPROFILE%%\\.claude\\skills\\dispatch-local-agents"' if WIN else
                                  'cp -R "%s" ~/.claude/skills/') % repo('skills/dispatch-local-agents'))
    check(out, 'other apps', 'info', 'not checked here: OpenCode, GitHub Copilot, WorkBuddy, Doubao Work (each folder in hosts/ has a README)')
    if sys.platform == 'darwin':
        tn = shutil.which('terminal-notifier') or Path('/opt/homebrew/bin/terminal-notifier').exists()
        check(out, 'notifications', 'ok' if tn else 'info', 'terminal-notifier found' if tn else
              'optional: macOS banners for new messages', None if tn else 'brew install terminal-notifier')
    return out


MARK = {'ok': 'ok  ', 'todo': 'TODO', 'warn': 'WARN', 'fail': 'FAIL', 'info': '--  '}


def main(argv=None):
    p = argparse.ArgumentParser(description='Check this machine\'s Agent Msg Delivery setup')
    p.add_argument('--json', action='store_true')
    p.add_argument('--offline', action='store_true', help='do not contact the relay')
    opts = p.parse_args(argv)
    results = run_checks(offline=opts.offline)
    if opts.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for r in results:
            print('%s %-20s %s' % (MARK[r['status']], r['check'], r['detail']))
            if r['fix']:
                print('     %-20s %s%s' % ('', '-> ' if r['who'] == 'agent' else '-> [%s] ' % r['who'], r['fix']))
    return 1 if any(r['status'] == 'fail' for r in results) else 0


if __name__ == '__main__':
    from cli_encoding import utf8_stdio
    utf8_stdio()
    sys.exit(main())
