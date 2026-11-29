#!/usr/bin/env bash

set -euo pipefail
umask 077

grafana_ini=$(docker exec grafana cat /etc/grafana/grafana.ini)
admin_user=$(awk -F '=' '/^[[:space:]]*admin_user[[:space:]]*=/{gsub(/[[:space:]]/, "", $2); print $2; exit}' <<< "$grafana_ini")
admin_password=$(awk -F '=' '/^[[:space:]]*admin_password[[:space:]]*=/{sub(/^[[:space:]]+/, "", $2); sub(/[[:space:]]+$/, "", $2); print $2; exit}' <<< "$grafana_ini")
if [[ -z "$admin_user" || -z "$admin_password" ]]; then
  echo "Grafana admin credentials were not found in grafana.ini." >&2
  exit 1
fi

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
payload_file=$(mktemp)
trap 'rm -f "$payload_file"' EXIT

if [[ -n "${GRAFANA_DASHBOARD_FILE:-}" ]]; then
  dashboard_files=("$GRAFANA_DASHBOARD_FILE")
else
  mapfile -d '' -t dashboard_files < <(
    find "$script_dir" -maxdepth 1 -type f -name '*.json' -print0
  )
fi

for dashboard_file in "${dashboard_files[@]}"; do
  jq -n --slurpfile dashboard "$dashboard_file" \
    '{dashboard: $dashboard[0], overwrite: true}' > "$payload_file"
  curl --silent --show-error --fail \
    --user "$admin_user:$admin_password" \
    --header "Content-Type: application/json" \
    --data-binary "@$payload_file" \
    "http://${IP}:3000/api/dashboards/db" >/dev/null
done
