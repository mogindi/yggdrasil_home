#!/bin/bash
set -euo pipefail

while true; do
  pids=()
  scripts=()

  shopt -s nullglob
  for script in /opt/custom_metrics/*; do
    [[ -f "$script" ]] || continue
    timeout 180s bash "$script" &
    pids+=("$!")
    scripts+=("$script")
  done
  shopt -u nullglob

  # A single failed or timed-out collector must not stop the other checks.
  for index in "${!pids[@]}"; do
    if wait "${pids[$index]}"; then
      :
    else
      status=$?
      printf 'Custom metric collector %s exited with status %s\n' "${scripts[$index]}" "$status" >&2
    fi
  done

  sleep 300
done
