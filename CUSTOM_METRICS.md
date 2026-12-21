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
