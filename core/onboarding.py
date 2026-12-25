"""Scoped device enrollment for a trusted local host; never a CLI credential bypass."""
import argparse
import base64
import errno
import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import stat
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import inbox_store
import relay_client

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

INVITE_PREFIX = 'Agent-Msg-Delivery-Invite: '
INVITE_BEGIN = 'Agent Msg Delivery invitation'
INVITE_END = 'End Agent Msg Delivery invitation'
NAME = re.compile(r'[a-z0-9][a-z0-9-]{1,31}')
PEER_SESSION = re.compile(r'[a-z0-9][a-z0-9-]{1,63}')
SPACE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}')
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,256}')
HEX = re.compile(r'[0-9a-f]{64}')
RESERVED = {'admin', 'master', 'owner', 'relay'}
STAGES = {'joining', 'rejected', 'joined', 'probing', 'queued', 'delivered'}


class InvitationError(ValueError):
    """Safe error for malformed invitations, never containing vendor data."""


class _Busy(Exception):
    pass


@dataclass(frozen=True)
class Invitation:
    relay: str
    space: str
    code: str = field(repr=False)
    expires: int
    peer_device: str
    peer_session: str

    @property
    def peer(self):
        return {'device': self.peer_device, 'session': self.peer_session}

    @property
    def scope(self):
        return {'space': self.space, 'peer': self.peer}

    @property
    def fingerprint(self):
        return _digest([1, self.relay, self.space, self.code, self.expires, self.peer_device, self.peer_session])


