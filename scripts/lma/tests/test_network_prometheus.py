import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import yaml

SCRIPT = Path(__file__).resolve().parents[1] / 'network_monitoring' / 'check_prometheus.py'
SPEC = importlib.util.spec_from_file_location('check_prometheus', SCRIPT)
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


class PrometheusVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'prometheus.yml').write_text(yaml.safe_dump({'scrape_configs': [
            {'job_name': 'prometheus', 'basic_auth': {'username': 'test', 'password': 'test'}}]}))
        (self.root / 'network-route-targets.rules').write_text(yaml.safe_dump({'groups': [
            {'rules': [{'labels': {'instance': instance}} for instance in ('a:8079', 'b:8079')]}]}))
        self.rule_names = {
            'NetworkRoutesMismatch', 'NetworkPolicyRulesMismatch', 'NetworkDefaultRoutesMismatch',
            'NetworkRoutesCollectionFailed', 'NetworkRoutesCollectorStale',
            'NetworkRoutesCollectorMissing', 'NetworkRoutesTargetMissing',
            'network_routes_monitoring_expected',
        }
        self.stale = False
        self.unhealthy = False

    def respond(self, request, timeout):
        url = urlparse(request.full_url)
        if url.path == '/api/v1/rules':
            data = {'groups': [{'rules': [{'name': name, 'health': 'ok'} for name in self.rule_names]}]}
        else:
            expression = parse_qs(url.query)['query'][0]
            value = (time.time() - 901 if self.stale else time.time()) if 'timestamp_seconds' in expression else 1
            if self.unhealthy and expression.startswith('network_policy_rules_all_healthy'):
                value = 0
            data = {'result': [{'metric': {'instance': instance}, 'value': [time.time(), str(value)]}
                               for instance in ('a:8079', 'b:8079')]}
        return io.BytesIO(json.dumps({'status': 'success', 'data': data}).encode())

    def verify(self):
        with mock.patch.object(checker.urllib.request, 'urlopen', side_effect=self.respond):
            checker.main('127.0.0.1', self.root)

    def test_healthy(self):
        self.verify()

    def test_missing_rule(self):
        self.rule_names.remove('NetworkRoutesCollectorStale')
        with self.assertRaises(checker.VerificationError):
            self.verify()

    def test_stale_collector(self):
        self.stale = True
        with self.assertRaises(checker.VerificationError):
            self.verify()

    def test_unhealthy_policy(self):
        self.unhealthy = True
        with self.assertRaises(checker.VerificationError):
            self.verify()
