#!/usr/bin/env python3
"""Check loaded network rules and live metrics without exposing credentials."""

import base64
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

import yaml


class VerificationError(Exception):
    pass


def main(host, config_dir=pathlib.Path('/etc/kolla/prometheus-server')):
    config = yaml.safe_load((config_dir / 'prometheus.yml').read_text())
    scrape = next(item for item in config['scrape_configs'] if item['job_name'] == 'prometheus')
    auth = scrape['basic_auth']
    token = base64.b64encode(f"{auth['username']}:{auth['password']}".encode()).decode()
    base = f'http://{host}:9091'

    def api(path, **params):
        url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
        request = urllib.request.Request(url, headers={'Authorization': 'Basic ' + token})
        with urllib.request.urlopen(request, timeout=8) as response:
            data = json.load(response)
        if data['status'] != 'success':
            raise VerificationError('Prometheus API returned an unsuccessful response')
        return data['data']

    expected = {
        rule['labels']['instance']
        for group in yaml.safe_load((config_dir / 'network-route-targets.rules').read_text())['groups']
        for rule in group['rules']
    }
    if not expected:
        raise VerificationError('No expected network targets')
    required_rules = {
        'NetworkRoutesMismatch', 'NetworkPolicyRulesMismatch', 'NetworkDefaultRoutesMismatch',
        'NetworkRoutesCollectionFailed', 'NetworkRoutesCollectorStale',
        'NetworkRoutesCollectorMissing', 'NetworkRoutesTargetMissing',
        'network_routes_monitoring_expected',
    }
    rules = [rule for group in api('/api/v1/rules')['groups'] for rule in group['rules']]
    healthy_rules = {rule['name'] for rule in rules if rule.get('health') == 'ok'}
    if required_rules - healthy_rules:
        raise VerificationError('Missing or unhealthy rules: ' + ', '.join(sorted(required_rules - healthy_rules)))

    def values(expression):
        result = api('/api/v1/query', query=expression)['result']
        return {item['metric']['instance']: float(item['value'][1]) for item in result}

    if set(values('network_routes_monitoring_expected{job="custom"}')) != expected:
        raise VerificationError('Recorded target set differs from inventory')
    for metric in ('up', 'network_routes_collection_success', 'network_routes_all_healthy',
                   'network_policy_rules_all_healthy', 'network_defaults_all_healthy'):
        result = values(metric + '{job="custom"}')
        if any(result.get(instance) != 1 for instance in expected):
            raise VerificationError(metric + ' is missing or unhealthy')
    timestamps = values('network_routes_last_success_timestamp_seconds{job="custom"}')
    if any(not -60 <= time.time() - timestamps.get(instance, 0) <= 900 for instance in expected):
        raise VerificationError('Network collection is missing or stale')
    print(f'Network rules and fresh metrics verified for {len(expected)} targets')


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except VerificationError as error:
        print(f'Prometheus verification failed: {error}', file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(f'Prometheus verification failed: {type(error).__name__}', file=sys.stderr)
        sys.exit(1)