def _digest(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()


def _valid(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _require(condition):
    if not condition:
        raise InvitationError('Invalid Agent Msg Delivery invitation.')


def _pairs(items):
    out = {}
    for key, value in items:
        _require(key not in out)
        out[key] = value
    return out


def _expiry(value):
    _require(type(value) in (int, float) and 0 < value < 10**11 and math.isfinite(value))
    return int(value)


def _relay_url(value, allow_loopback_http):
    _require(isinstance(value, str) and 0 < len(value) <= 512 and value.isascii()
             and not re.search(r'[\x00-\x20\x7f\\?#%@]', value))
    parsed = urlsplit(value)
    port = parsed.port
    host = parsed.hostname or ''
    _require(parsed.path in ('', '/') and host and port != 0 and parsed.username is None
             and not parsed.netloc.endswith(':'))
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if parsed.scheme == 'http':
        _require(allow_loopback_http and (host == 'localhost' or bool(address and address.is_loopback)))
        default = 80
    else:
        _require(parsed.scheme == 'https')
        if address:
            _require(address.is_global and not address.is_multicast and not address.is_reserved)
        else:
            labels = host.split('.')
            _require(len(host) <= 253 and len(labels) >= 2
                     and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)
                     and re.search(r'[a-z]', labels[-1])
                     and labels[-1] not in ('localhost', 'local', 'internal', 'lan', 'home'))
        default = 443
    authority = ('[' + host + ']') if ':' in host else host
    _require(parsed.netloc.lower() == authority + (':' + str(port) if port else ''))
    return parsed.scheme + '://' + authority + (':' + str(port) if port and port != default else '')


def parse_invitation(text, *, allow_loopback_http=False):
    """Accept only the base64url machine line; ignore all prose and command text."""
    try:
        _require(isinstance(text, str) and len(text) <= 65536 and len(text.encode('utf-8')) <= 65536)
        body = text.rstrip().splitlines()
        _require(len(body) >= 3 and body[0] == INVITE_BEGIN and body[-1] == INVITE_END
                 and body.count(INVITE_BEGIN) == body.count(INVITE_END) == 1)
        lines = [line[len(INVITE_PREFIX):] for line in body if line.startswith(INVITE_PREFIX)]
        _require(len(lines) == 1 and len(lines[0]) <= 4096 and re.fullmatch(r'[A-Za-z0-9_-]+', lines[0]))
        encoded = lines[0]
        raw = base64.b64decode(encoded + '=' * (-len(encoded) % 4), altchars=b'-_', validate=True)
        _require(base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii') == encoded)
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs)
        _require(isinstance(obj, dict) and set(obj) == {'v', 'relay', 'space', 'code', 'expires', 'peer', 'role'})
        _require(type(obj['v']) is int and obj['v'] == 1 and obj['role'] == 'member'
                 and _valid(SPACE, obj['space']) and re.fullmatch(r'[0-9a-f]{32}', obj['code']))
        peer = obj['peer']
        _require(isinstance(peer, dict) and set(peer) == {'device', 'session'} and _valid(NAME, peer['device'])
                 and _valid(PEER_SESSION, peer['session']) and peer['device'] not in RESERVED)
        return Invitation(_relay_url(obj['relay'], allow_loopback_http), obj['space'], obj['code'],
                          _expiry(obj['expires']), peer['device'], peer['session'])
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise InvitationError('Invalid Agent Msg Delivery invitation.') from None


def _canonical_config(cfg, allow_loopback_http):
    try:
        return _relay_url(cfg['url'], allow_loopback_http)
    except (ValueError, KeyError, TypeError):
        return None


def _configured(invite, allow_loopback_http):
    configs = relay_client.load_spaces(migrate=False)
    same = [cfg for cfg in configs if cfg.get('space') == invite.space
            or _canonical_config(cfg, allow_loopback_http) == invite.relay]
    if not same:
        return None, configs
    if (len(same) != 1 or same[0].get('space') != invite.space
            or _canonical_config(same[0], allow_loopback_http) != invite.relay
            or not _valid(NAME, same[0].get('device')) or same[0]['device'] in RESERVED):
        raise InvitationError('The configured space conflicts with the invitation.')
    return same[0], configs


def _device_name(configs, invite):
    for cfg in configs:
        name = cfg.get('device')
        if _valid(NAME, name) and name not in RESERVED and name != invite.peer_device:
            return name
    try:
        raw = socket.gethostname().split('.', 1)[0].lower()
    except OSError:
        raw = 'device'
    name = re.sub('[^a-z0-9]+', '-', raw[:128]).strip('-')[:24].rstrip('-') or 'device'
    return name + '-' + _digest([raw, str(relay_client.home().absolute())])[:7]


def _client(relay, *, public_only, token=None, ca=None):
    return relay_client.RelayClient(relay, token, timeout=8, ca=ca, max_response_bytes=512 * 1024,
                                   public_network_only=public_only)


def _directory():
    root = relay_client.home().expanduser().resolve() / 'onboarding-v1'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = root.lstat()
    if not stat.S_ISDIR(st.st_mode) or root.resolve() != root or (
        os.name != 'nt' and (st.st_uid != os.getuid() or st.st_mode & 0o077)
    ):
        raise OSError('Unsafe onboarding state directory.')
    return root


@contextmanager
def _operation_lock(directory):
    """Dedicated cross-process lock, not a vendor configuration or Store lock."""
    path = directory / 'operation.lock'
    if path.is_symlink() or path.resolve() != path:
        raise OSError('Unsafe onboarding lock.')
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'r+b') as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError('Unsafe onboarding lock.')
        try:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                if st.st_size == 0:
                    handle.write(b'\0')
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                raise _Busy() from None
            raise
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _read_record(path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 4096 or path.resolve() != path:
        raise OSError('Unsafe onboarding state.')
    record = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_pairs)
    if (not isinstance(record, dict)
            or not {'fingerprint', 'target', 'device', 'stage', 'binding'} <= set(record)
            or set(record) - {'fingerprint', 'target', 'device', 'stage', 'binding', 'relay', 'peer', 'session'}
            or not _valid(HEX, record['fingerprint']) or not _valid(HEX, record['target'])
            or not _valid(NAME, record['device']) or record['stage'] not in STAGES
            or (record['binding'] is not None and not _valid(HEX, record['binding']))
            or (record['stage'] not in ('joining', 'rejected') and record['binding'] is None)):
        raise OSError('Invalid onboarding state.')
    if record['stage'] in ('probing', 'queued', 'delivered') and ('peer' not in record or 'relay' not in record or 'session' not in record):
        # A journal made by a previous adapter still fences duplicate writes,
        # but lacks the public metadata required for independent receipt reads.
        return record
    if set(record) & {'relay', 'peer', 'session'}:
        peer = record.get('peer')
        if (not isinstance(peer, dict) or set(peer) != {'device', 'session'}
                or not _valid(NAME, peer['device']) or peer['device'] in RESERVED
                or not _valid(PEER_SESSION, peer['session']) or not _valid(NAME, record.get('session'))
                or _relay_url(record.get('relay'), True) != record['relay']):
            raise OSError('Invalid onboarding receipt scope.')
    return record


