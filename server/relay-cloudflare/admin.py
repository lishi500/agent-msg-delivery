#!/usr/bin/env python3
"""Admin for the Cloudflare relay (there is no server shell there). Standard library only.

    export AGENT_MSG_DELIVERY_ADMIN_TOKEN=...          # the ADMIN_TOKEN secret you set with `wrangler secret put`
    python3 admin.py --url https://agent-msg-relay.<you>.workers.dev invite [--role member|admin] [--hours 24] [--note ..]
    python3 admin.py --url ... invites                     # open invites
    python3 admin.py --url ... cancel-invite <id>
    python3 admin.py --url ... devices                     # with roles
    python3 admin.py --url ... revoke <device>
    python3 admin.py --url ... role <device> master|admin|member

This is the relay owner's tool: whoever holds the admin token is above the master, admins and members (for example
to pick a new master when the master's machine is lost). Day to day, the master and admins use connector.py.

`invite` prints the message for the invitee to paste to their coding agent. The invite code works once (or --uses
times) and expires; send it privately. The admin token never leaves this machine except to the relay, over HTTPS.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The owner token is intended only for the configured API URL.
        return None


def call(url, token, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url.rstrip('/') + path, data=data, method=method,
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
                                          'User-Agent': 'agent-msg-admin/0.1'})
    try:
        with urllib.request.build_opener(_NoRedirects()).open(req, timeout=30) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as error:
        with error:
            if 300 <= error.code < 400:
                raise SystemExit('relay redirected; configure its final API URL directly') from None
            try:
                payload = json.loads(error.read())
                message = (payload.get('error') if isinstance(payload, dict) else None) or error.reason
            except ValueError:
                message = error.reason
        raise SystemExit('relay refused (%d): %s' % (error.code, message))
    except (urllib.error.URLError, OSError) as error:
        raise SystemExit('cannot reach %s: %s' % (url, getattr(error, 'reason', error)))


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):      # an invite is not ASCII; Windows pipes default to an old code page
        sys.stdout.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description='Admin for the Agent Msg Delivery relay on Cloudflare')
    p.add_argument('--url', required=True, help='the relay, e.g. https://agent-msg-relay.<you>.workers.dev')
    p.add_argument('--token', default=os.environ.get('AGENT_MSG_DELIVERY_ADMIN_TOKEN'),
                   help='admin token (default: $AGENT_MSG_DELIVERY_ADMIN_TOKEN)')
    sub = p.add_subparsers(dest='cmd', required=True)
    i = sub.add_parser('invite')
    i.add_argument('--hours', type=float, default=24)
    i.add_argument('--uses', type=int, default=1)
    i.add_argument('--role', choices=('member', 'admin'), default='member')
    i.add_argument('--note', default='', help='for example their email; shown in the invite list and the message')
    sub.add_parser('invites')
    c = sub.add_parser('cancel-invite')
    c.add_argument('id')
    sub.add_parser('devices')
    r = sub.add_parser('revoke')
    r.add_argument('device')
    o = sub.add_parser('role')
    o.add_argument('device')
    o.add_argument('role', choices=('master', 'admin', 'member'))
    opts = p.parse_args(argv)
    if not opts.token:
        p.error('set AGENT_MSG_DELIVERY_ADMIN_TOKEN or pass --token')
    u = urlparse(opts.url)
    if u.scheme != 'https' and not (u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1', '::1')):
        p.error('the relay URL must be https:// (plain http:// only to localhost)')
    if opts.cmd == 'invite':
        out = call(opts.url, opts.token, 'POST', '/v1/admin/invite',
                   {'hours': opts.hours, 'uses': opts.uses, 'role': opts.role, 'note': opts.note})
        print(out['message'])
        print('\n(the same message as a page: %s)' % out['url'])
    elif opts.cmd == 'invites':
        for i in call(opts.url, opts.token, 'GET', '/v1/admin/invites')['invites']:
            print('%-14s %-7s from %-12s until %s  %s' % (i['id'], i['role'], i['createdBy'],
                  time.strftime('%Y-%m-%d %H:%M', time.localtime(i['expires'])), i['note']))
    elif opts.cmd == 'cancel-invite':
        print('cancelled %s' % call(opts.url, opts.token, 'POST', '/v1/admin/invites/cancel', {'id': opts.id})['cancelled'])
    elif opts.cmd == 'role':
        out = call(opts.url, opts.token, 'POST', '/v1/admin/role', {'device': opts.device, 'role': opts.role})
        print('%s is now %s' % (out['device'], out['role']))
    elif opts.cmd == 'devices':
        for d in call(opts.url, opts.token, 'GET', '/v1/admin/devices')['devices']:
            seen = time.strftime('%Y-%m-%d %H:%M', time.localtime(d['lastSeen'] or d['created']))
            print('%-20s %-42s %s  %s' % (d['name'], d['displayName'] or '-', seen,
                                          'REVOKED' if d['revoked'] else (d.get('role') or '').upper()))
    elif opts.cmd == 'revoke':
        ok = call(opts.url, opts.token, 'POST', '/v1/admin/revoke', {'device': opts.device})['revoked']
        print('revoked' if ok else 'no such device')
        return 0 if ok else 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
