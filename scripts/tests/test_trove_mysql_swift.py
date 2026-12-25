"""Tests for the MySQL guest's Swift backup metadata."""

import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'openstack/trove-mysql/swift_backup.py'
SPEC = importlib.util.spec_from_file_location('mysql_swift_backup', SOURCE)
swift_backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(swift_backup)


class SwiftBackupTest(unittest.TestCase):
    def test_adds_scoped_url_and_container_for_replication_snapshot(self):
        info = {'storage_driver': 'swift'}
        result = swift_backup.prepare_swift(
            info, 'a' * 32, 'swift',
            lambda: 'https://swift.example/v1/AUTH_project')
        self.assertEqual('https://swift.example/v1/AUTH_project', result['swift_url'])
        self.assertEqual('database_backups_' + 'a' * 32,
                         result['swift_container'])
        self.assertNotIn('swift_url', info)

    def test_preserves_existing_backup_metadata(self):
        info = {
            'storage_driver': 'swift',
            'swift_url': 'https://swift.example/v1/AUTH_project',
            'swift_container': 'custom-container',
        }
        result = swift_backup.prepare_swift(
            info, 'b' * 32, 'swift',
            lambda: self.fail('existing endpoint should be preserved'))
        self.assertEqual(info, result)
        self.assertIsNot(info, result)

    def test_non_swift_storage_is_unchanged(self):
        info = {'storage_driver': 'cinder', 'location': 'volume-id'}
        self.assertIs(info, swift_backup.prepare_swift(
            info, 'c' * 32, 'swift',
            lambda: self.fail('Cinder does not need a Swift endpoint')))

    def test_rejects_invalid_swift_url(self):
        with self.assertRaisesRegex(ValueError, 'Cannot resolve the Swift endpoint'):
            swift_backup.prepare_swift(
                {}, 'd' * 32, 'swift', lambda: 'file:///tmp/swift')

    def test_rejects_invalid_project_id_for_backup_container(self):
        with self.assertRaisesRegex(ValueError, 'Invalid Swift project ID'):
            swift_backup.prepare_swift(
                {}, '../other', 'swift',
                lambda: 'https://swift.example/v1/AUTH_project')

    def test_adds_container_for_legacy_restore_metadata(self):
        info = {
            'storage_driver': 'swift',
            'swift_url': 'https://swift.example/v1/AUTH_project',
            'location': 'backup-object',
        }
        result = swift_backup.prepare_swift(
            info, 'e' * 32, 'swift',
            lambda: self.fail('existing endpoint should be preserved'))
        self.assertEqual('database_backups_' + 'e' * 32,
                         result['swift_container'])


if __name__ == '__main__':
    unittest.main()
