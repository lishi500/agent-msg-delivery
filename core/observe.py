#!/usr/bin/env python3
"""Watch Agent Msg Delivery over time: is every message taken, and how fast?

    observe.py snapshot [--write]       one record now (print; --write also appends it to the observe log)
    observe.py report [--hours 24]      what happened: delivery latency per target and mode, unknown results,
                                        waiting messages, connector restarts, watchdog alarms

The connector writes one snapshot every 30 minutes by itself (observe/observe-YYYYMMDD.jsonl next to the inbox),
so there is a record even when no agent is watching. Read only: nothing here changes a message or a session.

Delivery latency = from a message reaching this machine (receivedAt) to a consumer taking it (attempt.at): what a
sender actually waits for. Messages still waiting count separately, with their age.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from inbox_store import Store, default_runtime, home_dir  # noqa: E402

INTERVAL = 30 * 60


def observe_dir(root):
    return Path(root).parent / 'observe'


def _pct(values, p):
    if not values:
        return None
    values = sorted(values)
    k = min(len(values) - 1, max(0, int(round(p / 100.0 * (len(values) - 1)))))
    return round(values[k], 1)


def messages(root):
    """The inbox as it is. Not Store._load(): that also repairs a damaged state.json, and this only looks. The lock is
    still taken, because on Windows an open reader makes a writer's replace fail."""
    store = Store(root)
    with store._locked():
        return store._read(store.inbox, [], list)


def deliveries(msgs, since, until):
    """Messages taken by a consumer in [since, until): per target and per mode, received -> taken seconds."""
    rows = []
    for m in msgs:
        a = m.get('attempt') or {}
        at, got = a.get('at'), m.get('receivedAt')
        if not isinstance(at, (int, float)) or not isinstance(got, (int, float)) or not since <= at < until:
            continue
        rows.append({'id': m.get('id'), 'to': m.get('toName') or '?', 'host': m.get('toHost') or '?',
                     'mode': a.get('mode') or '?', 'status': m.get('status'), 'latency': max(0.0, at - got),
                     'reason': m.get('outcomeReason'), 'remote': bool((m.get('origin') or {}).get('device'))})
    return rows


def latency_table(rows, key):
    out = {}
    for r in rows:
        out.setdefault(r[key], []).append(r['latency'])
    return {k: {'n': len(v), 'p50': _pct(v, 50), 'p95': _pct(v, 95), 'max': round(max(v), 1)} for k, v in out.items()}


def snapshot(root, now=None):
    """One record: sessions with Auto, what waits, and the last interval's deliveries."""
    now = time.time() if now is None else now
    import health_watch
    report = health_watch.snapshot(Path(root), home_dir(), now=now)
    rows = deliveries(messages(root), now - INTERVAL, now)
    sessions = []
    for s in report['sessions']:
        if s['auto'] == 'off' and not s.get('unreadPending'):
            continue
        sessions.append({k: s.get(k) for k in ('name', 'host', 'auto', 'consumer', 'pending', 'unreadPending',
                                               'oldestUnreadSeconds', 'submitting', 'oldestSubmittingSeconds',
                                               'busy', 'readNotHandled')})
    return {'at': round(now, 1), 'connector': report['process'].get('state'), 'pid': report['process'].get('pid'),
            'spaces': {n: d.get('transport') for n, d in report['spaces'].items()},
            'summary': report.get('summary'), 'sessions': sessions,
            'interval': {'seconds': INTERVAL, 'taken': len(rows),
                         'byMode': latency_table(rows, 'mode'), 'byTarget': latency_table(rows, 'to'),
                         'unknown': [{'id': r['id'], 'to': r['to'], 'reason': r['reason']}
                                     for r in rows if r['status'] == 'unknown']}}


def write(root, record):
    d = observe_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    path = d / ('observe-%s.jsonl' % time.strftime('%Y%m%d', time.localtime(record['at'])))
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')
    return path


def read_records(root, since):
    out = []
    for path in sorted(observe_dir(root).glob('observe-*.jsonl')):
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get('at', 0) >= since:
                out.append(r)
    return out


LOG_LINE = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$')


