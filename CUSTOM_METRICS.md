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
