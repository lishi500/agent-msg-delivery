"""Native Canvas-owned delivery worker; renderer lifetime never owns Auto."""
import json
import re
import secrets
import socket
import threading
import time


class ReservationRefused(ValueError):
    """The store declined before any SDK send was attempted."""


class CanvasDelivery:
    def __init__(self, tools, channel, timeout=20, *, interval=3, start_worker=True):
        if tools.host != 'copilot':
            raise ValueError('Native Canvas delivery is only supported for Copilot.')
        self.tools, self.channel, self.timeout = tools, channel, timeout
        self.lock = threading.Lock()  # duplex RPC framing must stay serialized
        self.control = threading.RLock()
        self.buffer = b''
        self.auto_epoch = self.auto_lease = None
        self.desired = False
        self.reason = ''
        self.generation = 0
        self.closed = threading.Event()
        self.wake = threading.Event()
        self.interval = interval
        self.worker = None
        if start_worker:
            self.worker = threading.Thread(target=self._run, name='copilot-canvas-auto', daemon=True)
            self.worker.start()

    def _request(self, fields, admit=None):
        with self.lock:
            if admit is not None and not admit():
                raise ValueError('Native Auto was cancelled before handoff.')
            correlation = secrets.token_hex(16)
            request = dict(fields, id=correlation)
            deadline = time.monotonic() + self.timeout
            self.channel.settimeout(self.timeout)
            self.channel.sendall(json.dumps(request, ensure_ascii=False).encode() + b'\n')
            while True:
                while b'\n' not in self.buffer:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Canvas handoff timed out.')
                    self.channel.settimeout(remaining)
                    block = self.channel.recv(16384)
                    if not block:
                        raise OSError('Canvas connection closed.')
                    self.buffer += block
                    if len(self.buffer) > 4096:
                        raise ValueError('Invalid Canvas reply.')
                line, self.buffer = self.buffer.split(b'\n', 1)
                reply = json.loads(line)
                if not isinstance(reply, dict):
                    raise ValueError('Invalid Canvas reply.')
                if reply.get('id') != correlation:
                    continue  # A late completion never starts another handoff.
                return reply

    def _status(self):
        reply = self._request({'method': 'status'})
        return reply.get('ok') is True and reply.get('available') is True

    def _send(self, message_id, prompt, admit=None):
        reply = self._request({'method': 'deliver', 'messageId': message_id, 'prompt': prompt}, admit=admit)
        return reply.get('ok') is True and isinstance(reply.get('messageId'), str) and 0 < len(reply['messageId']) <= 256

    def _store(self):
        return self.tools.core.Store(self.tools.runtime)

    def call(self, args):
        if not isinstance(args, dict) or not {'id'} <= set(args) or set(args) - {'id', 'mode', 'epoch', 'lease'} or not isinstance(args['id'], str) or not re.fullmatch('[0-9a-f]{12,32}', args['id']):
            raise ValueError('An exact message ID is required.')
        mode = args.get('mode', 'manual')
        if mode not in ('manual', 'auto') or (mode == 'manual' and ('epoch' in args or 'lease' in args)):
            raise ValueError('Invalid delivery mode.')
        with self.control:
            if self.closed.is_set():
                raise ValueError('Native Canvas is closed.')
            if mode == 'auto' and (not self.desired or not self.auto_lease or args.get('epoch') != self.auto_epoch or args.get('lease') != self.auto_lease):
                raise ValueError('Auto is not enabled by this Canvas.')
            generation = self.generation
        return self._deliver(args, mode, generation)

    def _auto_current(self, generation, epoch, lease):
        with self.control:
            return (not self.closed.is_set() and self.desired and self.generation == generation
                    and self.auto_epoch == epoch and self.auto_lease == lease)

    def _deliver(self, args, mode, generation=None):
        store = self._store()
        mid, host = self.tools.mailbox_id, self.tools.host
        epoch, lease = args.get('epoch'), args.get('lease')
        # Check SDK liveness before reservation. The Node sender independently
        # checks its original session again immediately before submitting.
        if mode == 'auto' and not self._status():
            raise ValueError('Original native session is unavailable.')
        with self.control:
            if self.closed.is_set() or (mode == 'auto' and not self._auto_current(generation, epoch, lease)):
                raise ValueError('Native delivery was cancelled before reservation.')
            try:
                reserved = store.pull_reserve(mid, host, args['id'], mode, epoch=epoch, lease=lease)
            except self.tools.core.Refused as error:
                raise ReservationRefused(str(error)) from None

        def admit():
            if mode == 'manual':
                return not self.closed.is_set()
            # Recheck after waiting on private I/O, including replacement by a
            # different worker/process while this worker was queued.
            with self.control:
                return (self._auto_current(generation, epoch, lease)
                        and store.pull_auto_handoff_allowed(mid, host, reserved['id'], epoch=epoch, lease=lease))

        submitted = False
        try:
            submitted = self._send(reserved['id'], reserved['deliveryText'], admit=admit)
        except (OSError, ValueError, TypeError, self.tools.core.Refused, self.tools.core.StoreError):
            pass
        status = 'submitted' if submitted else 'unknown'
        try:
            store.pull_finish(self.tools.mailbox_id, self.tools.host, reserved['id'], status)
        except (self.tools.core.Refused, self.tools.core.StoreError, OSError):
            return {'ok': False, 'status': 'unknown', 'id': reserved['id'], 'notice': 'Handoff may have succeeded, but its final state could not be recorded. Do not retry.'}
        return {'ok': submitted, 'status': status, 'id': reserved['id'],
                'notice': 'Submitted to this Canvas conversation.' if submitted else 'Handoff outcome unknown. Do not retry.'}

    def _view(self):
        state = 'paused' if self.reason else ('active' if self.desired else 'off')
        value = {'state': state}
        if self.auto_lease:
            value.update(epoch=self.auto_epoch, lease=self.auto_lease)
        if self.reason:
            value['reason'] = self.reason
        return {'auto': value, 'workerOwned': True}

    def auto_call(self, args):
        if not isinstance(args, dict) or set(args) - {'operation', 'epoch', 'lease'} or args.get('operation') not in ('enable', 'disable', 'heartbeat', 'state'):
            raise ValueError('Invalid Auto control.')
        operation = args['operation']
        with self.control:
            if self.closed.is_set():
                raise ValueError('Native Canvas is closed.')
            if operation != 'enable':
                if operation == 'disable':
                    if self.auto_lease and (args.get('epoch', self.auto_epoch) != self.auto_epoch or args.get('lease', self.auto_lease) != self.auto_lease):
                        raise ValueError('This Canvas does not own that Auto lease.')
                    self._disable()
                return self._view()  # Never waits for SDK I/O.
            if 'epoch' in args or 'lease' in args:
                raise ValueError('Enable takes no lease input.')
            generation = self.generation
        # Status may take seconds. Manual cancellation invalidates this result.
        available = self._status()
        with self.control:
            if self.closed.is_set() or generation != self.generation:
                return self._view()
            if not available:
                raise ValueError('Original native session is unavailable.')
            auto = self._store().pull_auto(self.tools.mailbox_id, self.tools.host, 'enable')
            self.generation += 1
            self.auto_epoch, self.auto_lease = auto['epoch'], auto['lease']
            self.desired, self.reason = True, ''
            self.wake.set()
            return self._view()

    def _disable(self):
        self.generation += 1
        self.desired, self.reason = False, ''
        if self.auto_lease:
            try:
                self._store().pull_auto(self.tools.mailbox_id, self.tools.host, 'disable', epoch=self.auto_epoch, lease=self.auto_lease)
            except (self.tools.core.Refused, self.tools.core.StoreError, OSError):
                pass  # Never revoke another Canvas's replacement lease; worker is already off.
        self.auto_epoch = self.auto_lease = None

    def worker_tick(self):
        """One native cycle; no SDK I/O holds the UI state lock."""
        with self.control:
            if self.closed.is_set() or not self.desired or not self.auto_lease:
                return
            generation, epoch, lease = self.generation, self.auto_epoch, self.auto_lease
        try:
            available = self._status()
            with self.control:
                if not self._auto_current(generation, epoch, lease):
                    return
                if not available:
                    self.reason = 'Original native session is unavailable.'
                    return
                store = self._store()
                store.pull_auto(self.tools.mailbox_id, self.tools.host, 'resume', epoch=epoch, lease=lease)
                self.reason = ''
            pending = store.pull_next_auto_id(self.tools.mailbox_id, self.tools.host)
            if pending and self._auto_current(generation, epoch, lease):
                result = self._deliver({'id': pending, 'epoch': epoch, 'lease': lease}, 'auto', generation)
                if not result.get('ok'):
                    with self.control:
                        if self._auto_current(generation, epoch, lease):
                            self._disable()
                            self.reason = 'Delivery outcome unknown. Auto stopped; do not retry.'
        except ReservationRefused:
            # Another panel can deliver the selected item before our reservation.
            # Nothing was handed to the SDK; select again on the next tick.
            with self.control:
                if self._auto_current(generation, epoch, lease):
                    self.reason = 'Auto candidate or lease changed; waiting to recheck.'
        except self.tools.core.Refused:
            with self.control:
                if self._auto_current(generation, epoch, lease):
                    self._disable()
                    self.reason = 'Auto mailbox or lease was revoked or changed. Enable explicitly to continue.'
        except (OSError, ValueError, TypeError, self.tools.core.StoreError):
            # _deliver absorbs all ambiguous SDK/Store failures after reservation
            # and returns Unknown. Exceptions here precede the SDK handoff, so a
            # fresh status check can safely recover the same grant next tick.
            with self.control:
                if self._auto_current(generation, epoch, lease):
                    self.reason = 'Native Auto paused while the SDK or inbox is unavailable.'

    def _run(self):
        while not self.closed.is_set():
            self.wake.wait(self.interval)
            self.wake.clear()
            if not self.closed.is_set():
                self.worker_tick()

    def close(self):
        self.closed.set()
        self.wake.set()
        with self.control:
            self._disable()
        if self.worker and threading.current_thread() is not self.worker:
            self.worker.join(timeout=min(self.timeout + 1, 2))


def inherited_channel(fd):
    if type(fd) is not int or fd != 3:
        raise ValueError('Expected a private inherited Canvas channel.')
    return socket.socket(fileno=fd)
