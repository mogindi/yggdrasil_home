#!/usr/bin/env bash

set -euo pipefail

metrics_dir="${CUSTOM_METRICS_DIR:-/tmp/custom_metrics}"
cert_path="/etc/kolla/octavia-worker/client.cert-and-key.pem"
output_file="$metrics_dir/octavia_certificate.json"

mkdir -p -- "$metrics_dir"
checked_at=$(date +%s)
tmp_file=$(mktemp "$output_file.XXXXXX")
trap 'rm -f -- "$tmp_file"' EXIT

if [[ -r "$cert_path" ]] &&
    expiry_line=$(openssl x509 -in "$cert_path" -noout -enddate 2>/dev/null) &&
    expiry_timestamp=$(date -u -d "${expiry_line#notAfter=}" +%s 2>/dev/null); then
    printf '{"octavia_client_cert_check_success": 1, "octavia_client_cert_expiry_timestamp_seconds": %s, "octavia_client_cert_check_timestamp_seconds": %s}\n' \
        "$expiry_timestamp" "$checked_at" > "$tmp_file"
else
    printf '{"octavia_client_cert_check_success": 0, "octavia_client_cert_check_timestamp_seconds": %s}\n' \
        "$checked_at" > "$tmp_file"
fi

chmod 0644 "$tmp_file"
mv -f -- "$tmp_file" "$output_file"
