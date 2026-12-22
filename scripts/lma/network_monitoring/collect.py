#!/usr/bin/env python3
"""Compare kernel routing state and persistent route units with an Ansible manifest."""

import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time


def metric_name(value):
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def network(value, version=4):
    if value == "default":
        value = "0.0.0.0/0" if version == 4 else "::/0"
    result = ipaddress.ip_network(value, strict=False)
    if result.version != version:
        raise ValueError(f"Unexpected address family for {value}")
    return str(result)


def parse_route(value):
    """Parse the route syntax emitted by network_extra_route_tables."""
    parts = shlex.split(value)
    if not parts:
        raise ValueError("Empty route")
    route = {"dst": network(parts[0]), "gateway": None}
    index = 1
    while index < len(parts):
        key = parts[index]
        if key == "onlink":
            route["onlink"] = True
            index += 1
            continue
        if key not in ("via", "dev", "metric") or index + 1 >= len(parts):
            raise ValueError(f"Unsupported route syntax: {value}")
        argument = parts[index + 1]
        if key == "via":
            gateway = ipaddress.ip_address(argument)
            if gateway.version != 4:
                raise ValueError(f"Expected IPv4 gateway: {value}")
            route["gateway"] = str(gateway)
        elif key == "metric":
            route["metric"] = int(argument)
            if route["metric"] < 0:
                raise ValueError("Negative route metric")
        else:
            route["dev"] = argument
        index += 2
    if not route.get("dev"):
        raise ValueError(f"Route needs a device: {value}")
    return route


def validate_config(config):
    main = config["main_routes"]
    tables = config["route_tables"]
    defaults = config["main_defaults"]
    precedence = config["policy_table_precedence"]
    if not isinstance(main, list) or not main or not isinstance(tables, list) or not tables:
        raise ValueError("Main routes and policy tables must be nonempty lists")
    names = [table["table"] for table in tables]
    if (len(set(names)) != len(names)
            or any(not re.fullmatch(r"[A-Za-z0-9_]+", name)
                   or name in ("main", "default", "local") for name in names)
            or len(set(map(metric_name, names))) != len(names)):
        raise ValueError("Invalid or duplicate routing table names")
    if len(precedence) != len(names) or set(precedence) != set(names):
        raise ValueError("Policy precedence must list every routing table exactly once")
    cidrs = []
    for table in tables:
        cidrs.append(network(table["network_cidr"]))
        if not isinstance(table["routes"], list) or not table["routes"]:
            raise ValueError(f"No routes defined for {table['table']}")
    if len(set(cidrs)) != len(cidrs):
        raise ValueError("Duplicate policy network")
    addresses = [ipaddress.ip_interface(value) for value in config["host_addresses"]]
    for cidr in cidrs:
        if sum(address.ip in ipaddress.ip_network(cidr) for address in addresses) != 1:
            raise ValueError(f"Expected exactly one host address in {cidr}")
    lookups = config["policy_lookups"]
    if not isinstance(lookups, list) or not lookups:
        raise ValueError("Define representative policy lookups")
    lookup_names = set()
    for lookup in lookups:
        name = lookup["name"]
        if not re.fullmatch(r"[a-z0-9_]+", name) or name in lookup_names:
            raise ValueError("Invalid or duplicate policy lookup name")
        lookup_names.add(name)
        if lookup["source_table"] not in names or lookup["table"] not in names:
            raise ValueError(f"Unknown table in policy lookup {name}")
        if ipaddress.ip_address(lookup["destination"]).version != 4:
            raise ValueError(f"Expected IPv4 destination in policy lookup {name}")
    for routes in [main] + [table["routes"] for table in tables]:
        names_in_table = set()
        for route in routes:
            parse_route(route)
            name = metric_name(route)
            if not name or name in names_in_table:
                raise ValueError(f"Duplicate or invalid route: {route}")
            names_in_table.add(name)
    if not isinstance(defaults, list) or {d["family"] for d in defaults} != {"inet", "inet6"}:
        raise ValueError("Define one main default for both inet and inet6")
    if len(defaults) != 2:
        raise ValueError("Expected exactly two main defaults")
    for default in defaults:
        address = ipaddress.ip_address(default["via"])
        if address.version != (4 if default["family"] == "inet" else 6) or not default.get("dev"):
            raise ValueError("Invalid main default gateway or device")
        if "onlink" in default and not isinstance(default["onlink"], bool):
            raise ValueError("onlink must be a boolean")
        if "metric" in default and (type(default["metric"]) is not int or default["metric"] < 0):
            raise ValueError("Invalid default route metric")


