# Application custom metrics

Signup and FinOps service containers mount the host custom-metrics directory at
/tmp/custom_metrics. Their custom_metrics module writes source-owned JSON
files there using atomic replacement, so the existing custom exporter can scrape
numeric values without an application HTTP metrics endpoint.

Use write_custom_metrics(source, metrics) for numeric gauge snapshots and
record_alert_event(source, metric_name) for an event timestamp gauge. Choose a
stable source name for each writer; the helper writes a source-named JSON file.
Metric names must be Prometheus-compatible and unique across sources. Avoid
project, user, or other high-cardinality labels because this exporter supports
scalar values only.

A JSON metric appears in Prometheus after the custom exporter reads the file.
To notify on a metric, add a Prometheus alert rule under
scripts/lma/prometheus-alerts; the existing Alertmanager route handles delivery
and uses PagerDuty only when that integration is enabled. Deploy rules with the
normal reviewed monitoring workflow.

## OVN metadata monitoring

The existing `custom-metrics-scripts` service runs the scripts in
`scripts/lma/custom_metrics` repeatedly, waiting 300 seconds between cycles.
`ovn_metadata.sh` checks Docker access from inside the OVN metadata agent and
publishes a success gauge and the timestamp of every completed check. A
failed check still updates the timestamp. The alerts in `openstack.rules`
cover failed checks, stale or missing checks, and an unavailable exporter.

The `custom` scrape targets currently correspond to deployment nodes, each of
which runs the OVN metadata agent. Update the target selection and missing-check
alert if the deployment gains nodes without that agent. This check diagnoses
Docker access. Guest-side metadata and first-boot execution need separate canary
checks to cover the full path.

Run the collector tests with `python3 -m unittest discover -s scripts/lma/tests`.
Run the alert tests with `promtool test rules scripts/lma/prometheus-alerts/tests/openstack-metadata.rules.test.yml`.

## Inventory-backed network monitoring

When `network_expected_main_defaults` is set for a host, Ansible renders
`/etc/yggdrasil/network-monitoring.json` from the host's default gateways,
`network_extra_routes_main_table`, `network_extra_route_tables`,
`network_expected_policy_table_precedence`, and
`network_expected_policy_lookups`. The latter selects a source address from
`network_attached_prov_ips` for each named source table. Keep the precedence
and lookup expectations aligned with the intended routing policy.

The collector compares the manifest with the kernel's routes and rules and
the persistent route systemd units. It checks the preferred main-table IPv4
and IPv6 defaults and performs read-only kernel lookups for the declared
traffic flows. Lookups do not send packets. Gateway reachability still needs
a separate probe.

Each completed scan atomically publishes health gauges and
`network_routes_last_success_timestamp_seconds`. Collection errors retain the
previous success timestamp and set `network_routes_collection_success` to
zero. A detected routing mismatch counts as a completed scan. The runner logs
individual script failures and continues running the other collectors.

The route rules alert on mismatches, failed or stale collection, missing
collector metrics, and missing expected scrape targets. The expected targets
are recording rules rendered from the inventory. The existing
`CustomExporterTargetDown` alert covers scrape failures. The monitoring
configuration is opt-in per host, so other inventories retain the original
route checks.

For a monitoring-only rollout, run `ansible/network_monitoring.yml` with
the intended inventory. The playbook checks live state before switching the
collector and restarts the custom metrics runner one node at a time. It stages
the Kolla configuration and restarts only the Prometheus server on each host,
verifying loaded rules and fresh metrics before proceeding. A failed Prometheus
rollout restores the previous configuration. The playbook does not configure
network routes. The controller's Kolla configuration directory can be specified
with `network_prometheus_config_dir` when deploying from a separate checkout.

Run the collector tests with `python3 -m unittest discover -s scripts/lma/tests`
and the alert tests with
`promtool test rules scripts/lma/prometheus-alerts/tests/routes.rules.test.yml`.

## Octavia amphora client certificate

octavia_certificate.sh reads the host-side Octavia worker client certificate
and publishes its expiry timestamp plus collector health through the custom
exporter. Prometheus alerts when the certificate has less than 30 days left,
and also reports failed, stale, or missing collection.

Deploy the collector and its rules with make octavia-cert-monitoring. This
installs the collector on deployment nodes, restarts the custom-metrics runner
only when the collector changes, copies the alert rules, and reconfigures only
Prometheus.
