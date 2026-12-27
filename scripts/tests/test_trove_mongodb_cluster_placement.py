"""Tests for MongoDB cluster Nova placement policy lookup."""
import importlib.util
from pathlib import Path
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / 'openstack/trove-mongodb' /
          'cluster_placement_policy.py')
SPEC = importlib.util.spec_from_file_location('cluster_placement_policy', SOURCE)
placement = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(placement)


class ClusterPlacementPolicyTest(unittest.TestCase):
    def test_finds_soft_anti_affinity_group_with_all_members(self):
        groups = [
            {'Members': ['server-a'], 'Policies': ['anti-affinity']},
            {'Members': ['server-a', 'server-b'],
             'Policies': ['soft-anti-affinity']},
        ]
        self.assertEqual('soft-anti-affinity',
                         placement.find_policy(groups, ['server-a', 'server-b']))

    def test_handles_legacy_string_fields(self):
        groups = [{
            'members': 'server-a, server-b',
            'policies': 'soft-anti-affinity',
        }]
        self.assertEqual('soft-anti-affinity',
                         placement.find_policy(groups, ['server-a', 'server-b']))

    def test_requires_all_cluster_members_in_one_group(self):
        groups = [
            {'Members': ['server-a'], 'Policies': ['soft-anti-affinity']},
            {'Members': ['server-b'], 'Policies': ['soft-anti-affinity']},
        ]
        self.assertIsNone(placement.find_policy(groups, ['server-a', 'server-b']))


if __name__ == '__main__':
    unittest.main()
