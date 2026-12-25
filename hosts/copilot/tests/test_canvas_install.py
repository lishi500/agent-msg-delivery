import os
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'core'))
import inbox_store

spec = importlib.util.spec_from_file_location('copilot_canvas_installer', ROOT / 'hosts/copilot/install_canvas.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class CanvasInstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='copilot-canvas-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runtime = self.root / 'inbox'
        self.store = inbox_store.Store(self.runtime)
        self.mailbox = 'pull-copilot-' + 'a' * 32
        self.store.register_pull('copilot', 'copilot', self.mailbox)

    def test_installs_owned_assets_without_modifying_inbox(self):
        self.store.add('tester', 'Canvas test', to=self.mailbox)
        before = self.store.state.read_bytes(), self.store.inbox.read_bytes()
        dest = self.root / 'extensions/agent-msg-inbox'
        installer.install(dest, self.runtime)
        for file in ('extension.mjs', 'runtime.mjs'):
            self.assertEqual((dest/file).read_bytes(), (installer.SOURCE/file).read_bytes())
        config = json.loads((dest/'config.json').read_text())
        self.assertEqual(config['runtime'], str(self.runtime))
        self.assertEqual(config['mailbox'], 'copilot')
        self.assertEqual(config['python'], sys.executable)
        self.assertEqual(before, (self.store.state.read_bytes(), self.store.inbox.read_bytes()))
        self.assertEqual(config['mailboxId'], self.mailbox)
        self.assertTrue(installer.unchanged(installer.plan_upgrade(dest)))
        self.assertTrue((dest / installer.RECEIPT).is_file())
        with self.assertRaisesRegex(ValueError, 'already exists'):
            installer.install(dest, self.runtime)

    @unittest.skipIf(os.name == 'nt', 'the Canvas is not upgraded automatically on Windows')
    def test_preview_and_adoption_of_exact_legacy_distribution(self):
        dest = self.root / 'agent-msg-inbox'
        with patch('builtins.print') as out:
            installer.main(['--dest', str(dest), '--runtime', str(self.runtime)])
        self.assertIn('WOULD INSTALL', out.call_args.args[0])
        self.assertFalse(dest.exists())
        installer.install(dest, self.runtime)
        config = (dest / 'config.json').read_bytes()
        (dest / installer.RECEIPT).unlink()
        (dest / 'package.json').write_bytes(installer._encode(installer.LEGACY_PACKAGE))
        with patch('builtins.print') as out:
            installer.main(['--upgrade', '--dest', str(dest)])
        self.assertIn('WOULD UPDATE', out.call_args.args[0])
        self.assertFalse((dest / installer.RECEIPT).exists())
        installer.main(['--upgrade', '--apply', '--dest', str(dest)])
        self.assertTrue(installer.unchanged(installer.plan_upgrade(dest)))
        self.assertEqual((dest / 'config.json').read_bytes(), config)

    def test_unowned_symlink_custom_and_identity_drift_refused(self):
        dest = self.root / 'agent-msg-inbox'
        installer.install(dest, self.runtime)
        (dest / 'local.js').write_text('not owned')
        with self.assertRaisesRegex(ValueError, 'customized Canvas layout'):
            installer.plan_upgrade(dest)
        (dest / 'local.js').unlink()
        (dest / 'delivery.mjs').unlink()
        (dest / 'delivery.mjs').symlink_to(installer.SOURCE / 'delivery.mjs')
        with self.assertRaisesRegex(ValueError, 'linked'):
            installer.plan_upgrade(dest)
        (dest / 'delivery.mjs').unlink()
        (dest / 'delivery.mjs').write_bytes((installer.SOURCE / 'delivery.mjs').read_bytes())
        config = json.loads((dest / 'config.json').read_bytes())
        config['mailboxId'] = 'pull-copilot-' + 'b' * 32
        (dest / 'config.json').write_bytes(installer._encode(config))
        with self.assertRaisesRegex(ValueError, 'receipt does not match'):
            installer.plan_upgrade(dest)

    def test_failed_publication_rolls_back_and_review_rejects_changed_assets(self):
        import update
        dest = self.root / 'agent-msg-inbox'
        installer.install(dest, self.runtime)
        baseline = {p.name: p.read_bytes() for p in dest.iterdir()}
        fixed = dict(baseline)
        fixed.pop(installer.RECEIPT)
        fixed['runtime.mjs'] = b'next version'
        candidate = (dest, installer._snapshot(dest), installer._with_receipt(fixed))
        txn = update.TreeUpdate(dest)
        replace = update.os.replace

        def fail(src, target):
            if src == txn.staged and target == dest:
                raise OSError('synthetic rename failure')
            return replace(src, target)

        with patch.object(update.os, 'replace', side_effect=fail), self.assertRaises(OSError):
            installer.apply_plan(candidate, transaction=update.TreeUpdate)
        self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir()}, baseline)
        self.assertFalse(txn.journal.exists())
        (dest / 'runtime.mjs').write_text('local edit')
        with self.assertRaisesRegex(ValueError, 'changed since preview'):
            installer.apply_plan(candidate, transaction=update.TreeUpdate)
        self.assertEqual((dest / 'runtime.mjs').read_text(), 'local edit')

    def test_refuses_wrong_host_or_redirected_destination(self):
        self.store.register_pull('other', 'workbuddy', 'pull-workbuddy-' + 'b' * 32)
        dest = self.root / 'extensions/agent-msg-inbox'
        with self.assertRaisesRegex(ValueError, 'not registered'):
            installer.install(dest, self.runtime, 'other')
        self.assertFalse(dest.exists())
        actual = self.root / 'actual'; actual.mkdir()
        redirected = self.root / 'redirected'; redirected.symlink_to(actual, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlinked'):
            installer.install(redirected/'extension', self.runtime)
        self.assertEqual(list(actual.iterdir()), [])
