"""Synthetic deploy lifecycle tests; never run systemctl or firewall binaries."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'the deploy scripts are for Linux; Bash required')
class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.log = self.root / 'calls'
        self.code = self.root / 'code'
        self.data = self.root / 'data'
        self.tls = self.code / 'tls'
        self.units = self.root / 'units'
        for directory in (self.code, self.data, self.tls, self.units):
            directory.mkdir(exist_ok=True)
        self.receipt = self.code / '.managed-v2.sha256'
        self.receipt.touch()
        self.admin = self.root / 'admin'
        self.admin.touch()
        for file in (self.code / 'relay.py', self.data / 'relay.db', self.data / 'operator-notes', self.tls / 'cert.pem', self.tls / 'key.pem'):
            file.write_text('fixture', encoding='utf-8')
        firewall = self.code / 'firewall.sh'
        firewall.write_text(f'#!/bin/sh\necho firewall:"$*" >> "{self.log}"\n', encoding='utf-8')
        firewall.chmod(0o700)
        self.uninstaller = self.root / 'uninstall.sh'
        shutil.copyfile(DEPLOY / 'uninstall.sh', self.uninstaller)
        for file in ('relay.service', 'guard.service'):
            (self.units / file).touch()

    def run_uninstall(self, *args, failure='', owned=True):
        # The driver is copied verbatim but sourced with synthetic fixed paths
        # and shell functions. Only ordinary filesystem operations in tmp run.
        (self.root / 'ownership.sh').write_text(f'''
CODE="{self.code}"
DATA="{self.data}"
TLS="{self.tls}"
UNIT_DIR="{self.units}"
RECEIPT="{self.receipt}"
ADMIN="{self.admin}"
RELAY_UNIT=relay.service
FIREWALL_UNIT=guard.service
managed=("$CODE/relay.py" "$CODE/firewall.sh" "$UNIT_DIR/$RELAY_UNIT" "$UNIT_DIR/$FIREWALL_UNIT" "$ADMIN")
log() {{ echo "$*" >> "{self.log}"; }}
fail() {{ echo "$*" >&2; exit 1; }}
require_root() {{ :; }}
require_tools() {{ :; }}
lock_deployment() {{ :; }}
unlock_deployment() {{ :; }}
exists() {{ [ -e "$1" ] || [ -L "$1" ]; }}
check_managed() {{ {'false' if not owned else ':'}; }}
check_units() {{ [ "{failure}" != units ]; }}
require_inactive() {{ log "inactive:$1"; [ "{failure}" != "$1" ]; }}
trusted_dir() {{ [ ! -L "$1" ] && [ -d "$1" ]; }}
trusted_file() {{ [ ! -L "$1" ] && [ -f "$1" ] || fail unsafe; }}
getent() {{ echo 'agentrelay:x:502:502::/nonexistent:/usr/sbin/nologin'; }}
realpath() {{ (cd -- "$3" && pwd -P); }}
stat() {{
 case "$2:$4" in
  '%u:%g:%a:'*) echo 502:502:700;;
  '%u:%g:%h:'*) echo 502:502:1;;
  '%g:%a:'*'/tls') echo 502:750;;
  '%g:%a:'*) echo 502:640;;
  *) return 1;;
 esac
}}
systemctl() {{ log "ctl:$*"; }}
''', encoding='utf-8')
        return subprocess.run(['bash', str(self.uninstaller), *args], capture_output=True, text=True, timeout=5)

    def test_shell_syntax(self):
        for script in ('setup.sh', 'ownership.sh', 'firewall.sh', 'uninstall.sh'):
            with self.subTest(script=script):
                subprocess.run(['bash', '-n', str(DEPLOY / script)], check=True, timeout=5)

    def test_default_removes_owned_files_after_both_units_are_inactive(self):
        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(encoding='utf-8').splitlines(), [
            'ctl:disable --now relay.service', 'inactive:relay.service', 'ctl:disable --now guard.service',
            'inactive:guard.service', 'inactive:relay.service', 'firewall:remove', 'ctl:daemon-reload'])
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.admin.exists())
        self.assertTrue((self.data / 'relay.db').is_file())
        self.assertTrue((self.tls / 'cert.pem').is_file())

    def test_purge_only_removes_named_database_and_tls_files(self):
        (self.tls / 'operator.pem').touch()
        result = self.run_uninstall('--purge')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.data / 'relay.db').exists())
        self.assertFalse((self.tls / 'cert.pem').exists())
        self.assertTrue((self.data / 'operator-notes').exists())
        self.assertTrue((self.tls / 'operator.pem').exists())

    def test_purge_refuses_a_redirected_database_before_stopping_units(self):
        db = self.data / 'relay.db'
        db.unlink()
        db.symlink_to(self.data / 'operator-notes')
        result = self.run_uninstall('--purge')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected file', result.stderr)
        self.assertFalse(self.log.exists())
        self.assertTrue((self.data / 'operator-notes').exists())

    def test_refuses_unknown_arguments_ownership_or_overrides(self):
        for args, options in ((('--force',), {}), ((), {'owned': False}), ((), {'failure': 'units'})):
            with self.subTest(args=args, options=options):
                result = self.run_uninstall(*args, **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.log.exists())
                self.assertTrue(self.receipt.exists())

    def test_firewall_probe_fails_if_either_family_cannot_be_inspected(self):
        firewall = DEPLOY / 'firewall.sh'
        script = '''
iptables() { echo ipv4; }
ip6tables() { return 1; }
uname() { echo Linux; }
id() { echo 0; }
source "$FIREWALL" probe
'''
        # Functions shadow both actual firewall executables, even with the
        # production script resetting PATH. Only read the script under test.
        result = subprocess.run(['bash', '-c', script], env={'FIREWALL': str(firewall)},
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('cannot inspect ip6tables OUTPUT', result.stderr)

    def test_failed_stop_retains_code_and_does_not_remove_firewall(self):
        result = self.run_uninstall(failure='relay.service')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log.read_text(encoding='utf-8').splitlines(), ['ctl:disable --now relay.service', 'inactive:relay.service'])
        self.assertTrue(self.receipt.exists())
        self.assertTrue((self.code / 'relay.py').exists())
