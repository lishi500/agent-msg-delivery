#!/usr/bin/env python3
"""Set up or upgrade the relay on Cloudflare, on Windows, macOS or Linux. Standard library only.

    python3 deploy.py                                   # the first relay: agent-msg-relay
    python3 deploy.py --join my-laptop                  # and join this machine to it (it becomes the master)
    python3 deploy.py --name agent-msg-clientb       # another relay (a space) on the same account
    python3 deploy.py --name agent-msg-clientb --upgrade

It installs wrangler in this folder if it is missing, deploys, makes the admin token, sets it as the ADMIN_TOKEN
secret, and waits until the relay answers with this version. The token stays in ~/.agent-msg-delivery/cloudflare-admin-token
(-<space> for another relay), readable by you only; it is never printed. Safe to run again after a failure.

A person does one thing: signs up for or signs in to Cloudflare, and allows it, on the page this script opens in their
browser. An existing Worker is replaced only with --upgrade; its machines, messages and admin token are kept.
"""
import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import json
from pathlib import Path

import admin

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'core'))
from inbox_store import home_dir  # noqa: E402

HERE = Path(__file__).resolve().parent
DEFAULT_NAME = 'agent-msg-relay'
NODE = (22, 12)
WAIT = 330      # a running relay may keep its old code for a few minutes after a deploy
SIGN_IN_TRIES = 4   # wrangler waits two minutes for the browser; making a new account takes longer


def run(args, **kw):
    """(exit code, output) of a program, its two outputs together."""
    options = dict(cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   env=dict(os.environ, WRANGLER_SEND_METRICS='false', CI='1'))
    options.update(kw if 'input' in kw else dict(kw, stdin=subprocess.DEVNULL))
    done = subprocess.run(args, **options)
    return done.returncode, (done.stdout or b'').decode('utf-8', 'replace')


def wrangler(*args, **kw):
    return run(['node', str(HERE / 'node_modules' / 'wrangler' / 'bin' / 'wrangler.js')] + list(args), **kw)


def need(ok, message):
    if not ok:
        raise SystemExit(message)


def health(url):
    request = urllib.request.Request(url + '/v1/health', headers={'User-Agent': 'agent-msg-admin/0.1'})
    try:
        with urllib.request.urlopen(request, timeout=15) as res:
            return json.loads(res.read()).get('version')
    except (OSError, ValueError):
        return None


def version_here():
    return re.search(r"^const VERSION = '([^']+)'", (HERE / 'src' / 'index.js').read_text(encoding='utf-8'), re.M).group(1)


def token_path(name):
    space = re.sub(r'^agent-msg-', '', name)
    return home_dir() / ('cloudflare-admin-token' + ('' if space == 'relay' else '-' + space))


def token_for(path):
    """The admin token in `path`, made there if there is none."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
            f.write(secrets.token_urlsafe(32))
    token = path.read_text(encoding='utf-8').strip()
    need(token, '%s is empty: remove it and run this again' % path)
    return token


def works(url, token):
    try:
        admin.call(url, token, 'GET', '/v1/admin/devices')
        return True
    except SystemExit:
        return False


def prepare():
    need(shutil.which('node'), 'Node %d.%d or newer is missing: the person installs it from https://nodejs.org' % NODE)
    found = run(['node', '--version'])[1].strip()
    match = re.match(r'v(\d+)\.(\d+)', found)
    need(match and tuple(map(int, match.groups())) >= NODE, 'Node is %s; this needs %d.%d or newer' % ((found,) + NODE))
    if not (HERE / 'node_modules' / 'wrangler').exists():
        npm = shutil.which('npm')       # npm.cmd on Windows: only its full path can be started
        need(npm, 'npm is missing: it comes with Node from https://nodejs.org')
        print('installing wrangler in %s ...' % HERE, flush=True)
        code, out = run([npm, 'ci', '--no-audit', '--no-fund'])
        need(code == 0, 'npm ci failed:\n' + out[-2000:])
    sign_in()


def signed_in():
    code, out = wrangler('whoami')
    return code == 0 and 'not authenticated' not in out


def sign_in():
    """Open Cloudflare's own page for the person, and wait until they allowed it there. Nothing is typed here."""
    if signed_in():
        return
    print('Not signed in to Cloudflare. A page opens in the browser: THE PERSON signs in there (or signs up, it is free) '
          'and clicks Allow.\nIf no page opens, they open the link below themselves. This waits up to %d minutes.'
          % (2 * SIGN_IN_TRIES), flush=True)
    for left in range(SIGN_IN_TRIES - 1, -1, -1):
        start = time.time()
        code, _ = wrangler('login', stdout=None, stderr=None)       # its link must be seen at once
        if code == 0 and signed_in():
            print('signed in to Cloudflare', flush=True)
            return
        if code and time.time() - start < 100:      # refused, or it cannot run here: a new page would not help
            break
        if left:
            print('not signed in yet; a new page opens (the earlier one no longer counts)', flush=True)
    raise SystemExit('Still not signed in to Cloudflare. Run this again when the person is ready, or they run:\n'
                     '    cd "%s"\n    npx wrangler login' % HERE)


