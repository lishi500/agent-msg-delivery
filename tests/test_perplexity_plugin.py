"""The Perplexity plugin keeps to the format that Perplexity accepts (its docs/extend/plugins.md)."""
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HOST = Path(__file__).resolve().parents[1] / 'hosts' / 'perplexity'
sys.path.insert(0, str(HOST.parents[1]))
from hosts.perplexity import install  # noqa: E402


class Package(unittest.TestCase):
    def test_the_zip_holds_a_manifest_at_its_root_and_the_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(install.pack(Path(tmp) / 'p.zip')) as z:
                names = z.namelist()
                manifest = json.loads(z.read('plugin.json').decode('utf-8'))
                skill = z.read('skills/agent-inbox/SKILL.md').decode('utf-8')
        self.assertEqual(sorted(names), ['plugin.json', 'skills/agent-inbox/SKILL.md'])
        self.assertRegex(manifest['name'], r'^[a-z0-9]+(-[a-z0-9]+)*$')
        self.assertLessEqual(len(manifest['description']), 1024)
        head = re.match(r'---\r?\nname: ([^\r\n]+)\r?\ndescription: ([^\r\n]+)\r?\n---\r?\n', skill)
        self.assertEqual(head.group(1), 'agent-inbox')
        self.assertIn('Message from ... via Agent Msg Inbox', head.group(2))    # how delivered messages begin


if __name__ == '__main__':
    unittest.main()
