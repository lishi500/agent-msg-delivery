"""Regression tests for the local Connector lock and stop protocol."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autostart


class ConnectorStop(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        self.path = autostart.lock_path(self.home)

    def test_unverified_or_legacy_owner_does_not_create_stop_request(self):
        for owner in (None, autostart._UNKNOWN_OWNER, (1212, None, None)):
            with self.subTest(owner=owner), patch.object(autostart, '_running_owner', return_value=owner):
                self.assertFalse(autostart.request_stop(self.home))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_stop_request_cannot_stop_a_replacement_with_reused_pid(self):
        pid = os.getpid()
        previous, replacement = 'a' * 32, 'b' * 32
        with patch.object(autostart, '_running_owner', return_value=(pid, previous, 123)):
            self.assertTrue(autostart.request_stop(self.home))
        old_marker = autostart.stop_path(self.home, previous)
        self.assertEqual(old_marker.read_bytes(), b'stop\n')
        # Include a leftover PID-only marker from an older client.
        autostart.stop_path(self.home).write_text(str(pid), encoding='ascii')
        with patch.dict(autostart._held, {self.path.resolve(): (None, pid, replacement)}):
            self.assertFalse(autostart.stop_requested(self.home))
            self.assertTrue(old_marker.exists())
            with patch.object(autostart, '_running_owner', return_value=(pid, replacement, 124)):
                self.assertTrue(autostart.request_stop(self.home))
            self.assertTrue(autostart.stop_requested(self.home))
            self.assertFalse(autostart.stop_requested(self.home))
            self.assertTrue(old_marker.exists())

    def windows_probe(self, started, byte_locked=True, legacy_byte_locked=False):
        return (
            patch.object(autostart, 'fcntl', None),
            patch.object(autostart, '_windows_open_probe', side_effect=lambda p: p.open('rb', buffering=0)),
            patch.object(autostart, '_windows_lock_held', side_effect=lambda _, offset=autostart.LOCK_AT:
                         byte_locked if offset == autostart.LOCK_AT else legacy_byte_locked),
            patch.object(autostart, '_windows_process_started', return_value=started),
        )

    def test_windows_owner_probe_requires_generation_creation_match(self):
        from contextlib import ExitStack
        self.path.write_bytes(b'v1 42 ' + b'a' * 32 + b' 123\n')
        mtime = self.path.stat().st_mtime_ns
        for started, expected in ((123, 42), (124, -1), (None, -1)):
            with self.subTest(started=started), ExitStack() as stack:
                for context in self.windows_probe(started):
                    stack.enter_context(context)
                self.assertEqual(autostart.running(self.home), expected)
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)
        self.assertEqual(list(self.home.iterdir()), [self.path])

    def test_windows_legacy_byte_lock_and_reused_legacy_pid(self):
        from contextlib import ExitStack
        self.path.write_bytes(b'42')
        changed = autostart._FILETIME_UNIX_EPOCH + self.path.stat().st_mtime_ns // 100
        for started, locked, old_lock, expected in (
            (changed - 1, True, False, 42), (changed + 1, True, False, -1),
            (changed - 1, False, True, -1), (changed - 1, False, False, None),
        ):
            with self.subTest(locked=locked, old_lock=old_lock, started=started), ExitStack() as stack:
                for context in self.windows_probe(started, locked, old_lock):
                    stack.enter_context(context)
                self.assertEqual(autostart.running(self.home), expected)
                self.assertFalse(autostart.request_stop(self.home))

    def test_acquire_does_not_replace_a_locked_legacy_record(self):
        from types import SimpleNamespace
        self.path.write_bytes(b'42')
        crt = SimpleNamespace(LK_NBLCK=1, locking=lambda *_: None)
        with patch.object(autostart, 'fcntl', None), patch.object(autostart, 'msvcrt', crt, create=True), \
                patch.object(autostart, '_windows_lock_held', return_value=True) as legacy_lock:
            self.assertFalse(autostart.acquire(self.home))
        self.assertEqual(legacy_lock.call_args.args[1], 0)
        self.assertEqual(self.path.read_bytes(), b'42')

    def test_lock_record_change_during_check_is_not_a_verified_owner(self):
        from contextlib import ExitStack
        self.path.write_bytes(b'v1 42 ' + b'a' * 32 + b' 123\n')

        def changed(_pid):
            self.path.write_bytes(b'v1 43 ' + b'b' * 32 + b' 124\n')
            return 123

        with ExitStack() as stack:
            for context in self.windows_probe(123):
                stack.enter_context(context)
            stack.enter_context(patch.object(autostart, '_windows_process_started', side_effect=changed))
            self.assertEqual(autostart.running(self.home), -1)
        self.assertEqual(list(self.home.iterdir()), [self.path])
