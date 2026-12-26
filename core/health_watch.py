"""Offline local diagnostics and a continuous, non-consuming inbox observer.

Atomic Store files are read separately; these views are diagnostic samples,
not transactions, delivery authority, or a guarantee of remote presence.
"""
import argparse
import json
import math
import os
import re
import stat
import time
from pathlib import Path

import connector_health
import inbox_store
import relay_client
from inbox_store import Store, StoreError, Refused

_MAX_JSON = 64 * 1024 * 1024
_MAX_MANUAL_BACKUP = 4 * 1024 * 1024
_THREAD = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}')
_MESSAGE = re.compile(r'[0-9a-f]{12,32}')
_HOST = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,31}')


def _sample(path, limit=_MAX_JSON):
    """Read only bounded regular files. Do not follow a symlink/reparse entry."""
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(st.st_mode) or
            getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0) or
            st.st_size > limit):
        raise ValueError('unavailable local file')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or (st.st_dev, st.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError('local file changed during sample')
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('local file is too large')
    return json.loads(data.decode('utf-8'))


def states(root, *, want_backup=False):
    # Never use _load()/__init__(): even a corrupt Store must stay untouched.
    root = Path(root)
    try:
        state = Store._validate_state(_sample(root / 'state.json'))
    except (OSError, StoreError, ValueError, RecursionError):
        state = None
    if state is None:
        # Do not fall back to an unbounded primary read after rejecting a large
        # file. A concurrent replacement is reported unavailable for this sample.
        try:
            oversized = (root / 'state.json').lstat().st_size > _MAX_JSON
        except FileNotFoundError:
            oversized = False
        except OSError:
            oversized = True
        health = {'status': 'unavailable'} if oversized else Store.inspect_state(root)
        if health['status'] == 'ok':
            # The independent sample was unavailable, e.g. a concurrent replace.
            health = {'status': 'unavailable'}
    else:
        health = {'status': 'ok'}
        recovery = state.get('stateRecovery')
        recovered = recovery.get('at') if isinstance(recovery, dict) else None
        if type(recovered) is int and _stamp(recovered):
            health['recoveredAt'] = recovered
    if want_backup:
        manual = 'missing'
        try:
            backup = _sample(root / 'state.bak', _MAX_MANUAL_BACKUP)
            if backup is not None:
                Store._validate_state(backup)
                manual = 'valid_unmanaged'
        except (OSError, StoreError, ValueError, RecursionError):
            manual = 'unavailable'
        health['manualBackup'] = manual
        health['managedBackup'] = 'verified' if (health['status'] == 'recoverable' or
                                   Store._managed_state(root) is not None) else 'missing_or_unverified'
    return state, health


def _queue(root):
    try:
        rows = _sample(Path(root) / 'inbox.json')
        if rows is None:
            return [], 'uninitialized'
        if not isinstance(rows, list) or any(not isinstance(m, dict) or not isinstance(m.get('status'), str) for m in rows):
            raise ValueError('invalid queue')
        return rows, 'ok'
    except (OSError, StoreError, ValueError, RecursionError):
        return None, 'unavailable'


def _stamp(value):
    return value if type(value) in (int, float) and 0 <= value < 10**12 and math.isfinite(value) else None


def _id(pattern, value):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def orphan_preview(root):
    """List metadata only, never initialize the Store or restore a checkpoint."""
    state, info = states(root)
    if state is None:
        if info['status'] == 'uninitialized':
            rows, queue_state = _queue(root)
            if queue_state == 'uninitialized':
                return []
        raise Refused('session registry is unavailable; check health before archiving')
    rows, _ = _queue(root)
    if rows is None:
        raise StoreError('local inbox could not be read')
    result = []
    for row in rows:
        if Store.orphaned_pending(row, state.get('sessions', {})) and _id(_MESSAGE, row.get('id')):
            result.append({'id': row['id'], 'targetId': _id(_THREAD, row['to']),
                           'targetName': _id(inbox_store.NAME_RE, row.get('toName')), 'queuedAt': _stamp(row.get('receivedAt'))})
    return sorted(result, key=lambda row: (row['queuedAt'] or 0, row['id']))


def message_status(root, message_id, *, now=None):
    """Exact local ID only; no Store startup, recovery, queue writes, or network."""
    if _id(_MESSAGE, message_id) is None:
        raise Refused('an exact local message ID (12–32 lowercase hexadecimal characters) is required')
    result = {'id': message_id, 'scope': 'local'}
    rows, _ = _queue(root)
    if rows is None:
        return dict(result, status='inbox_unavailable')
    matches = [row for row in rows if row.get('id') == message_id]
    if len(matches) != 1:
        return dict(result, status='ambiguous_local_id' if matches else 'not_found_locally')
    row = matches[0]
    attempt = row.get('attempt')
    attempt = attempt if isinstance(attempt, dict) else {}
    started = _stamp(attempt.get('at'))
    expires = _stamp(attempt.get('expiresAt'))
    if expires is None and started is not None:
        expires = started + inbox_store.SUBMITTING_TTL
    times = {'queuedAt': _stamp(row.get('receivedAt')), 'reservationAt': started, 'reservationExpiresAt': expires}
    updated = _stamp(row.get('updatedAt'))
    status = row['status']
    if status == 'pending':
        status = 'queued'
    elif status == 'submitting':
        now = time.time() if now is None else now
        status = 'unknown' if expires is None or now >= expires else 'handoff_in_progress'
    elif status == 'unknown':
        times['outcomeRecordedAt'] = updated
    elif status == 'dismissed':
        times['dismissedAt'] = _stamp(row.get('dismissedAt'))
        if row.get('archivedOrphan') is True:
            status = 'archived_orphan'
    elif status == 'submitted':
        completion = row.get('completion')
        forwarded = row.get('forwardedTo')
        if completion == 'operator_handled' or (isinstance(forwarded, dict) and _id(_MESSAGE, forwarded.get('messageId'))):
            status = 'handled'
            times['handledAt'] = updated
        elif completion == 'host_accepted' or attempt.get('nativePull') is True or attempt.get('mode') in ('approved', 'auto'):
            status = 'host_accepted'
            times['hostAcceptedAt'] = updated
        else:
            # Old manual deliveries and CLI --done shared exactly the same fields.
            status = 'submitted_unclassified'
            times['outcomeRecordedAt'] = updated
    else:
        status = 'unknown'
    return dict(result, status=status, **{key: value for key, value in times.items() if value is not None})


_MESSAGE_LABELS = {
    'queued': 'Queued in the local inbox; host acceptance is not recorded.',
    'handoff_in_progress': 'Handoff reserved; host acceptance is not yet recorded.',
    'host_accepted': 'Accepted by the host; not proof the agent read or handled it.',
    'handled': 'Marked handled locally; not proof of a native host handoff.',
    'dismissed': 'Dismissed locally without a recorded handoff.',
    'archived_orphan': 'Archived locally because the original recipient was no longer registered; not delivered.',
    'unknown': 'Handoff outcome unknown; do not resend automatically.',
    'submitted_unclassified': 'Legacy submission recorded; host acceptance and manual handling cannot be distinguished.',
    'not_found_locally': 'Not found in the local inbox; remote delivery is not checked.',
    'ambiguous_local_id': 'Multiple local records match this ID; no delivery status can be confirmed.',
    'inbox_unavailable': 'Local inbox could not be read; no delivery status can be confirmed.',
}
_MESSAGE_TIME_LABELS = {
    'queuedAt': 'Queued', 'reservationAt': 'Reserved', 'reservationExpiresAt': 'Reservation deadline',
    'outcomeRecordedAt': 'Outcome recorded', 'hostAcceptedAt': 'Host acceptance recorded',
    'handledAt': 'Marked handled', 'dismissedAt': 'Dismissed',
}


def print_message_status(result, *, json_output=False):
    if json_output:
        print(json.dumps(result, ensure_ascii=False))
        return
    print('%s: %s' % (result['id'], _MESSAGE_LABELS[result['status']]))
    for key, label in _MESSAGE_TIME_LABELS.items():
        if key in result:
            epoch = result[key]
            try:
                rendered = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(epoch))
            except (OverflowError, OSError, ValueError):
                rendered = '%g seconds since UNIX epoch' % epoch
            print('  %s: %s' % (label, rendered))


