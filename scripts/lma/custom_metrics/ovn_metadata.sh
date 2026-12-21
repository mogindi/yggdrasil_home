#!/bin/bash

set -euo pipefail

metrics_dir="${CUSTOM_METRICS_DIR:-/tmp/custom_metrics}"
mkdir -p -- "$metrics_dir"

# The Kolla metadata agent uses the mounted Docker socket to launch HAProxy
# containers. Check the socket from inside the agent, where it may be stale.
if timeout 10s docker exec neutron_ovn_metadata_agent \
    docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
    socket_ok=1
else
    socket_ok=0
fi

checked_at=$(date +%s)
tmp_file=$(mktemp "$metrics_dir/.ovn_metadata.XXXXXX")
trap 'rm -f -- "$tmp_file"' EXIT
printf '{"ovn_metadata_docker_socket_ok": %s, "ovn_metadata_check_timestamp_seconds": %s}\n' \
    "$socket_ok" "$checked_at" > "$tmp_file"
chmod 0644 "$tmp_file"
mv -f -- "$tmp_file" "$metrics_dir/ovn_metadata.json"
