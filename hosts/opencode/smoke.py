#!/usr/bin/env python3
"""Verify an actual OpenCode CLI in a disposable project, without a model call."""
import argparse
import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from install import SERVER_KEY, Store, apply_plan, plan


def verify(cli, root):
    project, home, runtime = (root / name for name in ('project', 'home', 'inbox'))
    project.mkdir()
    home.mkdir()
    update = plan(project, runtime, 'opencode-smoke')
    apply_plan(update)
    store = Store(runtime)
    own = store.add('smoke', 'Synthetic OpenCode marker', to=update.mailbox)
    unaddressed = store.add('smoke', 'Synthetic unaddressed marker')
    password = secrets.token_urlsafe(24)
    env = {'HOME': str(home), 'USERPROFILE': str(home), 'PATH': os.environ['PATH'],
           'PYTHONDONTWRITEBYTECODE': '1', 'OPENCODE_PASSWORD': password,
           'OPENCODE_DISABLE_AUTOUPDATE': '1', 'OPENCODE_DISABLE_EXTERNAL_SKILLS': '1',
           'OPENCODE_DISABLE_LSP_DOWNLOAD': '1', 'OPENCODE_DISABLE_MODELS_FETCH': '1'}
    env.update({f'XDG_{k.upper()}_HOME': str(home / k) for k in ('config', 'cache', 'data', 'state')})
    command = update.config['mcp']['servers'][SERVER_KEY]['command']
    calls = [
        {'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
        {'method': 'tools/list'},
        {'method': 'tools/call', 'params': {'name': 'agent_msg_list', 'arguments': {}}},
        {'method': 'tools/call', 'params': {'name': 'agent_msg_read', 'arguments': {'id': own['id']}}},
    ]
    stdin = '\n'.join(json.dumps(dict(call, jsonrpc='2.0', id=i)) for i, call in enumerate(calls, 1)) + '\n'
    check = subprocess.run(command, input=stdin, text=True, capture_output=True, check=True, timeout=10, env=env, cwd=project)
    responses = {item['id']: item['result'] for item in map(json.loads, check.stdout.splitlines())}
    assert {item['name'] for item in responses[2]['tools']} == {'agent_msg_list', 'agent_msg_read', 'agent_msg_view', 'agent_msg_message', 'agent_msg_team', 'agent_msg_settings', 'agent_msg_action', 'agent_msg_open', 'agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto'}
    listing = json.loads(responses[3]['content'][0]['text'])
    message = json.loads(responses[4]['content'][0]['text'])['message']
    assert [row['id'] for row in listing['messages']] == [own['id']], 'mailbox scope check failed'
    assert message['body'] == 'Synthetic OpenCode marker' and message['id'] != unaddressed['id']
    assert store.pull_waiting(update.mailbox, 'opencode')[1][0]['id'] == own['id'], 'reading changed pending state'
    print('Shared MCP: initialize, tool discovery, scoped synthetic read and unchanged pending state passed.')

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    query = '?' + urllib.parse.urlencode({'location[directory]': str(project)})
    auth = 'Basic ' + base64.b64encode(('opencode:' + password).encode()).decode('ascii')
    # No model turns, no live background service, and no runtime registration API.
    host = subprocess.Popen([str(cli), 'serve', '--hostname', '127.0.0.1', '--port', str(port)],
                            cwd=project, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and host.poll() is None:
            try:
                request = urllib.request.Request(base + '/api/mcp' + query, headers={'Authorization': auth})
                with urllib.request.urlopen(request, timeout=1) as response:
                    servers = json.load(response)['data']
                if any(item['name'] == SERVER_KEY and item['status']['status'] == 'connected' for item in servers):
                    break
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError('isolated OpenCode did not report the configured MCP server as connected')
        result = subprocess.run([str(cli), 'mcp', 'list', '--server', base], cwd=project, env=env,
                                text=True, capture_output=True, check=True, timeout=15)
        assert any(SERVER_KEY in line and 'connected' in line for line in result.stdout.splitlines()), result.stdout
        print(f'Actual OpenCode v2: project config connected via GET /api/mcp and CLI: {result.stdout.strip()}')
    finally:
        if host.poll() is None:
            host.terminate()
            try:
                host.wait(timeout=3)
            except subprocess.TimeoutExpired:
                host.kill()
                host.wait(timeout=3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli', required=True, type=Path, help='path to a trusted installed OpenCode v2 CLI')
    args = parser.parse_args()
    cli = args.cli.expanduser().resolve()
    if not cli.is_file():
        parser.error('--cli must point to an installed binary')
    with tempfile.TemporaryDirectory(prefix='agent-msg-opencode-smoke-') as temp:
        verify(cli, Path(temp).resolve())


if __name__ == '__main__':
    main()
