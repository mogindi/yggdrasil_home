"""MongoDB logical backup runner for Trove's Swift streaming pipeline."""

from backup.drivers import base
from oslo_config import cfg


CONF = cfg.CONF


def mongodb_uri():
    host = CONF.db_host or "127.0.0.1:27017"
    return "mongodb://%s/?directConnection=true" % host


class MongoDump(base.BaseRunner):
    """Dump a standalone MongoDB instance to a compressed archive."""

    datadir = "/data/db"
    backup_log = "/tmp/mongodb-backup.log"

    @property
    def cmd(self):
        return ("mongodump --uri=%s --archive --gzip" % mongodb_uri())

    @property
    def restore_cmd(self):
        return ("mongorestore --uri=%s --archive --gzip --drop "
                "--stopOnError" % mongodb_uri())

    @property
    def manifest(self):
        return "%s.archive.gz" % self.filename

    def check_process(self):
        return self.process.wait() == 0

    def check_restore_process(self):
        return self.process.returncode == 0


class MongoReplicaSetDump(MongoDump):
    """Dump one replica-set member and retain its concurrent oplog writes."""

    @property
    def cmd(self):
        return super(MongoReplicaSetDump, self).cmd + " --oplog"

    @property
    def restore_cmd(self):
        return super(MongoReplicaSetDump, self).restore_cmd + " --oplogReplay"

    @property
    def manifest(self):
        return "%s.replicaset.archive.gz" % self.filename
