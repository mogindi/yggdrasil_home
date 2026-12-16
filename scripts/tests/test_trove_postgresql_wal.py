import importlib.util
from pathlib import Path
import unittest


WAL_PATH = (Path(__file__).resolve().parents[1] / 'openstack' /
            'trove-postgresql' / 'wal.py')
spec = importlib.util.spec_from_file_location('trove_postgres_wal', WAL_PATH)
wal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wal)


class WalTests(unittest.TestCase):
    def test_numeric_order(self):
        self.assertGreater(wal.lsn_number('0/1000'), wal.lsn_number('0/FFF'))
        self.assertGreater(wal.lsn_number('1/0'), wal.lsn_number('0/FFFFFFFF'))

    def test_invalid_positions(self):
        for value in (None, '', '0/', 'G/1', '123456789/0', '1/2junk'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                wal.lsn_number(value)

    def test_timeline_validation(self):
        self.assertEqual(wal.replica_position(('123', 1, '0/2000'), '0/1000'),
                         ('123:1', 4096))
        history = b'1\t0/1000\tno recovery target specified\n'
        self.assertEqual(wal.replica_position(('123', 2, '0/2000'), '0/1100', history),
                         ('123:2', 4352))
        for replay, hist in [('0/FFF', history), ('0/1100', None), ('0/3000', history)]:
            with self.subTest(replay=replay), self.assertRaises(ValueError):
                wal.replica_position(('123', 2, '0/2000'), replay, hist)


if __name__ == '__main__':
    unittest.main()
