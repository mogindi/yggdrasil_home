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

install -D -m 0755 custom-metrics-runner.sh /usr/local/bin/custom-metrics-runner.sh
install -m 0644 custom-metrics-scripts.service /etc/systemd/system/$service.service

systemctl daemon-reload
systemctl restart $service
systemctl enable $service


exit 0