def read_ip(arguments, allow_missing_table=False, allow_lookup_failure=False):
    process = subprocess.run(
        ["ip", "-j", *arguments], capture_output=True, text=True, timeout=20, check=False
    )
    if process.returncode:
        error = process.stderr.strip()
        if allow_lookup_failure and "RTNETLINK answers:" in error:
            return []
        if allow_missing_table and (
            "FIB table does not exist" in error or "table id value is invalid" in error
        ):
            return []
        raise RuntimeError(f"ip {' '.join(arguments)} failed: {error}")
    data = json.loads(process.stdout)
    if not isinstance(data, list):
        raise ValueError("ip returned an unexpected JSON value")
    return data


def route_matches(expected, actual, version=4):
    try:
        if actual.get("type", "unicast") != "unicast":
            return False
        if network(actual.get("dst", "default"), version) != expected["dst"]:
            return False
        gateway = actual.get("gateway")
        if (str(ipaddress.ip_address(gateway)) if gateway else None) != expected.get("gateway"):
            return False
        if actual.get("dev") != expected.get("dev"):
            return False
        if "onlink" in expected and ("onlink" in actual.get("flags", [])) != expected["onlink"]:
            return False
        if "metric" in expected and int(actual.get("metric", 0)) != expected["metric"]:
            return False
        return True
    except (ValueError, TypeError):
        return False


def preferred_default_matches(expected, routes, version):
    """Require the preferred default to match, including equal-metric alternatives."""
    defaults = [route for route in routes
                if network(route.get("dst", "default"), version) == expected["dst"]]
    if not defaults:
        return False
    best_metric = min(int(route.get("metric", 0)) for route in defaults)
    preferred = [route for route in defaults if int(route.get("metric", 0)) == best_metric]
    return all(route_matches(expected, route, version) for route in preferred)


def unit_contents(directory, table):
    filename = ("network_create_routes.service" if table == "main"
                else f"network_create_route_table_{table}.service")
    try:
        return (Path(directory) / filename).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def unit_routes(contents, table):
    pattern = r"ip route add (.*?) table " + re.escape(table) + r'(?=["\s]|$)'
    return {tuple(shlex.split(route)) for route in re.findall(pattern, contents)}


def unit_rules(contents, table):
    pattern = r"ip rule add (from|to) (\S+) lookup " + re.escape(table) + r'(?=["\s]|$)'
    return set(re.findall(pattern, contents))


def rule_network(rule, side):
    value = rule.get(side, "all")
    if value == "all":
        return "all"
    length = rule.get("srclen" if side == "src" else "dstlen")
    if "/" not in value and length is not None:
        value = f"{value}/{length}"
    return network(value)


def matching_rule_priorities(rules, cidr, direction, table):
    """Only accept simple, unqualified rules generated by our Ansible task."""
    allowed = {"priority", "src", "srclen", "dst", "dstlen", "table", "protocol", "flags"}
    matches = []
    for rule in rules:
        if set(rule) - allowed or rule.get("flags") or str(rule.get("table")) != table:
            continue
        try:
            src, dst = rule_network(rule, "src"), rule_network(rule, "dst")
            wanted = (cidr, "all") if direction == "from" else ("all", cidr)
            if (src, dst) == wanted and type(rule.get("priority")) is int:
                matches.append(rule["priority"])
        except (ValueError, TypeError):
            continue
    return matches


