"""A Space worker's retry line carries a local Store error's own text, never a relay response."""
import sys
from pathlib import Path
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector
import inbox_store
from relay_client import RelayError


class WorkerErrorLog(unittest.TestCase):
    def line(self, error):
        worker = object.__new__(connector.SpaceWorker)
        worker.cfg, worker.stopping, worker.health = {'space': 'team'}, threading.Event(), None
        worker.stopping.set()  # do not wait out the retry delay
        lines = []
        with mock.patch.object(connector, 'active_spaces', return_value=['team']), \
                mock.patch.object(connector, 'log', lines.append):
            worker._error('publish', 'publish', error, 2)
        return lines[0]

    def test_a_store_error_says_what_went_wrong(self):
        self.assertEqual(self.line(inbox_store.StoreError('inbox file lock is busy; try again')),
                         'team: publish store_unreadable (inbox file lock is busy; try again); retrying in 5 s')

    def test_a_relay_error_logs_only_its_category(self):
        line = self.line(RelayError('secret relay body', status=500))
        self.assertNotIn('secret relay body', line)
        self.assertTrue(line.startswith('team: publish '))


if __name__ == '__main__':
    unittest.main()
