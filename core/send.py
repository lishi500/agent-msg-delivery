#!/usr/bin/env python3
"""Send a message to an Agent Msg Inbox session (Codex, Claude Code, Cursor, Antigravity, dsh).

  send.py --list                                  show sessions that can receive messages
  send.py --to <session-name> "<sender>" "<body>" address one session
  send.py --to <name> --file a.md --file b.py "<sender>" "<body>"
                                                  attach text files (copied into the inbox, read-only)
  send.py "<sender>" "<body>"                     unaddressed (any session can deliver it by hand)
  send.py --receipt ...                            explain what was confirmed, without printing message content

Other machines (after `connector.py join`, see connector.py):
  send.py --list --all                            also list sessions on other machines, as session@machine
  send.py --to <session>@<machine> "<sender>" "<body>"
                                                  send through the relay; files are attached the same way
  send.py --to @<machine> "<sender>" "<body>"     the machine's front desk (when you don't know which session)

A machine in several spaces (relays; see connector.py spaces): `<session>@<machine>` finds the space that has that
machine; if more than one does, name the space: `<session>@<machine>.<space>` (also `@<machine>.<space>`). Replies
keep the space: the sender of a relayed message shows it once this machine is in several spaces.

Use your own session name as <sender>: then the other machine's answer to <sender>@<this machine> gets through for
7 days, even if your session is not shared (see connector.py sessions). If an answer could not come back (no such session
here, a bare address, a connection check that is not through, no connector), nothing is sent and it says why.
"""
import argparse
import os
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inbox_store import MSG_ID_RE, NAME_RE, Refused, Store, StoreError, UnknownSession, default_runtime  # noqa: E402
import connect  # noqa: E402
import relay_client  # noqa: E402
from cli_encoding import utf8_stdio  # noqa: E402

utf8_stdio()

runtime = default_runtime()
parser = argparse.ArgumentParser()
parser.add_argument('--list', action='store_true')
parser.add_argument('--all', action='store_true', help='with --list: also sessions on other machines')
parser.add_argument('--to')
parser.add_argument('--receipt', action='store_true', help='explain queue confirmation and its limits; no body or attachment output')
parser.add_argument('--id', help='reuse the same 12–32 lowercase hexadecimal request ID for a remote retry')
parser.add_argument('--one-way', action='store_true', help='to another machine, when no answer is needed: skip the check that '
                                                          'an answer could come back')
parser.add_argument('--file', action='append', default=[], help='text file to copy into the inbox (repeatable)')
parser.add_argument('sender', nargs='?')
parser.add_argument('body', nargs='?')
args = parser.parse_args()
store = Store(runtime)
spaces = relay_client.load_spaces()
store.set_spaces([c['space'] for c in spaces])
multi = len(spaces) > 1
if args.list:
    if not store.sessions():
        print('no sessions here yet: install the plugin for your app and open a session in it (docs/agent-setup.md, step 3), '
              'or connect this conversation: connector.py connect <name>', file=sys.stderr)
    for s in store.sessions():
        reach = s.get('reach') if multi else None
        print(s['name'], s['threadId'], ', '.join('%s: %s' % kv for kv in reach.items()) if reach else s['visibility'],
              s['summary'])
    if args.all:
        if not spaces:
            sys.exit('cannot list other machines: this machine has not joined a relay')
        for cfg in spaces:
            dot = '.%s' % cfg['space'] if multi else ''
            try:
                directory = relay_client.RelayClient.for_space(cfg, timeout=15).directory()
            except relay_client.RelayError as error:
                print('(cannot list the space %s: %s)' % (cfg['space'], error))
                continue
            for d in directory:
                if d['name'] != cfg['device']:
                    label = ' "%s"' % d['displayName'] if d.get('displayName') else ''
                    if d.get('frontDesk'):
                        print('@%s%s' % (d['name'], dot), '(front desk of other machine%s: %s)' % (label, d['frontDesk']))
                    for s in d['sessions']:
                        print('%s@%s%s' % (s['name'], d['name'], dot), '(other machine%s%s)%s' % (
                            label, ', %s' % s['state'] if s.get('state') else '',
                            ' %s' % s['summary'] if s.get('summary') else ''))
    sys.exit(0)
if not args.sender or args.body is None:
    parser.error('sender and body are required')


def space_for(device, space):
    """Resolve the space and locality independently; a local send still has a space."""
    if space or len(spaces) <= 1:
        cfg = relay_client.pick_space(space)
        return cfg, device == cfg['device']
    found, unavailable = [], []
    for cfg in spaces:
        if device == cfg['device']:
            found.append(cfg)
            continue
        try:
            if any(d['name'] == device for d in relay_client.RelayClient.for_space(cfg, timeout=15).directory()):
                found.append(cfg)
        except relay_client.RelayError:
            unavailable.append(cfg['space'])
    if len(found) > 1:
        raise relay_client.RelayError('%s is in several spaces: write %s' % (device, ' or '.join(
            '%s@%s.%s' % (session, device, c['space']) for c in found)))
    if unavailable:
        raise relay_client.RelayError('cannot verify an unqualified address while spaces are unreachable (%s); name the space explicitly'
                                      % ', '.join(unavailable))
    if not found:
        raise relay_client.RelayError('no machine called %s in this machine\'s spaces (%s)'
                                      % (device, ', '.join(c['space'] for c in spaces)))
    cfg = found[0]
    return cfg, device == cfg['device']