def log_events(home, since):
    """Connector restarts, wakes, alarms, headless Codex deliveries and errors from connector.log."""
    counts = {'starts': 0, 'wakes': 0, 'alarms': 0, 'codexQueued': 0, 'codexFallback': 0, 'errors': 0}
    samples = []
    path = Path(home) / 'connector.log'
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return counts, samples
    for line in lines:
        m = LOG_LINE.match(line)
        if not m:
            continue
        try:
            t = time.mktime(time.strptime(m.group(1), '%Y-%m-%d %H:%M:%S'))
        except ValueError:
            continue
        if t < since:
            continue
        text = m.group(2)
        if text.startswith('connector for '):
            counts['starts'] += 1
        elif '-> woken' in text:
            counts['wakes'] += 1
        elif 'alarm sent to' in text:
            counts['alarms'] += 1
        elif 'codex headless:' in text and 'queued in' in text:
            counts['codexQueued'] += 1
        elif 'codex headless:' in text and 'running it here' in text:
            counts['codexFallback'] += 1
        elif 'error' in text.lower() or 'failed' in text.lower():
            counts['errors'] += 1
            samples.append(line[:200])
    return counts, samples[-10:]


def report(root, hours, now=None):
    now = time.time() if now is None else now
    since = now - hours * 3600
    msgs = messages(root)
    rows = deliveries(msgs, since, now)
    local = [r for r in rows if not r['remote']]
    waiting = [m for m in msgs if m.get('status') == 'pending' and isinstance(m.get('receivedAt'), (int, float))]
    counts, errors = log_events(home_dir(), since)
    records = read_records(root, since)
    worst = []
    for r in records:
        for s in r.get('sessions', []):
            age = s.get('oldestUnreadSeconds') or 0
            if age >= 180 and s.get('consumer') != 'live':
                worst.append((r['at'], s['name'], s.get('unreadPending'), age))
    return {'hours': hours, 'from': since, 'to': now, 'taken': len(rows),
            'byMode': latency_table(rows, 'mode'), 'byTarget': latency_table(rows, 'to'),
            'localOnly': latency_table(local, 'mode'),
            'over60s': [{'id': r['id'], 'to': r['to'], 'mode': r['mode'], 'latency': round(r['latency'])}
                        for r in rows if r['latency'] > 60][:30],
            'unknown': [{'id': r['id'], 'to': r['to'], 'reason': r['reason']} for r in rows if r['status'] == 'unknown'],
            'stillWaiting': len(waiting), 'snapshots': len(records),
            'connectorDown': [r['at'] for r in records if r.get('connector') != 'running'],
            'undeliveredSightings': worst[:30], 'log': counts, 'logErrors': errors}


def _clock(t):
    return time.strftime('%m-%d %H:%M', time.localtime(t))


def print_report(r):
    print('Agent Msg Delivery, last %dh (%s to %s): %d messages taken, %d still waiting, %d snapshots' % (
        r['hours'], _clock(r['from']), _clock(r['to']), r['taken'], r['stillWaiting'], r['snapshots']))
    print('received -> taken (seconds), by mode:')
    for k, v in sorted(r['byMode'].items()):
        print('  %-9s n=%-4d p50=%-6s p95=%-6s max=%s' % (k, v['n'], v['p50'], v['p95'], v['max']))
    print('by target:')
    for k, v in sorted(r['byTarget'].items(), key=lambda kv: -kv[1]['n']):
        print('  %-24s n=%-4d p50=%-6s p95=%-6s max=%s' % (k, v['n'], v['p50'], v['p95'], v['max']))
    print('taken after more than 60 s: %d' % len(r['over60s']))
    for x in r['over60s'][:10]:
        print('  %s -> %s (%s) %ds' % (x['id'], x['to'], x['mode'], x['latency']))
    print('result unknown: %d' % len(r['unknown']))
    for x in r['unknown'][:10]:
        print('  %s -> %s: %s' % (x['id'], x['to'], x['reason']))
    print('connector not running in %d snapshot(s); log: %s' % (len(r['connectorDown']), json.dumps(r['log'])))
    if r['undeliveredSightings']:
        print('unread for 3m+ with nothing polling, seen at:')
        for at, name, n, age in r['undeliveredSightings'][:10]:
            print('  %s %s (%s waiting, oldest %dm)' % (_clock(at), name, n, age // 60))
    for line in r['logErrors']:
        print('  log: %s' % line)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('snapshot')
    s.add_argument('--write', action='store_true')
    r = sub.add_parser('report')
    r.add_argument('--hours', type=float, default=24)
    r.add_argument('--json', action='store_true')
    opts = p.parse_args(argv)
    root = default_runtime()
    if opts.cmd == 'snapshot':
        rec = snapshot(root)
        if opts.write:
            print('written to %s' % write(root, rec))
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0
    out = report(root, opts.hours)
    if opts.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print_report(out)
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    except AttributeError:
        pass
    sys.exit(main())