def publish(name):
    """wrangler deploy. A new account first needs a workers.dev name. For an agent, wrangler takes the `name` in the
    package.json of the folder it runs in, the same for everyone who uses this script, so only one account in the world
    can have it: then try once more from a folder with a name of its own."""
    code, out = wrangler('deploy', '--name', name)
    if code == 0 or 'Could not automatically register' not in out:
        return code, out
    own = 'agent-msg-' + secrets.token_hex(4)
    print('new Cloudflare account: calling it %s.workers.dev (change it in the dashboard if you like)' % own, flush=True)
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / 'package.json').write_text(json.dumps({'name': own, 'private': True}), encoding='utf-8')
        return wrangler('deploy', '--name', name, '--config', str(HERE / 'wrangler.jsonc'), cwd=folder)


def deploy(name, upgrade):
    code, out = wrangler('deployments', 'list', '--name', name)
    exists = code == 0
    need(exists or 'does not exist' in out or '10007' in out, 'cannot look at the Cloudflare account:\n' + out[-2000:])
    path = token_path(name)
    if exists and not upgrade:
        raise SystemExit('There is already a Worker called %s on this account. If it is your relay, add --upgrade: its '
                         'machines and messages are kept. For a second relay, choose another --name.' % name)
    print('%s %s ...' % ('upgrading' if exists else 'deploying', name), flush=True)
    code, out = publish(name)
    need(code == 0, 'wrangler deploy failed:\n%s\nA new Cloudflare account must open "Workers & Pages" in the dashboard '
         'once, to choose its workers.dev name.' % out[-2000:])
    found = re.search(r'https://%s\.[\w.-]+' % re.escape(name), out)
    need(found, 'deployed, but wrangler did not print the address:\n' + out[-2000:])
    url, want = found.group(0), version_here()

    end = time.time() + WAIT
    while health(url) != want:
        need(time.time() < end, '%s does not answer with version %s yet; run this again with --upgrade later' % (url, want))
        time.sleep(3)
    print('%s answers with version %s' % (url, want), flush=True)

    if exists and not path.exists():
        print('its admin token is not on this machine (%s) and was not changed' % path)
        return url, None
    token = token_for(path)
    if not works(url, token):
        code, out = wrangler('secret', 'put', 'ADMIN_TOKEN', '--name', name, input=token.encode())
        need(code == 0, 'setting ADMIN_TOKEN failed:\n%s\nRun this again with --upgrade.' % out[-2000:].replace(token, '***'))
        end = time.time() + 60
        while not works(url, token):
            need(time.time() < end, 'the relay does not accept the admin token yet; run this again with --upgrade')
            time.sleep(4)
    print('admin token: %s' % path)
    return url, token


def join(url, token, machine, space):
    core = token_path(DEFAULT_NAME).parent / 'core' / 'connector.py'
    need(core.exists(), 'install the core first: core/install.py')
    invite = admin.call(url, token, 'POST', '/v1/admin/invite', {'hours': 1, 'uses': 1})['invite']
    args = [sys.executable, str(core), 'join', '--relay', url, '--invite', invite, '--name', machine]
    code = subprocess.call(args + (['--space', space] if space else []))
    need(code == 0, 'the relay is up, but joining failed (see above)')


def main(argv=None):
    p = argparse.ArgumentParser(description='Set up or upgrade the Agent Msg Delivery relay on Cloudflare')
    p.add_argument('--name', default=DEFAULT_NAME, help='the Worker, one per relay (default: %(default)s)')
    p.add_argument('--upgrade', action='store_true', help='replace the code of an existing relay; its data is kept')
    p.add_argument('--join', metavar='MACHINE', help='also join this machine, under this name')
    p.add_argument('--space', help="with --join: this machine's name for the relay")
    opts = p.parse_args(argv)
    need(re.match(r'^[a-z0-9][a-z0-9-]{0,53}$', opts.name), 'a name has lowercase letters, digits and - only')
    prepare()
    url, token = deploy(opts.name, opts.upgrade)
    if opts.join:
        need(token, 'cannot join without the admin token: ask the master for an invite')
        join(url, token, opts.join, opts.space)
        connector = token_path(DEFAULT_NAME).parent / 'core' / 'connector.py'
        print('next: %s "%s" invite%s   (prints an invitation; show it to the user, who sends it on privately)'
              % ('python' if os.name == 'nt' else 'python3', connector, ' --space ' + opts.space if opts.space else ''))
    elif token:
        print('next: %s "%s" --name %s --upgrade --join <machine name>   (joins this machine; the first one is the master)'
              % ('python' if os.name == 'nt' else 'python3', Path(__file__).resolve(), opts.name))
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
