from prometheus_client import start_http_server, Gauge
import json
import math
import os
import time

script_dir = "/tmp/custom_metrics"

metric_list = []
metric_object_list = []


def parse_metrics(path):
    if not path.endswith(".json"):
        return
    try:
        with open(path, "r", encoding="utf-8") as metrics_file:
            contents_json = json.load(metrics_file)
        if not isinstance(contents_json, dict):
            raise ValueError("custom metrics JSON must be an object")
        for metric, value in contents_json.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"custom metric {metric!r} must have a finite numeric value")
            if metric in metric_list:
                index = metric_list.index(metric)
            else:
                metric_object = Gauge(metric, "Custom metric in file " + path)
                metric_list.append(metric)
                metric_object_list.append(metric_object)
                index = len(metric_list) - 1
            metric_object_list[index].set(value)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"Skipping invalid custom metrics file {path}: {exc}")


if __name__ == "__main__":
    start_http_server(8079)
    while True:
        for file in os.listdir(script_dir):
            if file.endswith(".json"):
                parse_metrics(os.path.join(script_dir, file))
        time.sleep(5)