def collect(config, ip_reader=read_ip, unit_dir="/etc/systemd/system", now=None):
    validate_config(config)
    metrics = {}
    all_routes_ok = True
    tables = config["route_tables"]
    route_sets = [("main", config["main_routes"])] + [
        (table["table"], table["routes"]) for table in tables
    ]
    units = {}
    for table, routes in route_sets:
        units[table] = unit_contents(unit_dir, table)
        configured = unit_routes(units[table], table)
        actual = ip_reader(["-4", "route", "show", "table", table], allow_missing_table=True)
        present_count = 0
        config_count = 0
        for route in routes:
            expected = parse_route(route)
            present = any(route_matches(expected, item) for item in actual)
            is_configured = tuple(shlex.split(route)) in configured
            present_count += int(present)
            config_count += int(is_configured)
            metrics[f"network_route_{metric_name(table)}_{metric_name(route)}_present"] = int(present)
        healthy = present_count == len(routes) and config_count == len(routes)
        prefix = f"network_routes_{metric_name(table)}"
        metrics[f"{prefix}_configured"] = int(config_count == len(routes))
        metrics[f"{prefix}_expected_routes"] = len(routes)
        metrics[f"{prefix}_present_routes"] = present_count
        metrics[f"{prefix}_healthy"] = int(healthy)
        all_routes_ok = all_routes_ok and healthy
    metrics["network_routes_all_healthy"] = int(all_routes_ok)

    rules = ip_reader(["-4", "rule", "show"])
    policy_ok = True
    priorities = {}
    for table in tables:
        name, cidr = table["table"], network(table["network_cidr"])
        configured_rules = unit_rules(units[name], name)
        configured_ok = True
        priorities[name] = []
        for direction in ("from", "to"):
            configured_ok = configured_ok and (direction, table["network_cidr"]) in configured_rules
            matches = matching_rule_priorities(rules, cidr, direction, name)
            present = len(matches) == 1
            metrics[f"network_policy_{metric_name(name)}_{direction}_present"] = int(present)
            metrics[f"network_policy_{metric_name(name)}_{direction}_priority"] = matches[0] if present else -1
            policy_ok = policy_ok and present
            if present:
                priorities[name].append(matches[0])
        metrics[f"network_policy_{metric_name(name)}_configured"] = int(configured_ok)
        policy_ok = policy_ok and configured_ok
    order_ok = all(len(value) == 2 for value in priorities.values())
    order = config["policy_table_precedence"]
    for first, second in zip(order, order[1:]):
        if not priorities[first] or not priorities[second] or max(priorities[first]) >= min(priorities[second]):
            order_ok = False
    metrics["network_policy_order_healthy"] = int(order_ok)
    table_networks = {table["table"]: ipaddress.ip_network(table["network_cidr"]) for table in tables}
    addresses = [ipaddress.ip_interface(value).ip for value in config["host_addresses"]]
    lookups_ok = True
    for lookup in config["policy_lookups"]:
        source = next(address for address in addresses if address in table_networks[lookup["source_table"]])
        selected = ip_reader(
            ["-4", "route", "get", lookup["destination"], "from", str(source)],
            allow_lookup_failure=True,
        )
        matches = len(selected) == 1 and str(selected[0].get("table")) == lookup["table"]
        metrics[f"network_policy_lookup_{lookup['name']}_healthy"] = int(matches)
        lookups_ok = lookups_ok and matches
    metrics["network_policy_lookups_all_healthy"] = int(lookups_ok)
    metrics["network_policy_rules_all_healthy"] = int(policy_ok and order_ok and lookups_ok)

    defaults_ok = True
    for default in config["main_defaults"]:
        family = default["family"]
        version = 4 if family == "inet" else 6
        actual = ip_reader([f"-{version}", "route", "show", "table", "main"], allow_missing_table=True)
        expected = {"dst": network("default", version), "gateway": str(ipaddress.ip_address(default["via"])),
                    "dev": default["dev"]}
        for key in ("onlink", "metric"):
            if key in default:
                expected[key] = default[key]
        present = preferred_default_matches(expected, actual, version)
        metrics[f"network_default_{family}_present"] = int(present)
        defaults_ok = defaults_ok and present
    metrics["network_defaults_all_healthy"] = int(defaults_ok)
    metrics["network_routes_collection_success"] = 1
    metrics["network_routes_last_success_timestamp_seconds"] = int(time.time() if now is None else now)
    return metrics


def write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".network-routes-", suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            json.dump(data, handle, sort_keys=True)
            handle.write("\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--validate", action="store_true")
    mode.add_argument("--check-live", action="store_true")
    args = parser.parse_args()
    if not args.validate and not args.check_live and not args.output:
        parser.error("--output is required for collection")
    try:
        with open(args.config, encoding="utf-8") as handle:
            config = json.load(handle)
        validate_config(config)
        if args.validate:
            return 0
        metrics = collect(config)
        if args.check_live:
            print(json.dumps(metrics, sort_keys=True))
            return 0 if all(metrics[key] for key in (
                "network_routes_all_healthy", "network_policy_rules_all_healthy",
                "network_defaults_all_healthy")) else 1
        write_atomic(args.output, metrics)
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Network collection failed: {error}", file=sys.stderr)
        if args.output and not args.validate and not args.check_live:
            previous = {}
            try:
                with open(args.output, encoding="utf-8") as handle:
                    candidate = json.load(handle)
                if isinstance(candidate, dict) and all(
                    type(value) in (int, float) and math.isfinite(value) for value in candidate.values()
                ):
                    previous = candidate
            except (OSError, ValueError, TypeError):
                pass
            previous["network_routes_collection_success"] = 0
            try:
                write_atomic(args.output, previous)
            except OSError as write_error:
                print(f"Could not publish collection error: {write_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
