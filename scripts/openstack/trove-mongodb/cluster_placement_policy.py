"""Read the Nova server group policy covering a set of database servers."""
import json
import sys


def _values(value):
    if isinstance(value, list):
        return [str(item) for item in value]
    return str(value or '').replace(',', ' ').split()


def find_policy(groups, required_server_ids):
    required = set(required_server_ids)
    for group in groups:
        members = _values(group.get('Members', group.get('members', [])))
        if not required.issubset(set(members)):
            continue
        policies = _values(group.get(
            'Policies', group.get('policy', group.get('policies', []))))
        return policies[0] if policies else ''
    return None


def main():
    required_server_ids = sys.argv[1:]
    if len(required_server_ids) < 2:
        raise SystemExit('At least two Nova server IDs are required')
    try:
        groups = json.load(sys.stdin)
    except (TypeError, ValueError) as error:
        raise SystemExit('Invalid Nova server group response: %s' % error)
    policy = find_policy(groups, required_server_ids)
    if policy is None:
        raise SystemExit('No Nova server group contains all requested servers')
    print(policy)


if __name__ == '__main__':
    main()