def local_queue_hint(root, row, *, now=None):
    """Optional local receipt hints. Auto settings do not prove an active consumer."""
    target = _id(_THREAD, row.get('to'))
    if target is None:
        return None, None
    now = time.time() if now is None else now
    state, _ = states(root)
    auto = None
    if state is not None:
        session = state.get('sessions', {}).get(target)
        if session is not None:
            if session.get('owned') is True and not session.get('pullMailbox'):
                auto = 'CLI session; host Auto not inferred'
            else:
                state.setdefault('auto', {})
                auto = 'on' if Store._auto_live(state, target, now) else 'off or not live'
    rows, _ = _queue(root)
    ahead = None
    if rows is not None and type(row.get('seq')) is int:
        ahead = sum(other['status'] == 'pending' and other.get('to') == target and type(other.get('seq')) is int
                    and other['seq'] < row['seq'] for other in rows)
    return auto, ahead


def _resolve(state, session):
    sessions = state.get('sessions', {})
    if session in sessions:
        return session
    matching = [key for key, value in sessions.items() if value['name'] == session]
    if len(matching) == 1:
        return matching[0]
    return None


def read_inbox(root, session, *, exact=False, include_unaddressed=False):
    """Immutable session binding plus current pending records, without reading any backup."""
    state, info = states(root)
    if state is None:
        raise StoreError('state.json: %s; observer is inactive' % info['status'])
    candidate = (session if session in state.get('sessions', {}) else None) if exact else _resolve(state, session)
    known = _id(_THREAD, candidate)
    if known is None:
        raise Refused('no session matches that exact ID or unambiguous name')
    rows, status = _queue(root)
    if rows is None:
        raise StoreError('inbox.json: %s; observer is inactive' % status)
    return known, [m for m in rows if m['status'] == 'pending' and (m.get('to') == known or
                                 include_unaddressed and m.get('to') is None)]


