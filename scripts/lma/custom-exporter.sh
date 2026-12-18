#!/bin/bash

set -xe

cd custom_exporter

./docker_build.sh

image_id="$(docker image inspect --format '{{.Id}}' custom_exporter)"
container_image_id="$(docker inspect --format '{{.Image}}' custom_exporter 2>/dev/null || true)"
container_running="$(docker inspect --format '{{.State.Running}}' custom_exporter 2>/dev/null || true)"
if [[ "$container_image_id" != "$image_id" || "$container_running" != "true" ]]; then
  ./docker_run.sh
fi

service=custom-metrics-scripts

mkdir -p /usr/local/bin
runner=/usr/local/bin/custom-metrics-runner.sh

cat > $runner <<'EOF'
#!/bin/bash
set -euo pipefail

while true; do
  pids=()

  shopt -s nullglob
  for script in /opt/custom_metrics/*; do
    [[ -f "$script" ]] || continue
    timeout 180s bash "$script" &
    pids+=("$!")
  done
  shopt -u nullglob

  for pid in "${pids[@]}"; do
    wait "$pid"
  done

  sleep 300
done
EOF

chmod +x "$runner"

cat > /etc/systemd/system/$service.service << EOF
[Unit]
After=docker.service

[Service]
ExecStartPre=mkdir -p /tmp/custom_metrics
ExecStart=$runner

[Install]
WantedBy=default.target
EOF

systemctl daemon-reload
systemctl restart $service
systemctl enable $service


exit 0
