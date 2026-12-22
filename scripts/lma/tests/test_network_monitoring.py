import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

COLLECTOR = Path(__file__).resolve().parents[1] / "network_monitoring" / "collect.py"
SPEC = importlib.util.spec_from_file_location("network_collector", COLLECTOR)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class NetworkMonitoringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.units = Path(self.temp.name)
        self.config = {
            "main_routes": ["10.1.0.0/24 via 192.0.2.3 dev br0"],
            "route_tables": [
                {"table": "first", "network_cidr": "192.0.2.0/28",
                 "routes": ["192.0.2.0/28 dev br0", "default via 192.0.2.1 dev br0"]},
                {"table": "second", "network_cidr": "198.51.100.0/28",
                 "routes": ["198.51.100.0/28 dev br0", "192.0.2.0/28 dev br0",
                            "default via 198.51.100.1 dev br0"]},
            ],
            "policy_table_precedence": ["second", "first"],
            "host_addresses": ["192.0.2.2/28", "198.51.100.2/28"],
            "policy_lookups": [
                {"name": "first_flow", "source_table": "first", "destination": "10.1.0.1", "table": "first"},
                {"name": "second_flow", "source_table": "second", "destination": "10.1.0.1", "table": "second"},
            ],
            "main_defaults": [
                {"family": "inet", "via": "203.0.113.1", "dev": "eth0", "onlink": True},
                {"family": "inet6", "via": "fe80::1", "dev": "eth0", "metric": 1024},
            ],
        }
        self.routes = {
            (4, "main"): [
                {"dst": "10.1.0.0/24", "gateway": "192.0.2.3", "dev": "br0"},
                {"dst": "default", "gateway": "203.0.113.1", "dev": "eth0", "flags": ["onlink"]},
            ],
            (4, "first"): [
                {"dst": "192.0.2.0/28", "dev": "br0"},
                {"dst": "default", "gateway": "192.0.2.1", "dev": "br0"},
            ],
            (4, "second"): [
                {"dst": "198.51.100.0/28", "dev": "br0"},
                {"dst": "192.0.2.0/28", "dev": "br0"},
                {"dst": "default", "gateway": "198.51.100.1", "dev": "br0"},
            ],
            (6, "main"): [
                {"dst": "default", "gateway": "fe80::1", "dev": "eth0", "metric": 1024},
            ],
        }
        self.rules = [
            {"priority": 100, "src": "all", "dst": "198.51.100.0", "dstlen": 28, "table": "second"},
            {"priority": 101, "src": "198.51.100.0", "srclen": 28, "table": "second"},
            {"priority": 102, "src": "all", "dst": "192.0.2.0", "dstlen": 28, "table": "first"},
            {"priority": 103, "src": "192.0.2.0", "srclen": 28, "table": "first"},
        ]
        self.selected_tables = {"192.0.2.2": "first", "198.51.100.2": "second"}
        for table, routes in [("main", self.config["main_routes"])] + [
            (entry["table"], entry["routes"]) for entry in self.config["route_tables"]
        ]:
            filename = ("network_create_routes.service" if table == "main"
                        else f"network_create_route_table_{table}.service")
            lines = [f'ExecStart=/bin/bash -c "ip route add {route} table {table}"' for route in routes]
            if table != "main":
                cidr = next(item["network_cidr"] for item in self.config["route_tables"]
                            if item["table"] == table)
                lines += [f'ExecStart=/bin/bash -c "ip rule add {side} {cidr} lookup {table}"'
                          for side in ("from", "to")]
            (self.units / filename).write_text("\n".join(lines), encoding="utf-8")

    def read_ip(self, args, allow_missing_table=False, allow_lookup_failure=False):
        if args == ["-4", "rule", "show"]:
            return self.rules
        if args[:3] == ["-4", "route", "get"]:
            table = self.selected_tables.get(args[-1])
            return [{"table": table}] if table else []
        return self.routes.get((int(args[0][1:]), args[-1]), [])

    def collect(self):
        return collector.collect(self.config, self.read_ip, self.units, now=1234)

    def test_healthy_snapshot(self):
        metrics = self.collect()
        for key in ("network_routes_all_healthy", "network_policy_rules_all_healthy",
                    "network_defaults_all_healthy", "network_routes_collection_success"):
            self.assertEqual(metrics[key], 1, key)
        self.assertEqual(metrics["network_routes_last_success_timestamp_seconds"], 1234)
        self.assertEqual(metrics["network_routes_second_expected_routes"], 3)
        self.assertEqual(metrics["network_policy_second_to_priority"], 100)

    def test_missing_route_and_wrong_gateway(self):
        self.routes[(4, "second")][-1]["gateway"] = "198.51.100.2"
        metrics = self.collect()
        self.assertEqual(metrics["network_routes_all_healthy"], 0)
        self.assertEqual(metrics["network_routes_second_present_routes"], 2)
        self.assertEqual(metrics["network_routes_collection_success"], 1)

    def test_missing_persistent_unit_even_if_kernel_route_exists(self):
        (self.units / "network_create_route_table_second.service").unlink()
        metrics = self.collect()
        self.assertEqual(metrics["network_routes_second_present_routes"], 3)
        self.assertEqual(metrics["network_routes_second_configured"], 0)
        self.assertEqual(metrics["network_routes_all_healthy"], 0)
        self.assertEqual(metrics["network_policy_rules_all_healthy"], 0)

    def test_missing_qualified_or_duplicate_rules_are_unhealthy(self):
        self.rules[0]["fwmark"] = "0x1"
        self.assertEqual(self.collect()["network_policy_rules_all_healthy"], 0)
        del self.rules[0]["fwmark"]
        self.rules.append(dict(self.rules[0]))
        self.assertEqual(self.collect()["network_policy_rules_all_healthy"], 0)

    def test_reversed_priority_and_missing_default(self):
        self.rules[0]["priority"] = 200
        self.rules[1]["priority"] = 201
        self.routes[(6, "main")] = []
        metrics = self.collect()
        self.assertEqual(metrics["network_policy_order_healthy"], 0)
        self.assertEqual(metrics["network_defaults_all_healthy"], 0)
        self.assertEqual(metrics["network_default_inet_present"], 1)
        self.assertEqual(metrics["network_default_inet6_present"], 0)

    def test_default_flags_and_metric(self):
        self.routes[(4, "main")][-1]["flags"] = []
        self.routes[(6, "main")][0]["metric"] = 512
        self.assertEqual(self.collect()["network_defaults_all_healthy"], 0)

    def test_shadowed_default_and_policy_lookup(self):
        self.routes[(6, "main")].append(
            {"dst": "default", "gateway": "fe80::2", "dev": "eth0", "metric": 100}
        )
        self.selected_tables["192.0.2.2"] = "main"
        metrics = self.collect()
        self.assertEqual(metrics["network_defaults_all_healthy"], 0)
        self.assertEqual(metrics["network_policy_rules_all_healthy"], 0)
        self.assertEqual(metrics["network_policy_lookup_first_flow_healthy"], 0)

    def test_invalid_configuration_fails_closed(self):
        self.config["policy_table_precedence"] = ["first"]
        with self.assertRaises(ValueError):
            self.collect()
        self.config["policy_table_precedence"] = ["second", "first"]
        self.config["route_tables"][0]["routes"] = ["default via 192.0.2.1 dev br0 nonsense"]
        with self.assertRaises(ValueError):
            self.collect()

    def test_atomic_output(self):
        destination = self.units / "metrics" / "routes.json"
        collector.write_atomic(destination, {"value": 1})
        collector.write_atomic(destination, {"value": 2})
        self.assertEqual(json.loads(destination.read_text()), {"value": 2})
        self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_query_errors_do_not_create_a_healthy_snapshot(self):
        def failing_reader(args, allow_missing_table=False):
            raise RuntimeError("ip failed")
        with self.assertRaises(RuntimeError):
            collector.collect(self.config, failing_reader, self.units)

    def test_collection_error_preserves_last_success_timestamp(self):
        config_path = self.units / "config.json"
        config_path.write_text(json.dumps(self.config))
        output = self.units / "metrics.json"
        output.write_text(json.dumps({
            "network_routes_last_success_timestamp_seconds": 1234,
            "network_routes_collection_success": 1,
        }))
        result = subprocess.run(
            [sys.executable, str(COLLECTOR), "--config", str(config_path), "--output", str(output)],
            env=dict(os.environ, PATH=str(self.units)), capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        metrics = json.loads(output.read_text())
        self.assertEqual(metrics["network_routes_collection_success"], 0)
        self.assertEqual(metrics["network_routes_last_success_timestamp_seconds"], 1234)

    def test_runner_continues_after_collector_failure(self):
        runner = COLLECTOR.parents[3] / "custom_exporter" / "custom-metrics-runner.sh"
        script = runner.read_text().replace("/opt/custom_metrics/*", '"$1"/*').replace("  sleep 300", "  exit 0")
        (self.units / "failed.sh").write_text("exit 7\n")
        (self.units / "healthy.sh").write_text('printf healthy > "$1/result"\n'.replace("$1", str(self.units)))
        result = subprocess.run(["bash", "-c", script, "runner", str(self.units)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.units / "result").read_text(), "healthy")
        self.assertIn("failed.sh exited with status 7", result.stderr)


if __name__ == "__main__":
    unittest.main()