def connections(root, now=None):
    """[(name, connection state, messages waiting)] for every session; reads only."""
    state, _ = states(root)
    rows, _ = _queue(root)
    if state is None or rows is None:
        return []
    now = time.time() if now is None else now
    return [(s.get('name') or t, Store.connection_view(rows, state, t, now)['state'],
             sum(1 for m in rows if m.get('to') == t and m.get('status') == 'pending')) for t, s in state.get('sessions', {}).items()]


def snapshot(root, home, *, space=None, now=None, include_summaries=False):
    """Return a sanitized health report. No remote probes; no state or file creation."""
    now = time.time() if now is None else now
    state, info = states(root, want_backup=True)
    rows, status = _queue(root)
    snapshots = connector_health.read(home, now=now)
    configs = relay_client.load_spaces(migrate=False)
    configured = {cfg['space']: cfg for cfg in configs if _id(relay_client.SPACE_RE, cfg.get('space'))}
    if space is not None and space not in configured:
        raise Refused('no configured Space matches that name')
    selected = [space] if space else list(configured)
    # These Store methods perform only in-memory calculations and never touch
    # attributes of the instance. Bypass initialization, which creates directories.
    planner = object.__new__(Store)
    result = {'state': info, 'inbox': {'status': status}, 'process': snapshots['process'], 'spaces': {}, 'sessions': []}
    for name in selected:
        diagnostics = snapshots['spaces'].get(name) or {}
        result['spaces'][name] = {key: diagnostics.get(key) for key in ('lastPublishedAt', 'lastPolledAt', 'lastError')}
        result['spaces'][name].update(worker=diagnostics.get('worker', 'unknown'), transport=diagnostics.get('transport', 'unknown'),
                                      publish=diagnostics.get('publish', 'unknown'), poll=diagnostics.get('poll', 'unknown'),
                                      connectorStore=diagnostics.get('store', 'unknown'),
                                      device=_id(inbox_store.NAME_RE, configured[name].get('device')),
                                      publication='unknown', frontDesk=None, locallyEligibleCount=None)
    pending = {}
    arrivals = {}   # target -> receivedAt of each pending message (to tell read-but-not-handled from unread)
    if rows is not None:
        for m in rows:
            target = m.get('to')
            if m['status'] == 'pending' and (target is None or isinstance(target, str)):
                n, oldest = pending.get(target, (0, None))
                received = _stamp(m.get('receivedAt'))
                arrivals.setdefault(target, []).append(received)
                pending[target] = (n + 1, min(oldest, received) if oldest is not None and received is not None else
                                   received if oldest is None else oldest)
        result['inbox'].update(pending=sum(n for n, _ in pending.values()), unaddressed=pending.get(None, (0, None))[0],
                               oldestPendingAt=min((oldest for _, oldest in pending.values() if oldest is not None), default=None))
    if state is None:
        return result
    state.setdefault('sessions', {})
    state.setdefault('auto', {})
    result['inbox']['unknownTargetPending'] = (sum(n for t, (n, _) in pending.items() if t is not None and t not in state['sessions'])
                                                if rows is not None else None)
    result['defaultFrontDesk'] = _id(inbox_store.NAME_RE, planner._session_name(state, state.get('frontDesk'))) if isinstance(state.get('frontDesk'), str) else None
    for name, detail in result['spaces'].items():
        if name not in state.get('spaces', []):
            continue   # no sync here; legacy unscoped flags must not become newly shared
        holder, source = planner._desk_of(state, name)
        holder = state['sessions'].get(holder) if isinstance(holder, str) else None
        detail.update(publication='local_policy_only', frontDesk=_id(inbox_store.NAME_RE, holder.get('name')) if holder else None,
                      frontDeskSource=source, locallyEligibleCount=0)
    for thread, s in state['sessions'].items():
        count, oldest = pending.get(thread, (0, None)) if rows is not None else (None, None)
        seen = _stamp(s.get('lastSeen'))
        maintained = s.get('owned') is True
        connector_seen = _stamp(s.get('connectorSeenAt'))
        last_read = _stamp(s.get('lastReadAt'))
        consumer_seen = last_read if maintained else seen
        publication_seen = max((instant for instant in (seen, connector_seen) if instant is not None), default=None)
        auto = planner._auto_view(state, thread)
        auto_state = ('active' if planner._auto_live(state, thread, now) else 'paused') if auto['state'] == 'active' else 'off'
        consumer = Store.consumer_view(state, thread, now)
        address_name = _id(inbox_store.NAME_RE, s['name'])
        entry = {'id': _id(_THREAD, thread), 'name': address_name, 'host': _id(_HOST, s.get('host')) or 'unknown',
                 'activity': ('recent' if now - consumer_seen < inbox_store.ONLINE_SECONDS else 'away')
                             if consumer_seen is not None and consumer_seen <= now else 'unknown',
                 'lastSessionSeenAt': None if maintained else seen, 'lastConnectorRegistrationAt': connector_seen,
                 'connectorMaintainsRegistration': maintained, 'auto': auto_state,
                 'consumer': consumer['consumer'], 'lastPollAt': consumer['lastPollAt'], 'consumerReason': consumer['reason'],
                 'link': s.get('link') if isinstance(s.get('link'), str) and s['link'].startswith(('claude://', 'codex://')) else None,
                 'lastExplicitReadAt': last_read, 'pending': count, 'oldestPendingAt': oldest,
                 'oldestPendingSeconds': max(0, int(now - oldest)) if oldest is not None else None, 'spaces': {}}
        # Messages that arrived before the session's last explicit read (connector.py inbox --ack-read) were read by
        # the agent, which just has not marked them handled: they are not stuck and must not raise an alarm.
        unread = [t for t in arrivals.get(thread, []) if t is None or last_read is None or t > last_read]
        entry['readNotHandled'] = (count - len(unread)) if count is not None else None
        entry['unreadPending'] = len(unread) if count is not None else None
        first_unread = min((t for t in unread if t is not None), default=None)
        entry['oldestUnreadSeconds'] = max(0, int(now - first_unread)) if first_unread is not None else None
        handed = [m['attempt']['at'] for m in (rows or []) if m.get('to') == thread and m.get('status') == 'submitting'
                  and isinstance((m.get('attempt') or {}).get('at'), (int, float))]
        entry['submitting'] = len(handed)
        entry['oldestSubmittingSeconds'] = max(0, int(now - min(handed))) if handed else None
        # Polling, but messages wait behind a running turn: busy, not lost (the host takes them when it ends).
        entry['busy'] = consumer['consumer'] == 'live' and bool(handed)
        if include_summaries:
            summary = s.get('summary')
            entry['summary'] = summary if isinstance(summary, str) and summary.isprintable() else ''
        for name, detail in result['spaces'].items():
            if detail['publication'] == 'unknown':
                entry['spaces'][name] = {'visibility': 'unknown', 'eligibleForPublication': None, 'exactAddress': None}
                continue
            try:
                reach = planner._visibility(state, thread, now, name)
            except (ValueError, TypeError, OverflowError):
                reach = 'unknown'
            eligible = bool(address_name and reach in ('shared', 'front', 'reply') and publication_seen is not None and
                            0 <= now - publication_seen < inbox_store.PUBLISH_FRESH) if reach != 'unknown' else None
            device = detail['device']
            detail['locallyEligibleCount'] += int(eligible is True)
            entry['spaces'][name] = {'visibility': reach, 'eligibleForPublication': eligible,
                                     'exactAddress': '%s@%s.%s' % (address_name, device, name) if eligible and device else None}
        result['sessions'].append(entry)
    result['sessions'].sort(key=lambda s: (s['name'] or '', s['id'] or ''))
    result['summary'] = summarize(result, now)
    return result


