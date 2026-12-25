"""Trove MySQL manager with Swift metadata for GTID replica snapshots."""

from pathlib import Path
import re
import subprocess

from trove.common import clients
from trove.common import cfg
from trove.common import exception
from trove.guestagent.datastore.mysql import service
from trove.guestagent.datastore.mysql.manager import Manager as MysqlManager
from trove.guestagent.datastore.mysql import swift_backup


def load_backup_image():
    archive = Path(__file__).with_name('mysql-backup-container.tar.gz')
    image = Path(__file__).with_name('mysql-backup-container-ref').read_text().strip()
    if not re.fullmatch(
            r'yggdrasil/trove-db-backup-mysql:8\.4-[a-f0-9]{12}', image):
        raise ValueError('Invalid embedded MySQL backup image reference')
    present = subprocess.run(['docker', 'image', 'inspect', image],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    if present.returncode:
        subprocess.run(['docker', 'load', '--input', str(archive)],
                       check=True, timeout=600)
        subprocess.run(['docker', 'image', 'inspect', image],
                       check=True, timeout=30,
                       stdout=subprocess.DEVNULL)
    return image


def with_swift_url(context, info):
    # Older Trove controllers do not include swift_url in backup metadata.
    try:
        return swift_backup.prepare_swift(
            info, context.project_id, cfg.CONF.storage_strategy,
            lambda: clients.swift_client(context).url)
    except ValueError as error:
        raise exception.TroveError(str(error)) from error


class YggdrasilMySQLApp(service.MySqlApp):
    def get_backup_image(self, ds_version=None):
        try:
            return load_backup_image()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise exception.TroveError(
                'Unable to load the MySQL backup image') from error


class YggdrasilMySQLManager(MysqlManager):
    def __init__(self):
        super().__init__()
        self.app = YggdrasilMySQLApp(self.status, self.docker_client)

    def get_replication_snapshot(self, context, snapshot_info,
                                 replica_source_config=None):
        return super().get_replication_snapshot(
            context, with_swift_url(context, snapshot_info),
            replica_source_config)

    def create_backup(self, context, backup_info):
        return super().create_backup(
            context, with_swift_url(context, backup_info))

    def perform_restore(self, context, restore_location, backup_info):
        return super().perform_restore(
            context, restore_location, with_swift_url(context, backup_info))
