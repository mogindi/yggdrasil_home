"""Trove PostgreSQL guest manager with WAL-based failover reporting."""

from contextlib import closing
from pathlib import Path
import subprocess
import re

import psycopg2
from psycopg2.extras import PhysicalReplicationConnection

from trove.common import constants
from trove.common import clients
from trove.common import cfg
from trove.common import exception
from trove.common import utils
from trove.guestagent.datastore.postgres.manager import PostgresManager
from trove.guestagent.datastore.postgres import service
from trove.guestagent.datastore.postgres import swift_backup
from trove.guestagent.datastore.postgres import wal


def load_embedded_image(name, tagged=False):
    archive = Path(__file__).with_name(name + '.tar.gz')
    suffix = '-ref' if tagged else '-id'
    image = archive.with_name(name + suffix).read_text().strip()
    pattern = (r'yggdrasil/trove-db-backup-postgresql:17-[a-f0-9]{12}'
               if tagged else r'sha256:[a-f0-9]{64}')
    if not re.fullmatch(pattern, image):
        raise ValueError('Invalid embedded image reference')
    present = subprocess.run(['docker', 'image', 'inspect', image],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if present.returncode:
        subprocess.run(['docker', 'load', '--input', str(archive)],
                       check=True, timeout=600)
        subprocess.run(['docker', 'image', 'inspect', image],
                       check=True, timeout=30, stdout=subprocess.DEVNULL)
    return image


def with_swift_url(context, info, for_backup=False):
    # Older Trove controllers do not include swift_url in backup metadata.
    # The newer guest and backup container require the scoped endpoint.
    try:
        return swift_backup.prepare_swift(
            info, context.project_id, cfg.CONF.storage_strategy,
            lambda: clients.swift_client(context).url, for_backup=for_backup)
    except ValueError as error:
        raise exception.TroveError(str(error)) from error


class YggdrasilPostgresApp(service.PgSqlApp):
    def get_backup_image(self, ds_version=None):
        # Use the image bundled with this guest without a registry lookup.
        try:
            return load_embedded_image('postgres-backup-container', tagged=True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise exception.TroveError('Unable to load the PostgreSQL backup image') from error


class YggdrasilPostgresManager(PostgresManager):
    def __init__(self):
        super().__init__()
        self.app = YggdrasilPostgresApp(self.status, self.docker_client)

    def do_prepare(self, *args, **kwargs):
        # The guest can be isolated from external registries. Load the pinned
        # container image embedded in the guest before Trove starts PostgreSQL.
        try:
            image_id = load_embedded_image('postgres-container')
            subprocess.run(['docker', 'tag', image_id, 'postgres:17'],
                           check=True, timeout=30)
            load_embedded_image('postgres-backup-container', tagged=True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise exception.TroveError('Unable to load the PostgreSQL container image') from error
        return super().do_prepare(*args, **kwargs)

    def get_replication_snapshot(self, context, snapshot_info,
                                 replica_source_config=None):
        return super().get_replication_snapshot(
            context, with_swift_url(context, snapshot_info, for_backup=True),
            replica_source_config)

    def create_backup(self, context, backup_info):
        return super().create_backup(
            context, with_swift_url(context, backup_info, for_backup=True))

    def perform_restore(self, context, restore_location, backup_info):
        return super().perform_restore(
            context, restore_location, with_swift_url(context, backup_info))

    def get_last_txn(self, context):
        # Trove compares the first element across replicas and sorts the second.
        # IDENTIFY_SYSTEM on a standby can report received WAL ahead of replay.
        # Use the replay LSN and require it to belong to the reported timeline.
        try:
            with closing(psycopg2.connect(
                    user='postgres', dbname='postgres',
                    host=constants.POSTGRESQL_HOST_SOCKET_PATH,
                    connection_factory=PhysicalReplicationConnection,
                    connect_timeout=5)) as connection:
                cursor = connection.cursor()
                cursor.execute('IDENTIFY_SYSTEM')
                identity = cursor.fetchone()
                history = None
                if int(identity[1]) > 1:
                    cursor.execute('TIMELINE_HISTORY %d' % int(identity[1]))
                    history = cursor.fetchone()[1]
                in_recovery, replay = self.app.adm.query(
                    'SELECT pg_is_in_recovery(), '
                    'pg_last_wal_replay_lsn()::text')[0]
                cursor.execute('IDENTIFY_SYSTEM')
                after = cursor.fetchone()
                if not in_recovery or identity[:2] != after[:2]:
                    raise ValueError('Replica role or timeline changed')
                return wal.replica_position(identity, replay, history)
        except (ValueError, TypeError, IndexError, psycopg2.Error) as error:
            raise exception.TroveError(
                'Cannot establish a safe PostgreSQL replica position') from error

    def wait_for_txn(self, context, txn):
        try:
            target = wal.lsn_number(txn)
        except ValueError as error:
            raise exception.TroveError('Invalid primary WAL position') from error
        if not self.app.is_replica():
            raise exception.TroveError('Instance is not a PostgreSQL replica')

        def caught_up():
            position = self.app.get_last_wal_replay_lsn()
            return position is not None and wal.lsn_number(position) >= target

        try:
            utils.poll_until(caught_up, time_out=60)
        except exception.PollTimeOut as error:
            raise exception.TroveError('Timed out waiting for WAL replay') from error