PENDING_ALERT_SECONDS = 180


def summarize(report, now, threshold=PENDING_ALERT_SECONDS):
    """What needs attention: messages waiting past `threshold`, Auto that cannot deliver, and the oldest message."""
    rows = report['sessions']
    overdue = [r for r in rows if r.get('unreadPending', r['pending']) and
               (r.get('oldestUnreadSeconds', r['oldestPendingSeconds']) or 0) >= threshold]
    stuck = [r for r in overdue if r['auto'] == 'active' and r['consumer'] != 'live']
    oldest = report['inbox'].get('oldestPendingAt')
    return {'thresholdSeconds': threshold,
            'overdue': [r['name'] for r in overdue],
            'autoButNotPolled': [r['name'] for r in stuck],
            'autoPaused': [r['name'] for r in rows if r['auto'] == 'paused'],
            'readNotHandled': [r['name'] for r in rows if r.get('readNotHandled')],
            'busy': [r['name'] for r in rows if r.get('busy')],
            'autoNotPolled': [r['name'] for r in rows if r['auto'] == 'active' and r['consumer'] != 'live'],
            'oldestPendingSeconds': max(0, int(now - oldest)) if oldest is not None else None}


def _age(seconds):
    if seconds is None:
        return 'n/a'
    if seconds < 120:
        return '%ds' % seconds
    if seconds < 7200:
        return '%dm' % (seconds // 60)
    if seconds < 172800:
        return '%.1fh' % (seconds / 3600)
    return '%.1fd' % (seconds / 86400)


def _ago(at):
    return '%s ago' % _age(max(0, int(time.time() - at))) if isinstance(at, (int, float)) and at else 'never'


def print_health(report, *, json_output=False):
    if json_output:
        print(json.dumps(report, ensure_ascii=True))
        return
    state, process = report['state'], report['process']
    recovery = '; recovered %s' % _ago(state['recoveredAt']) if 'recoveredAt' in state else ''
    print('State: %s (managed backup: %s; manual backup: %s%s)' %
          (state['status'], state['managedBackup'], state['manualBackup'], recovery))
    print('Inbox: %s; pending: %s (unaddressed: %s; unknown target: %s)' %
          (report['inbox']['status'], report['inbox'].get('pending'), report['inbox'].get('unaddressed'),
           report['inbox'].get('unknownTargetPending')))
    print('Connector: %s' % process['state'] + (' (pid %d)' % process['pid'] if process['pid'] else ''))
    if process.get('unverifiedHeartbeat'):
        print('Connector heartbeat is recent, but local process ownership could not be verified.')
    for name, detail in report['spaces'].items():
        error = detail['lastError']
        print('Space %s: worker=%s relay=%s publish=%s (%s) poll=%s (%s)%s' %
              (name, detail['worker'], detail['transport'], detail['publish'], _ago(detail['lastPublishedAt']),
               detail['poll'], _ago(detail['lastPolledAt']), (' last error=%s/%s' % (error['operation'], error['category'])) if error else ''))
    print('Sessions (eligibility is local, not confirmation of a current Relay directory entry or consumer):')
    for row in report['sessions']:
        poll = row.get('lastPollAt')
        print('  %s (%s): activity=%s auto=%s consumer=%s (last poll %s) pending=%s oldest=%s last explicit read=%s' %
              (row['name'] or '(invalid name)', row['host'], row['activity'], row['auto'], row.get('consumer'),
               _ago(poll), row['pending'], _ago(row['oldestPendingAt']) if row['pending'] else 'none',
               _ago(row['lastExplicitReadAt'])))
        for name, detail in row['spaces'].items():
            print('    %s: %s; local publication eligibility=%s%s' %
                  (name, detail['visibility'], detail['eligibleForPublication'],
                   '; exact address=' + detail['exactAddress'] if detail['exactAddress'] else ''))
    summary = report.get('summary')
    if summary:
        byname = {r['name']: r for r in report['sessions']}
        print('Summary:')
        print('  oldest pending message: %s' % _age(summary['oldestPendingSeconds']))
        print('  unread over %s: %s' % (_age(summary['thresholdSeconds']), ', '.join(
            '%s (%d, oldest %s)' % (n, byname[n].get('unreadPending', byname[n]['pending']),
                                    _age(byname[n].get('oldestUnreadSeconds', byname[n]['oldestPendingSeconds'])))
            for n in summary['overdue']) or 'none'))
        print('  read but not marked handled (the agent ran inbox --ack-read after they arrived): %s' % (', '.join(
            '%s (%d)' % (n, byname[n]['readNotHandled']) for n in summary.get('readNotHandled', [])) or 'none'))
        print('  Auto on but nothing polling (will NOT deliver until the session is woken): %s' % (', '.join(
            '%s [%s]' % (n, byname[n].get('consumerReason') or byname[n].get('consumer')) for n in summary['autoNotPolled']) or 'none'))
        print('  busy in a turn (polling; messages are taken when the turn ends, nothing is lost): %s' % (', '.join(
            '%s (%d handed over, oldest %s; %d queued behind)' % (
                n, byname[n]['submitting'], _age(byname[n]['oldestSubmittingSeconds']),
                byname[n].get('unreadPending', byname[n]['pending']) or 0)
            for n in summary.get('busy', [])) or 'none'))
        print('  Auto paused: %s%s' % (', '.join(summary['autoPaused']) or 'none',
              ' (Codex without an open panel: the connector queues messages in Codex and wakes the Codex app)'
              if any(byname[n].get('host') == 'codex' for n in summary['autoPaused']) else ''))


def bounded_interval(value):
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError('expected interval in seconds') from None
    if not 0.25 <= number <= 60:
        raise argparse.ArgumentTypeError('interval must be between 0.25 and 60 seconds')
    return number


def bounded_wait(value):
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError('expected maximum wait in seconds') from None
    if not 0 <= number <= 86400:
        raise argparse.ArgumentTypeError('maximum wait must be between 0 and 86400 seconds')
    return number


def watch(root, session, *, interval=2, max_wait=None, include_unaddressed=False, output=print,
          monotonic=time.monotonic, sleep=time.sleep):
    """Print NDJSON pending/resolved hints, not payloads or claims of delivery."""
    bound = None
    before = set()
    issue = None
    deadline = monotonic() + max_wait if max_wait is not None else None

    def emit(event, **fields):
        output(json.dumps({'event': event, **fields}, ensure_ascii=True), flush=True)

    try:
        while True:
            try:
                current, rows = read_inbox(root, bound if bound is not None else session, exact=bound is not None,
                                           include_unaddressed=include_unaddressed)
            except (StoreError, Refused) as error:
                category = 'store_unavailable' if isinstance(error, StoreError) else 'session_unavailable'
                if issue != category:
                    emit(category)
                issue = category
            else:
                if bound is None:
                    bound = current
                    emit('watching')
                elif issue is not None:
                    emit('watch_resumed')
                issue = None
                active = {}
                for m in rows:
                    if _id(_MESSAGE, m.get('id')):
                        active[m['id']] = m
                for mid, m in active.items():
                    if mid not in before:
                        emit('pending', id=mid, addressed=m.get('to') == bound, receivedAt=_stamp(m.get('receivedAt')))
                for mid in sorted(before - active.keys()):
                    emit('no_longer_pending', id=mid)
                before = set(active)
            remaining = deadline - monotonic() if deadline is not None else interval
            if remaining <= 0:
                return 1 if issue is not None else 0
            sleep(min(interval, remaining))
    except KeyboardInterrupt:
        return 0
