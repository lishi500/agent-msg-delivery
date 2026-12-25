import errno
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inbox_store import Refused, Store, StoreError  # noqa: E402


class StateRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='agent-msg-state-tests-')
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.backup = self.store.root / 'state.json.lkg'
        self.checkpoint = self.store.root / 'state.json.checkpoint'

    def load(self):
        with self.store._locked():
            return self.store._load()

    def test_zeroed_state_recovers_latest_routing_and_fences_auto_without_touching_inbox(self):
        s = self.store
        s.set_spaces(['alpha', 'beta'])
        sid = s.register_named('windows-review', host='claude', space='alpha')
        s.set_front_desk(sid, space='beta')
        native = 'pull-opencode-' + 'a' * 32
        s.register_pull('native-review', 'opencode', native)
        legacy_grant = s.enable_auto(sid)
        native_grant = s.pull_auto(native, 'opencode', 'enable')
        attempted = s.add('synthetic', 'held', to=sid)
        s.reserve(attempted['id'], sid, 'auto', epoch=legacy_grant['epoch'])
        uncertain = s.add('synthetic', 'unknown', to=sid)
        s.reserve(uncertain['id'], sid, 'manual')
        s.finish(uncertain['id'], 'unknown', thread_id=sid)
        queue = s.inbox.read_bytes()
        previous = self.load()[1]
        zeros = b'\0' * 10270
        s.state.write_bytes(zeros)
        self.assertEqual(Store.inspect_state(s.root), {'status': 'recoverable'})
        self.assertEqual(s.state.read_bytes(), zeros)
        self.assertEqual(list(s.root.glob('state.json.corrupt-*')), [])
        with self.assertRaisesRegex(StoreError, 'requires the Store lock'):
            s._load()

        _, restored = self.load()
        for key in ('sessions', 'spaces', 'spaceDesks', 'frontDesk'):
            self.assertEqual(restored[key], previous[key])
        self.assertEqual(restored['auto'], {})
        self.assertGreater(restored['autoEpoch'][sid], legacy_grant['epoch'])
        self.assertGreater(restored['autoEpoch'][native], native_grant['epoch'])
        with self.assertRaisesRegex(Refused, 'Auto settings changed before handoff'):
            s.resume_reservation(attempted['id'], sid, check_auto=True)
        with self.assertRaises(Refused):
            s.pull_auto(native, 'opencode', 'resume', epoch=native_grant['epoch'], lease=native_grant['lease'])
        self.assertEqual(s.inbox.read_bytes(), queue)
        self.assertEqual([p.read_bytes() for p in s.root.glob('state.json.corrupt-*')], [zeros])
        self.assertEqual(Store.inspect_state(s.root), {'status': 'ok', 'recoveredAt': restored['stateRecovery']['at']})
        self.assertEqual(json.loads(self.backup.read_text(encoding='utf-8'))['state']['auto'], {})
        if os.name != 'nt':
            for path in (s.state, s.inbox, self.backup, self.checkpoint, *s.root.glob('state.json.corrupt-*')):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_validation_never_consults_handcrafted_backup_or_replaces_bad_primary(self):
        s = self.store
        legacy = s.root / 'state.bak'
        legacy.write_text('{"sessions":{"manual-id":{"name":"manually-copied"}}}', encoding='utf-8')
        malformed = b'bad-state-private-data'
        s.state.write_bytes(malformed)
        files = set(p.name for p in s.root.iterdir())
        self.assertEqual(Store.inspect_state(s.root), {'status': 'unavailable'})
        self.assertEqual(files, set(p.name for p in s.root.iterdir()))
        with self.assertRaisesRegex(StoreError, 'no verified current checkpoint') as failure:
            self.load()
        self.assertNotIn(malformed.decode(), str(failure.exception))
        self.assertEqual(s.state.read_bytes(), malformed)
        self.assertEqual(list(s.root.glob('state.json.corrupt-*')), [])

    def test_managed_backup_rejected_when_checksum_or_runtime_binding_is_wrong(self):
        s = self.store
        sid = s.register_named('windows-review')
        pristine = self.backup.read_bytes()
        bad = json.loads(pristine)
        bad['state']['sessions'][sid]['name'] = 'changed-on-disk'
        self.backup.write_text(json.dumps(bad), encoding='utf-8')
        self.assertEqual(s.find('windows-review'), sid)  # valid primary wins
        s.state.write_bytes(b'\0' * 10)
        with self.assertRaisesRegex(StoreError, 'no verified current checkpoint'):
            self.load()
        other = Store(s.root / 'other-inbox')
        other._atomic_bytes(other.root / self.backup.name, pristine)
        other._atomic_bytes(other.root / self.checkpoint.name, self.checkpoint.read_bytes())
        other.state.write_bytes(b'\0' * 10)
        self.assertEqual(Store.inspect_state(other.root), {'status': 'unavailable'})
        with other._locked(), self.assertRaisesRegex(StoreError, 'no verified current checkpoint'):
            other._load()

    def test_interrupted_backup_write_cannot_revive_old_sharing(self):
        s = self.store
        s.set_spaces(['alpha'])
        sid = s.register_named('windows-review', space='alpha')
        before = self.backup.read_bytes()
        replace = os.replace

        def fail_backup(src, target):
            if Path(target) == self.backup:
                raise OSError(errno.EIO, 'synthetic interruption during sealed checkpoint')
            return replace(src, target)

        with patch('inbox_store.os.replace', side_effect=fail_backup), self.assertRaises(OSError):
            s.set_profile(sid, shared=False, space='alpha')
        # The primary replacement did commit, but the previous checkpoint is not
        # a permission source for a corrupt primary after that replacement.
        self.assertEqual(s.published(space='alpha'), [])
        self.assertEqual(self.backup.read_bytes(), before)
        s.state.write_bytes(b'\0' * 50)
        self.assertEqual(Store.inspect_state(s.root), {'status': 'unavailable'})
        with self.assertRaisesRegex(StoreError, 'no verified current checkpoint'):
            self.load()

    def test_fsync_failure_does_not_replace_inbox_or_clobber_old_tmp(self):
        s = self.store
        sid = s.register_named('windows-review')
        message = s.add('fixture', 'current pending message', to=sid)
        contents = s.inbox.read_bytes()
        old_temp = s.inbox.with_suffix('.tmp')
        old_temp.write_text('another writer or prior incident', encoding='utf-8')
        with patch('inbox_store.os.fsync', side_effect=OSError(errno.EIO, 'injected write failure')), self.assertRaises(OSError):
            s.dismiss(message['id'], sid)
        self.assertEqual(s.inbox.read_bytes(), contents)
        self.assertEqual(old_temp.read_text(encoding='utf-8'), 'another writer or prior incident')
        self.assertEqual(list(s.root.glob('.inbox.json-*.tmp')), [])

    def test_atomic_writes_sync_before_replace_and_use_unique_sibling_paths(self):
        s = self.store
        events, temp_names = [], []
        sync, replace = os.fsync, os.replace

        def record_sync(fd):
            events.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            return sync(fd)

        def record_replace(src, target):
            src, target = Path(src), Path(target)
            self.assertEqual(src.parent, target.parent)
            self.assertTrue(src.name.startswith('.' + target.name + '-'))
            self.assertNotIn(src, temp_names)
            temp_names.append(src)
            events.append('replace')
            return replace(src, target)

        with patch('inbox_store.os.fsync', side_effect=record_sync), patch('inbox_store.os.replace', side_effect=record_replace):
            s.add('fixture', 'one')
            s.add('fixture', 'two')
        self.assertEqual(events, (['file', 'replace'] if os.name == 'nt' else ['file', 'replace', 'directory']) * 2)
        self.assertEqual(len(temp_names), 2)

    def test_windows_replace_retries_only_contention_and_gives_up(self):
        sharing = OSError(errno.EACCES, 'synthetic sharing violation')
        sharing.winerror = 32
        locked = OSError(errno.EACCES, 'synthetic lock violation')
        locked.winerror = 33
        denied = PermissionError(errno.EACCES, 'synthetic permanent access denial')
        denied.winerror = 5
        disk_full = OSError(errno.ENOSPC, 'synthetic disk full')
        disk_full.winerror = 112
        with patch('inbox_store.os.name', 'nt'), patch('inbox_store.time.sleep') as sleep:
            with patch('inbox_store.os.replace', side_effect=[sharing, locked, None]) as replace:
                Store._replace_file('checked-temp', 'primary')
                self.assertEqual(replace.call_count, 3)
                self.assertEqual(sleep.call_count, 2)
            sleep.reset_mock()
            with patch('inbox_store.os.replace', side_effect=locked) as replace, self.assertRaises(OSError):
                Store._replace_file('checked-temp', 'primary')
            self.assertEqual(replace.call_count, 5)
            self.assertEqual(sleep.call_count, 4)
            sleep.reset_mock()
            with patch('inbox_store.os.replace', side_effect=[denied, None]) as replace:
                Store._replace_file('checked-temp', 'primary')  # a reader had the file open for a moment
            self.assertEqual(replace.call_count, 2)
            with patch('inbox_store.os.replace', side_effect=denied) as replace, self.assertRaises(PermissionError):
                Store._replace_file('checked-temp', 'primary')
            self.assertEqual(replace.call_count, 5)
            sleep.reset_mock()
            with patch('inbox_store.os.replace', side_effect=disk_full) as replace, self.assertRaises(OSError):
                Store._replace_file('checked-temp', 'primary')
            replace.assert_called_once()
            sleep.assert_not_called()
        with patch('inbox_store.os.name', 'posix'), patch('inbox_store.time.sleep') as sleep:
            with patch('inbox_store.os.replace', side_effect=sharing) as replace, self.assertRaises(OSError):
                Store._replace_file('checked-temp', 'primary')
            replace.assert_called_once()
            sleep.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows refuses to replace a file that is open for reading')
    def test_a_write_waits_out_a_reader_that_has_the_inbox_open(self):
        s = self.store
        s.add('fixture', 'one')
        reader = open(s.inbox, 'rb')
        timer = threading.Timer(0.1, reader.close)
        timer.start()
        try:
            s.add('fixture', 'two')
        finally:
            timer.join()
            reader.close()
        self.assertEqual(len(json.loads(s.inbox.read_text(encoding='utf-8'))), 2)

    def test_missing_primary_is_not_treated_as_empty_after_initialization(self):
        s = self.store
        missing_root = s.root / 'never-created'
        self.assertEqual(Store.inspect_state(missing_root), {'status': 'uninitialized'})
        self.assertFalse(missing_root.exists())
        sid = s.register_named('windows-review')
        s.add('fixture', 'addressed message', to=sid)
        s.state.unlink()
        self.assertEqual(Store.inspect_state(s.root), {'status': 'recoverable'})
        self.assertFalse(s.state.exists())
        self.assertEqual(s.find('windows-review'), sid)
        self.assertEqual(list(s.root.glob('state.json.corrupt-*')), [])
        s.state.unlink()
        self.backup.unlink()
        with self.assertRaisesRegex(StoreError, 'no verified current checkpoint'):
            self.load()
        self.assertFalse(s.state.exists())

    def test_bad_inbox_is_never_replaced_and_prevents_state_recovery(self):
        s = self.store
        s.register_named('windows-review')
        malformed_inbox = b'never roll back these bytes'
        malformed_state = b'\0' * 20
        s.inbox.write_bytes(malformed_inbox)
        s.state.write_bytes(malformed_state)
        with self.assertRaisesRegex(StoreError, 'inbox.json is unreadable'):
            self.load()
        self.assertEqual(s.state.read_bytes(), malformed_state)
        self.assertEqual(s.inbox.read_bytes(), malformed_inbox)
        self.assertEqual(list(s.root.glob('state.json.corrupt-*')), [])