session, device, space = relay_client.parse_address(args.to)
if args.id is not None and (not re.fullmatch(r'[0-9a-f]{12,32}', args.id) or not device):
    parser.error('--id requires a remote recipient and 12–32 lowercase hexadecimal characters')
if device:
    try:
        cfg, is_local = space_for(device, space)
    except relay_client.RelayError as error:
        sys.exit('Recipient Space could not be resolved.' if args.receipt else 'not sent: %s' % error)
    if is_local:
        if args.id is not None:
            parser.error('--id is only supported for a remote relay send')
        args.to = session or store.route('', space=cfg['space'])[0]  # no network; keep the chosen Space's desk
    else:
        args.to = '%s@%s' % (session, device)
        if not args.one_way:
            why, note = connect.why_not(store, args.sender, cfg['space'] if multi else None, relay_client.home())
            if why:
                sys.exit('NOT CONNECTED, nothing was sent: %s\n(If this message needs no answer: add --one-way.)' % why)
            if note:
                print(note, file=sys.stderr)
        request_id = args.id or uuid.uuid4().hex[:16]
        try:
            client = relay_client.RelayClient.for_space(cfg)
            if not session and not client.supports('frontDesk'):
                raise relay_client.RelayError('this relay does not support a device front desk; specify session@device', 400)
            out = client.send(args.to, args.sender, args.body, files=args.file, msg_id=request_id)
        except relay_client.RelayError as error:
            if args.receipt:
                if error.status is None or error.status >= 500:
                    sys.exit('Relay send not confirmed (request ID %s). Do not resend automatically.' % request_id)
                sys.exit('Relay did not accept the request (HTTP %d).' % error.status)
            if error.status is None or error.status >= 500:
                sys.exit('relay send not confirmed (request ID %s): %s. Check delivery before retrying; if retried, reuse --id %s with the same recipient and content.' % (request_id, error, request_id))
            sys.exit('not sent: %s' % error)
        except OSError as error:
            sys.exit('Could not prepare Relay message.' if args.receipt else 'not sent: %s' % error)
        # The answer will come to <sender>@<this machine> in that space: let it through, and tell that relay now.
        try:
            if store.mark_replies(args.sender, space=cfg['space'] if spaces else None):
                client.put_sessions(store.published(space=cfg['space'] if spaces else None))
        except relay_client.RelayError:
            pass  # the running connector publishes it within a minute
        except (StoreError, OSError):
            if not args.receipt:
                raise
            print('Reply routing could not be updated locally; do not resend this message.', file=sys.stderr)
        if args.receipt:
            receipt_id = out.get('id') if isinstance(out, dict) else None
            if not isinstance(receipt_id, str) or not MSG_ID_RE.fullmatch(receipt_id) or receipt_id != request_id:
                sys.exit('Relay acceptance could not be verified (request ID %s). Do not resend automatically.' % request_id)
            text = ('Relay already recorded this request ID; current destination queue state is not known.' if out.get('duplicate')
                    else 'Accepted by the Relay; recipient inbox arrival, host acceptance, and handling are not confirmed.')
            print('%s: %s' % (receipt_id, text))
        else:
            print(out['id'], 'relayed to', args.to + (' (space %s)' % cfg['space'] if multi else ''),
                  '(already sent before)' if out.get('duplicate') else '')
        sys.exit(0)
def legacy_forwarder_config_present():
    """Recognize a legacy filename for diagnostics only; never load or run it."""
    if os.environ.get('AGENT_MSG_DELIVERY_FORWARDERS'):
        return True  # do not touch a path selected by legacy environment configuration
    try:
        (relay_client.home() / 'forwarders.json').lstat()
    except (OSError, ValueError):
        return False
    return True


try:
    msg = store.add(args.sender, args.body, to=args.to, files=args.file)
except UnknownSession as error:
    if legacy_forwarder_config_present():
        sys.exit('Local inbox refused: no registered session for this address. This build does not use legacy '
                 'forwarder configuration. Use a registered inbox session; no message was queued or sent to Relay.')
    sys.exit('Local inbox refused the message.' if args.receipt else 'not sent: %s' % error)
except Refused as error:
    sys.exit('Local inbox refused the message.' if args.receipt else 'not sent: %s' % error)
except (StoreError, OSError):
    if not args.receipt:
        raise
    sys.exit('Local queue write could not be confirmed. Do not resend automatically.')
from notify import announce  # noqa: E402
try:
    auto_on = bool(msg['to'] and not msg.get('noAuto') and store.snapshot_auto(msg['to']))
    shown = announce(msg, auto_on=auto_on)
