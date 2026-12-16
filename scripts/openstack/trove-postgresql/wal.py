"""PostgreSQL WAL positions used by Trove's replication RPC."""

import re


_LSN = re.compile(r'^([0-9A-Fa-f]{1,8})/([0-9A-Fa-f]{1,8})$')


def lsn_number(value):
    """Convert a PostgreSQL LSN to an integer, rejecting invalid values."""
    match = _LSN.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError('Invalid PostgreSQL WAL position')
    return (int(match.group(1), 16) << 32) | int(match.group(2), 16)


def timeline_start(history):
    """Return the switch point of the last ancestor in a timeline history."""
    if isinstance(history, (bytes, memoryview)):
        history = bytes(history).decode('utf-8')
    entries = [line.split(None, 2) for line in history.splitlines()
               if line.strip() and not line.lstrip().startswith('#')]
    if not entries or any(len(entry) < 2 for entry in entries):
        raise ValueError('Invalid PostgreSQL timeline history')
    for entry in entries:
        if int(entry[0]) < 1:
            raise ValueError('Invalid PostgreSQL timeline history')
        lsn_number(entry[1])
    return lsn_number(entries[-1][1])


def replica_position(identity, replay_lsn, history=None):
    """Return the identity and replay position only for an unambiguous timeline."""
    system_id, timeline, flush_lsn = identity[:3]
    timeline = int(timeline)
    if not str(system_id).isdigit() or timeline < 1:
        raise ValueError('Invalid PostgreSQL system identity')
    replay = lsn_number(replay_lsn)
    if replay > lsn_number(flush_lsn):
        raise ValueError('Replay position exceeds the reported WAL position')
    if timeline > 1 and (history is None or replay < timeline_start(history)):
        raise ValueError('Replay position is not on the reported timeline')
    return '%s:%s' % (system_id, timeline), replay
