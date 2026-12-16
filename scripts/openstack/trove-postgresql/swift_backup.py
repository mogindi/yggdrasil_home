"""Prepare Swift metadata for PostgreSQL guests on Swift and Ceph RGW."""

import re
from urllib.parse import urlsplit


def prepare_swift(info, project_id, default_driver, resolve_url, for_backup=False):
    if info.get('storage_driver', default_driver) != 'swift':
        return info

    result = dict(info)
    if not result.get('swift_url'):
        url = resolve_url()
        parsed = urlsplit(url or '')
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise ValueError('Cannot resolve the Swift endpoint')
        result['swift_url'] = url

    if for_backup and not result.get('swift_container'):
        # RGW may share the bucket namespace across projects. A project-specific
        # container prevents another project from owning the default name.
        if not isinstance(project_id, str) or not re.fullmatch(
                r'[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
                project_id):
            raise ValueError('Invalid Swift project ID')
        result['swift_container'] = 'database_backups_' + project_id.lower()
    return result