except (StoreError, OSError):
    if not args.receipt:
        raise
    # The enqueue committed; a later notification error must not turn it into
    # an apparent send failure or encourage the sender to submit a duplicate.
    shown = False
if args.receipt:
    from health_watch import local_queue_hint
    target = msg.get('toName')
    destination = (' for %s' % target) if isinstance(target, str) and NAME_RE.fullmatch(target) else ''
    print('%s: Queued in the local inbox%s; host acceptance and handling are not confirmed.' % (msg['id'], destination))
    auto, ahead = local_queue_hint(runtime, msg)
    if auto is not None:
        print('  Recipient Auto setting: %s (not proof of reading).' % auto)
    if ahead is not None:
        print('  Earlier pending messages addressed to this inbox: %d.' % ahead)
    print('  Check without changing it: connector.py message %s' % msg['id'])
else:
    print(msg['id'], msg['seq'], msg['toName'] or '(unaddressed)', 'notified' if shown else 'no-notification')
    for a in msg.get('attachments') or []:
        print('  attached', a['name'], a['size'], 'bytes ->', a['path'])
    if msg.get('to'):
        # What the queue entry will actually meet. Queued is not read: this says whether anything will take it.
        try:
            import time as _time
            now = _time.time()
            with store._locked():
                rows, state = store._load()
            view = Store.consumer_view(state, msg['to'], now)
            auto = (state['auto'].get(msg['to']) or {}).get('state') == 'active'
            ahead = sum(1 for m in rows if m.get('to') == msg['to'] and m.get('status') in ('pending', 'submitting')
                        and m['id'] != msg['id'])
            poll = view['lastPollAt']
            ago = ('%ds' % (now - poll) if now - poll < 120 else '%dm' % ((now - poll) // 60) if now - poll < 7200
                   else '%.1fh' % ((now - poll) / 3600)) if poll else 'never'
            print('  target: auto=%s consumer=%s last poll %s; %d ahead of it' % (
                'on' if auto else 'off', view['consumer'], ago + ' ago' if poll else 'never', ahead))
            handed = [m for m in rows if m.get('to') == msg['to'] and m.get('status') == 'submitting'
                      and isinstance((m.get('attempt') or {}).get('at'), (int, float))]
            if view['consumer'] == 'live' and handed:
                first = min(m['attempt']['at'] for m in handed)
                print('  target is BUSY in a turn: %d message(s) already handed to it (oldest %dm ago) and are taken '
                      'when that turn ends; this one is #%d in line. It is polling; nothing is lost.' % (
                          len(handed), (now - first) // 60, ahead + 1))
            if view['consumer'] != 'live' and auto and (state['sessions'].get(msg['to']) or {}).get('host') == 'perplexity':
                print('  %s is a Perplexity session: %s.' % (msg['toName'], view['reason']))
            elif view['consumer'] == 'none' and (state['sessions'].get(msg['to']) or {}).get('host') != 'perplexity':
                kind = ('an Antigravity conversation with Auto off; Antigravity only shows its user that a message waits'
                        if (state['sessions'].get(msg['to']) or {}).get('host') == 'antigravity' else
                        'a command-line registration; nothing delivers it automatically')
                print('  NOTE: %s is %s. Its agent reads it with: connector.py inbox %s' % (
                    msg['toName'], kind, msg['toName']))
            elif msg.get('outsideAuto'):
                print('  WARNING: Auto in %s is only for the sessions it works with: this one waits until the user delivers it by hand.' % msg['toName'])
            elif not auto:
                print('  WARNING: Auto is off for %s: it waits until someone delivers it by hand.' % msg['toName'])
            elif (view['consumer'] != 'live' and (state['sessions'].get(msg['to']) or {}).get('host') == 'codex'
                  and not os.environ.get('AGENT_MSG_DELIVERY_NO_CODEX_HEADLESS')):
                print('  no Codex panel is open for %s: the connector puts it in that conversation\'s Codex '
                      'queue within seconds and wakes the Codex app (no panel needed).' % msg['toName'])
            elif view['consumer'] != 'live':
                # Never opened from here: the link changes the page of whoever is at the computer (see watchdog.hold_wake).
                woke = False
                if (state['sessions'].get(msg['to']) or {}).get('host') == 'claude' and not os.environ.get('AGENT_MSG_DELIVERY_NO_WAKE'):
                    import autostart
                    if autostart.running(relay_client.relay_home()):
                        woke = True
                        print('  target was not polled (%s); the connector has it started, and its messages follow.' % view['reason'])
                if not woke:
                    print('  WARNING: nothing is polling %s (%s); it will not arrive until the session is woken%s.' % (
                        msg['toName'], view['reason'], ' (%s)' % msg['toLink'] if msg.get('toLink') else ''))
        except Exception:  # noqa: BLE001 - the send itself succeeded; a failing hint must not make the sender resend
            pass
