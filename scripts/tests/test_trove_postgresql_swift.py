"""Tests for the PostgreSQL guest's Swift backup metadata."""

import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'openstack/trove-postgresql/swift_backup.py'
SPEC = importlib.util.spec_from_file_location('swift_backup', SOURCE)
swift_backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(swift_backup)


class SwiftBackupTest(unittest.TestCase):
    def test_default_container_is_scoped_to_project(self):
        info = {'swift_url': 'https://swift.example/v1/AUTH_project'}
        first = swift_backup.prepare_swift(info, 'a' * 32, 'swift', None, True)
        second = swift_backup.prepare_swift(info, 'b' * 32, 'swift', None, True)
        self.assertEqual('database_backups_' + 'a' * 32, first['swift_container'])
        self.assertNotEqual(first['swift_container'], second['swift_container'])
        self.assertNotIn('swift_container', info)

    def test_explicit_container_and_restore_location_are_preserved(self):
        info = {'swift_container': 'custom', 'location': 'https://swift.example/custom/id'}
        result = swift_backup.prepare_swift(
            info, 'a' * 32, 'swift', lambda: 'https://swift.example/v1/AUTH_project', True)
        self.assertEqual('custom', result['swift_container'])
        self.assertEqual(info['location'], result['location'])
        self.assertEqual('https://swift.example/v1/AUTH_project', result['swift_url'])

    def test_restore_does_not_change_container(self):
        result = swift_backup.prepare_swift(
            {}, 'a' * 32, 'swift', lambda: 'https://swift.example/v1/AUTH_project')
        self.assertNotIn('swift_container', result)

    def test_non_swift_storage_is_unchanged(self):
        info = {'storage_driver': 'cinder'}
        self.assertIs(info, swift_backup.prepare_swift(info, '', 'swift', None, True))

    def test_invalid_project_and_endpoint_are_rejected(self):
        with self.assertRaises(ValueError):
            swift_backup.prepare_swift({'swift_url': 'https://swift.example'}, '../other',
                                       'swift', None, True)
        with self.assertRaises(ValueError):
            swift_backup.prepare_swift({}, 'a' * 32, 'swift', lambda: 'file:///tmp/swift', True)


if __name__ == '__main__':
    unittest.main()