def _write_record(path, record, stage):
    data = dict(record, stage=stage)
    fd, name = tempfile.mkstemp(prefix='.state-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, separators=(',', ':'))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        if os.name != 'nt':
            dirfd = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return data


def _matches_scope(info, invite):
    try:
        return (isinstance(info, dict) and info.get('role') == 'member' and info.get('onboarding') == invite.scope
                and _expiry(info.get('expires')) == invite.expires and time.time() < info['expires'])
    except InvitationError:
        return False


def _peer_published(client, invite):
    directory = client.directory()
    if not isinstance(directory, list):
        return False
    matches = [device for device in directory if isinstance(device, dict) and device.get('name') == invite.peer_device]
    if len(matches) != 1 or not isinstance(matches[0].get('sessions'), list):
        return False
    return sum(isinstance(s, dict) and s.get('name') == invite.peer_session and s.get('listed') is not False
               for s in matches[0]['sessions']) == 1


def _binding(cfg):
    return _digest([cfg['device'], cfg['token'], cfg.get('ca')])


def _same_membership(invite, cfg, allow_loopback_http):
    latest, _ = _configured(invite, allow_loopback_http)
    return latest is not None and _binding(latest) == _binding(cfg)


def _verified_client(invite, cfg, *, public_only):
    _require(_valid(TOKEN, cfg.get('token')))
    client = _client(invite.relay, token=cfg['token'], ca=cfg.get('ca'), public_only=public_only)
    identity = client.me()
    _require(isinstance(identity, dict) and (identity.get('device'), identity.get('role')) == (cfg['device'], 'member'))
    return client


def _ack(reply, peer, probe_id):
    if not isinstance(reply, dict) or reply.get('peer') != peer or reply.get('id', probe_id) != probe_id:
        return None
    return reply.get('status') if reply.get('status') in ('queued', 'delivered') else None


def _probe_id(record):
    return _digest([record['fingerprint'], record['target'], record['device'], 'probe'])[:32]


def _trusted_session_id(value):
    return _valid(re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{5,255}'), value)


def accept_invitation(text, session_id, *, store=None, allow_loopback_http=False):
    """Bind to the exact current session ID supplied by the trusted DSH adapter.

    `ok` can include a verified join with pending receipt; only `complete`
    confirms the exact peer session at the peer connector, not a model reply.
    The loopback override is test injection only, never invite/host config.
    """
    try:
        invite = parse_invitation(text, allow_loopback_http=allow_loopback_http)
    except InvitationError:
        return {'ok': False, 'status': 'invalid_invitation'}
    if not _trusted_session_id(session_id):
        return {'ok': False, 'status': 'untrusted_session'}
    if os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG'):
        return {'ok': False, 'status': 'unsupported_config_override'}

    def result(status, ok=False, **fields):
        return {'ok': ok, 'status': status, 'space': invite.space, **fields}

    try:
        directory = _directory()
        with _operation_lock(directory):
            return _accept(invite, session_id, directory, store, allow_loopback_http, result)
    except _Busy:
        return result('busy')
    except Exception:
        # Never disclose underlying exception payloads, credentials, or mail.
        return result('onboarding_unavailable')


def _accept(invite, session_id, directory, store, allow_loopback_http, result):
    path = directory / (invite.space + '.json')
    record = _read_record(path)
    target = _digest([session_id])
    if record is not None and (record['target'], record['fingerprint']) != (target, invite.fingerprint):
        return result('local_conflict')
    try:
        cfg, configs = _configured(invite, allow_loopback_http)
    except InvitationError:
        return result('local_conflict')
    if record is not None and record['stage'] == 'rejected':
        return result('invite_rejected')
    if record is not None and cfg is None:
        return result('join_unconfirmed' if record['stage'] == 'joining' else 'local_conflict')
    if record is not None and record['stage'] == 'joining' and record['binding'] is None:
        return result('join_unconfirmed')
    if record is not None and cfg is not None and (record['device'] != cfg['device'] or
            (record['binding'] is not None and record['binding'] != _binding(cfg))):
        return result('local_conflict')
    if record is None and time.time() >= invite.expires:
        return result('expired_invitation')

    store = store if store is not None else inbox_store.Store(inbox_store.default_runtime())
    try:
        store.configure_onboarding_session(session_id, invite.space, check_only=True, expected_config=cfg)
    except inbox_store.Refused:
        return result('local_conflict')
    if cfg is None or record is None:
        try:
            client = _client(invite.relay, ca=cfg.get('ca') if cfg else None, public_only=not allow_loopback_http)
            info = client.invite_info(invite.code)
        except relay_client.RelayError as error:
            return result('invite_rejected' if error.status in (400, 401, 403, 404, 410) else 'relay_unavailable')
        if not _matches_scope(info, invite):
            return result('invitation_scope_mismatch')
    is_new = cfg is None
    if is_new:
        try:
            latest, configs = _configured(invite, allow_loopback_http)
            if latest is not None:
                return result('local_conflict')
            store.configure_onboarding_session(session_id, invite.space, check_only=True)
        except (InvitationError, inbox_store.Refused):
            return result('local_conflict')
        name = _device_name(configs, invite)
        if name == invite.peer_device:
            return result('local_conflict')
        record = _write_record(path, {'fingerprint': invite.fingerprint, 'target': target,
                                       'device': name, 'binding': None}, 'joining')
        try:
            joined = client.join(invite.code, name, onboarding=invite.scope)
        except relay_client.RelayError as error:
            if error.status in (400, 401, 403, 404, 409, 410):
                _write_record(path, record, 'rejected')
                return result('invite_rejected')
            return result('join_unconfirmed')
        except Exception:
            return result('join_unconfirmed')
        if (not isinstance(joined, dict) or (joined.get('device'), joined.get('role')) != (name, 'member')
                or not _valid(TOKEN, joined.get('token'))):
            return result('join_unconfirmed')
        cfg = {'url': invite.relay, 'space': invite.space, 'device': name, 'token': joined['token'], 'joinedAt': time.time()}
        try:
            # Record the actual credential generation, but never the credential itself.
            record = _write_record(path, dict(record, binding=_binding(cfg)), 'joining')
        except Exception:
            return result('join_unconfirmed')
    if cfg['device'] == invite.peer_device:
        return result('local_conflict')
    try:
        client = _verified_client(invite, cfg, public_only=not allow_loopback_http)
        if not is_new and not _same_membership(invite, cfg, allow_loopback_http):
            return result('local_conflict')
    except (InvitationError, relay_client.RelayError):
        return result('join_unconfirmed' if is_new else 'membership_unverified')
    try:
        # Install only after the Store has isolated the Space and bound the desk.
        profile = store.configure_onboarding_session(session_id, invite.space, install_config=cfg if is_new else None,
                                                     expected_config=None if is_new else cfg)
    except inbox_store.Refused:
        return result('join_unconfirmed' if is_new else 'local_conflict')
    except (OSError, relay_client.RelayError):
        return result('join_unconfirmed' if is_new else 'local_configuration_unverified')
    if record is None or record['stage'] == 'joining':
        record = _write_record(path, {'fingerprint': invite.fingerprint, 'target': target, 'device': cfg['device'],
                                      'binding': _binding(cfg)}, 'joined')
    session = (profile.get('name') or (profile.get('session') or {}).get('name')) if isinstance(profile, dict) else None
    if not _valid(NAME, session):
        return result('local_configuration_unverified')
    fields = {'device': cfg['device'], 'session': session}
    probe_id = _probe_id(record)
    record = dict(record, relay=invite.relay, peer=invite.peer, session=session)
    if record['stage'] == 'joined':
        try:
            if not client.supports('onboardingProbes'):
                return result('peer_ack_unavailable', True, **fields, ack='pending')
            if not _peer_published(client, invite):
                return result('peer_unavailable', True, **fields, ack='pending')
            published = store.published(space=invite.space)
            if not any(row.get('name') == session and row.get('front') is True and row.get('listed') is True for row in published):
                return result('local_configuration_unverified')
            if not _same_membership(invite, cfg, allow_loopback_http):
                return result('local_conflict')
            client.put_sessions(published)
            if not _same_membership(invite, cfg, allow_loopback_http):
                return result('local_conflict')
        except (relay_client.RelayError, OSError):
            return result('relay_unavailable', True, **fields, ack='pending')
        record = _write_record(path, record, 'probing')
        try:
            state = _ack(client.onboarding_probe(probe_id, invite.peer, session), invite.peer, probe_id)
            if state:
                record = _write_record(path, record, state)
        except Exception:
            pass  # Never resend an unconfirmed probe; only read its receipt.
    if record['stage'] in ('probing', 'queued'):
        try:
            if not _same_membership(invite, cfg, allow_loopback_http):
                return result('local_conflict')
            state = _ack(client.onboarding_receipt(probe_id), invite.peer, probe_id)
            if state:
                record = _write_record(path, record, state)
        except Exception:
            pass
    if record['stage'] == 'delivered':
        return result('complete', True, **fields, handshakeId=probe_id, ack='delivered')
    return result('pending_ack', True, **fields, handshakeId=probe_id, ack='pending')


def invitation_status(session_id, *, handshake_id=None, allow_loopback_http=False):
    """Read only a receipt owned by the adapter's exact session. Never retry writes."""
    if not _trusted_session_id(session_id):
        return {'ok': False, 'status': 'untrusted_session'}
    if handshake_id is not None and not _valid(re.compile(r'[a-f0-9]{32}'), handshake_id):
        return {'ok': False, 'status': 'not_found'}
    if os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG'):
        return {'ok': False, 'status': 'unsupported_config_override'}
    try:
        directory = relay_client.home().expanduser().resolve() / 'onboarding-v1'
        if not directory.is_dir():
            return {'ok': False, 'status': 'no_onboarding'}
        directory = _directory()
        target = _digest([session_id])
        matches = []
        for path in sorted(directory.glob('*.json')):
            if not _valid(SPACE, path.stem):
                continue
            record = _read_record(path)
            if not record or record['target'] != target or record['stage'] not in ('probing', 'queued', 'delivered'):
                continue
            if not {'relay', 'peer', 'session'} <= record.keys():
                continue
            probe_id = _probe_id(record)
            if handshake_id is None or probe_id == handshake_id:
                matches.append((path.stem, record, probe_id))
        if len(matches) != 1:
            return {'ok': False, 'status': 'no_onboarding' if not matches else 'local_conflict'}
        space, record, probe_id = matches[0]
        relay = _relay_url(record['relay'], allow_loopback_http)
        configs = [cfg for cfg in relay_client.load_spaces(migrate=False) if cfg.get('space') == space]
        cfg = configs[0] if len(configs) == 1 else None
        if not cfg or _canonical_config(cfg, allow_loopback_http) != relay or _binding(cfg) != record['binding']:
            return {'ok': False, 'status': 'local_conflict'}
        if not _valid(TOKEN, cfg.get('token')):
            return {'ok': False, 'status': 'membership_unverified'}
        client = _client(relay, token=cfg['token'], ca=cfg.get('ca'), public_only=not allow_loopback_http)
        received = _ack(client.onboarding_receipt(probe_id), record['peer'], probe_id)
        configs = [item for item in relay_client.load_spaces(migrate=False) if item.get('space') == space]
        if len(configs) != 1 or _canonical_config(configs[0], allow_loopback_http) != relay or _binding(configs[0]) != record['binding']:
            return {'ok': False, 'status': 'local_conflict'}
        delivered = received == 'delivered'
        return {'ok': True, 'status': 'complete' if delivered else 'pending_ack', 'space': space,
                'device': record['device'], 'session': record['session'], 'handshakeId': probe_id,
                'ack': 'delivered' if delivered else 'pending'}
    except relay_client.RelayError:
        return {'ok': False, 'status': 'relay_unavailable'}
    except Exception:
        return {'ok': False, 'status': 'onboarding_unavailable'}


class _PrivateArgs(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally displays arbitrary unknown/invalid argument values.
        raise ValueError('Invalid onboarding command.')


def main(argv=None):
    parser = _PrivateArgs(allow_abbrev=False)
    parser.add_argument('operation', choices=('join', 'status'))
    parser.add_argument('--session', required=True)
    parser.add_argument('--handshake')
    try:
        args = parser.parse_args(argv)
        if args.operation == 'join' and args.handshake is None:
            raw = sys.stdin.buffer.read(65537)
            out = (accept_invitation(raw.decode('utf-8'), args.session) if len(raw) <= 65536
                   else {'ok': False, 'status': 'invalid_invitation'})
        elif args.operation == 'status':
            out = invitation_status(args.session, handshake_id=args.handshake)
        else:
            raise ValueError('Invalid onboarding command.')
    except (ValueError, OSError):
        out = {'ok': False, 'status': 'invalid_invitation'}
    print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))
    return 0  # Safe protocol response; the adapter reads the structured outcome.


if __name__ == '__main__':
    raise SystemExit(main())
