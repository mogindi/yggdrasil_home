#!/usr/bin/env python3
"""Patch Trove's API to apply a configured locality to new instances."""

import sys
from pathlib import Path


CONFIG_ANCHOR = "common_opts = [\n"
CONFIG_INSERT = """common_opts = [
    # YGGDRASIL_DEFAULT_LOCALITY_CONFIG
    cfg.StrOpt('default_locality',
               default='soft-anti-affinity',
               choices=['affinity', 'anti-affinity', 'soft-affinity',
                        'soft-anti-affinity'],
               help='Default Nova server group policy for new databases.'),
"""

SERVICE_ANCHOR = "        locality = body['instance'].get('locality')\n"
SERVICE_INSERT = """        locality = body['instance'].get('locality')
        # YGGDRASIL_DEFAULT_LOCALITY_SERVICE
        if not slave_of_id and locality is None:
            locality = CONF.default_locality
"""

CLUSTER_LOCALITY_ANCHOR = "        locality = body['cluster'].get('locality')\n"
CLUSTER_LOCALITY_INSERT = """        locality = body['cluster'].get('locality')
        # YGGDRASIL_DEFAULT_LOCALITY_CLUSTER
        if locality is None:
            locality = CONF.default_locality
"""

CLUSTER_DOMAIN_ANCHOR = "            locality_domain = ['affinity', 'anti-affinity']\n"
CLUSTER_DOMAIN_INSERT = """            # YGGDRASIL_DEFAULT_LOCALITY_DOMAIN
            locality_domain = ['affinity', 'anti-affinity', 'soft-affinity',
                               'soft-anti-affinity']
"""


def insert_once(path, anchor, replacement, marker):
    source = path.read_text()
    if marker in source:
        return False
    if source.count(anchor) != 1:
        raise RuntimeError(
            'Expected one patch anchor in %s, found %d' %
            (path, source.count(anchor)))
    path.write_text(source.replace(anchor, replacement, 1))
    return True


def patch(site_packages):
    site_packages = Path(site_packages)
    config_path = site_packages / 'trove' / 'common' / 'cfg.py'
    service_path = site_packages / 'trove' / 'instance' / 'service.py'
    cluster_service_path = site_packages / 'trove' / 'cluster' / 'service.py'
    if not all(path.is_file() for path in
               (config_path, service_path, cluster_service_path)):
        raise RuntimeError('Trove API source was not found in %s' % site_packages)

    changed = insert_once(
        config_path, CONFIG_ANCHOR, CONFIG_INSERT,
        '# YGGDRASIL_DEFAULT_LOCALITY_CONFIG')
    changed = insert_once(
        service_path, SERVICE_ANCHOR, SERVICE_INSERT,
        '# YGGDRASIL_DEFAULT_LOCALITY_SERVICE') or changed
    changed = insert_once(
        cluster_service_path, CLUSTER_LOCALITY_ANCHOR,
        CLUSTER_LOCALITY_INSERT,
        '# YGGDRASIL_DEFAULT_LOCALITY_CLUSTER') or changed
    changed = insert_once(
        cluster_service_path, CLUSTER_DOMAIN_ANCHOR,
        CLUSTER_DOMAIN_INSERT,
        '# YGGDRASIL_DEFAULT_LOCALITY_DOMAIN') or changed
    return changed


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: patch-trove-default-locality.py SITE_PACKAGES')
    changed = patch(sys.argv[1])
    print('Applied Trove default locality patch' if changed else
          'Trove default locality patch is already present')


if __name__ == '__main__':
    main()
