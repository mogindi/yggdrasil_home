"""Run a command against isolated Heat services backed by a temporary DB/vhost.

The command receives the Heat URL in CYPRESS_heatAdaptiveApiUrl. The caller
provides a project-scoped token and project ID for readiness and cleanup.
"""

import argparse
import base64
import configparser
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib import error, parse, request

import yaml


ROOT = Path(__file__).resolve().parents[2]
LABEL = "com.yggdrasil.heat-adaptive-test"
IMAGE_TAG = "2025.2-ubuntu-noble-yggdrasil-adaptive-v1"
SECRETS = []
DIRECT_HTTP = request.build_opener(request.ProxyHandler({}))


def redact(output):
    for value in SECRETS:
        if value:
            output = output.replace(value, "[redacted]")
    return re.sub(r"://[^/@\s]+@", "://[redacted]@", output)


def run(args, *, data=None, timeout=90, check=True):
    result = subprocess.run(args, input=data, text=True, capture_output=True,
                            timeout=timeout)
    if check and result.returncode:
        detail = redact((result.stderr or result.stdout)[-2500:])
        raise RuntimeError(f"{args[0]} {args[1]} failed with exit "
                           f"{result.returncode}: {detail}")
    return result


def docker(*args, **kwargs):
    return run(["docker", *args], **kwargs)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_until(predicate, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except error.HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError("The isolated Heat API rejected the test token") from exc
        except (OSError, ValueError, error.URLError):
            pass
        time.sleep(0.5)
    raise RuntimeError("Timed out waiting for isolated Heat")


def get_config():
    result = docker("exec", "heat_engine", "cat", "/etc/heat/heat.conf")
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(result.stdout)
    return config


def mysql(password, sql):
    return docker(
        "exec", "-i", "mariadb", "sh", "-c",
        'read -r MYSQL_PWD; export MYSQL_PWD; '
        'exec mariadb -uroot --batch --skip-column-names',
        data=password + "\n" + sql + "\n")


def rabbit_request(base, credentials, path, method="GET", body=None,
                   missing_ok=False):
    auth = base64.b64encode(credentials.encode()).decode()
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(
        base.rstrip("/") + "/api/" + path, data=data, method=method,
        headers={"Authorization": "Basic " + auth,
                 "Content-Type": "application/json"})
    try:
        with DIRECT_HTTP.open(req, timeout=30) as response:
            return response.status
    except error.HTTPError as exc:
        if missing_ok and exc.code == 404:
            return 404
        raise RuntimeError(f"RabbitMQ management API returned {exc.code}") from exc


def isolated_config(config, name, password):
    defaults = config["DEFAULT"]
    for key in ("log_file", "log_dir"):
        defaults.pop(key, None)
    defaults["debug"] = "false"
    defaults["host"] = name
    defaults["num_engine_workers"] = "1"
    defaults["executor_thread_pool_size"] = "4"

    transport = parse.urlsplit(defaults["transport_url"])
    transport_url = parse.urlunsplit(transport._replace(path="/" + name))
    defaults["transport_url"] = transport_url
    notifications = config["oslo_messaging_notifications"]
    notifications["transport_url"] = transport_url
    notifications["driver"] = "noop"

    database = config["database"]
    db_url = parse.urlsplit(database["connection"])
    # Connect directly to the AIO MariaDB node. The shared ProxySQL
    # frontend only knows about the production service users.
    db_host = os.environ.get(
        "E2E_HEAT_DATABASE_HOST", socket.gethostbyname(socket.gethostname()))
    db_port = os.environ.get("E2E_HEAT_DATABASE_PORT", str(db_url.port or 3306))
    address = f"{db_host}:{db_port}"
    database["connection"] = parse.urlunsplit(db_url._replace(
        netloc=f"{name}:{password}@{address}", path="/" + name))
    return parse.unquote(transport.username or "")


def api_request(base, token, project, path="", method="GET"):
    url = f"{base}/v1/{project}/stacks{path}"
    req = request.Request(url, method=method, headers={"X-Auth-Token": token})
    with DIRECT_HTTP.open(req, timeout=15) as response:
        body = response.read()
        return json.loads(body) if body else {}


def cleanup_stack(base, token, project, name):
    stacks = api_request(base, token, project).get("stacks", [])
    for stack in stacks:
        if stack["stack_name"] == name:
            path = "/" + parse.quote(name, safe="") + "/" + stack["id"]
            api_request(base, token, project, path, "DELETE")
            wait_until(lambda: not any(
                item["stack_name"] == name
                for item in api_request(base, token, project).get("stacks", [])),
                timeout=120)


def container_remove(name, run_id):
    label = docker("inspect", "--format", f'{{{{index .Config.Labels "{LABEL}"}}}}',
                   name, check=False)
    if label.returncode == 0 and label.stdout.strip() == run_id:
        docker("rm", "-f", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("Provide the Cypress command after --")

    token = os.environ.get("E2E_HEAT_TOKEN", "")
    project = os.environ.get("E2E_HEAT_PROJECT_ID", "")
    stack = os.environ.get("CYPRESS_heatAdaptiveStackName", "")
    if not token or not re.fullmatch(r"(?:[a-fA-F0-9]{32}|[a-fA-F0-9-]{36})", project):
        parser.error("A project-scoped token and project UUID are required")
    if not re.fullmatch(r"e2e-heat-adaptive-[a-zA-Z0-9-]+", stack):
        parser.error("A unique e2e-heat-adaptive stack name is required")

    api_image = os.environ.get("E2E_HEAT_API_IMAGE",
                               f"localhost/yggdrasil/heat-api:{IMAGE_TAG}")
    engine_image = os.environ.get("E2E_HEAT_ENGINE_IMAGE",
                                  f"localhost/yggdrasil/heat-engine:{IMAGE_TAG}")
    for image in (api_image, engine_image):
        docker("image", "inspect", image)

    run_id = secrets.token_hex(6)
    name = "ygg_heat_e2e_" + run_id
    db_password = secrets.token_hex(24)
    passwords = yaml.safe_load(
        (ROOT / "workspace/etc/kolla/passwords.yml").read_text())
    root_password = str(passwords["database_password"])
    SECRETS.extend((root_password, db_password, token))
    config = get_config()
    for section in config.values():
        for key, value in section.items():
            if "password" in key or "secret" in key:
                SECRETS.append(value)
    transport = parse.urlsplit(config["DEFAULT"]["transport_url"])
    rabbit_password = parse.unquote(transport.password or "")
    rabbit_user = isolated_config(config, name, db_password)
    rabbit_credentials = rabbit_user + ":" + rabbit_password
    rabbit_base = os.environ.get(
        "E2E_HEAT_RABBIT_MANAGEMENT_URL", f"http://{transport.hostname}:15672")
    SECRETS.extend((rabbit_password, rabbit_credentials))
    if not rabbit_user:
        raise RuntimeError("The existing Heat transport has no RabbitMQ user")
    # Refuse to reuse any pre-existing database or broker namespace.
    existing = mysql(root_password, f"SHOW DATABASES LIKE '{name}'; "
                     f"SELECT User FROM mysql.user WHERE User='{name}';")
    if existing.stdout.strip():
        raise RuntimeError("The isolated database name is already in use")
    vhost_path = "vhosts/" + parse.quote(name, safe="")
    if rabbit_request(rabbit_base, rabbit_credentials, vhost_path,
                      missing_ok=True) != 404:
        raise RuntimeError("The isolated RabbitMQ vhost already exists")

    api_port, stats_port = port(), port()
    while stats_port == api_port:
        stats_port = port()
    base = f"http://127.0.0.1:{api_port}"
    containers = [name + "-api", name + "-engine", name + "-migrate"]
    db_created = rabbit_created = False
    api_started = False
    stop_monitor = threading.Event()
    peak = [0]

    def monitor():
        while not stop_monitor.wait(0.25):
            try:
                with socket.create_connection(("127.0.0.1", stats_port),
                                              timeout=1) as sock:
                    chunks = []
                    while chunk := sock.recv(65536):
                        chunks.append(chunk)
                stats = json.loads(b"".join(chunks))
                peak[0] = max(peak[0], sum(
                    worker["pid"] > 0 for worker in stats["workers"]))
            except (OSError, ValueError, KeyError):
                continue

    with tempfile.TemporaryDirectory(prefix="heat-adaptive-e2e-") as directory:
        conf_path = Path(directory) / "heat.conf"
        with conf_path.open("w") as stream:
            config.write(stream)
        conf_path.chmod(0o444)
        policy_path = Path(directory) / "policy.yaml"
        policy_path.write_text(docker(
            "exec", "heat_engine", "cat", "/etc/heat/policy.yaml").stdout)
        policy_path.chmod(0o444)
        mounts = [
            "--mount", f"type=bind,src={conf_path},dst=/etc/heat/heat.conf,readonly",
            "--mount", f"type=bind,src={policy_path},dst=/etc/heat/policy.yaml,readonly",
        ]
        common = ["--network", "host", "--user", "heat", "--label",
                  f"{LABEL}={run_id}", *mounts]
        thread = threading.Thread(target=monitor, daemon=True)
        try:
            db_created = True
            mysql(root_password, f"CREATE DATABASE `{name}`; "
                  f"CREATE USER '{name}'@'%' IDENTIFIED BY '{db_password}'; "
                  f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{name}'@'%';")
            rabbit_created = True
            rabbit_request(rabbit_base, rabbit_credentials, vhost_path,
                           "PUT", {})
            permission_path = "permissions/" + parse.quote(name, safe="") + "/" + parse.quote(rabbit_user, safe="")
            rabbit_request(rabbit_base, rabbit_credentials, permission_path,
                           "PUT", {"configure": ".*", "write": ".*", "read": ".*"})

            print("Migrating the isolated Heat database", flush=True)
            docker("run", "--rm", "--name", containers[2], *common, "--entrypoint",
                   "/var/lib/kolla/venv/bin/heat-manage", engine_image,
                   "--config-file", "/etc/heat/heat.conf", "db_sync", timeout=180)
            engine_runner = Path(__file__).with_name("delayed_engine.py").resolve()
            docker("run", "-d", "--name", containers[1], *common,
                   "--mount", f"type=bind,src={engine_runner},dst=/tmp/heat-test-engine.py,readonly",
                   "--entrypoint", "/var/lib/kolla/venv/bin/python", engine_image,
                   "/tmp/heat-test-engine.py",
                   "--config-file", "/etc/heat/heat.conf")
            docker("run", "-d", "--name", containers[0], *common, "--entrypoint",
                   "/var/lib/kolla/venv/bin/uwsgi", api_image, "--master",
                   "--processes", "4", "--enable-threads", "--lazy-apps",
                   "--plugins", "python3", "--http-socket", f"127.0.0.1:{api_port}",
                   "--stats", f"127.0.0.1:{stats_port}", "--module",
                   "heat.wsgi.api:application", "--need-app", "--add-header",
                   f"X-Yggdrasil-Heat-Test: {run_id}")
            api_started = True
            thread.start()
            wait_until(lambda: isinstance(api_request(base, token, project)
                                          .get("stacks"), list))
            print("Isolated Heat API and engine are ready", flush=True)
            env = dict(os.environ, CYPRESS_heatAdaptiveApiUrl=base,
                       CYPRESS_heatAdaptiveRun="true")
            result = subprocess.run(command, env=env)
            if result.returncode:
                raise RuntimeError(f"Cypress exited with code {result.returncode}")

            stop_monitor.set()
            thread.join()
            logs = docker("logs", containers[1]).stdout
            logs += docker("logs", containers[1]).stderr
            engine_peak = max([int(n) for n in re.findall(
                r"Heat RPC pool reached (\d+) threads", logs)] or [0])
            print(f"Observed API workers {peak[0]} and RPC threads {engine_peak}",
                  flush=True)
            if peak[0] < 2 or engine_peak < 2:
                raise RuntimeError("The live workload did not trigger both pools")
        except Exception:
            for container in containers:
                logs = docker("logs", container, check=False)
                output = logs.stdout + logs.stderr
                output = redact(output)
                if output:
                    print(f"{container} logs:\n{output[-3000:]}", file=sys.stderr)
            raise
        finally:
            stop_monitor.set()
            if thread.is_alive():
                thread.join(timeout=3)
            cleanup_errors = []
            if api_started:
                try:
                    cleanup_stack(base, token, project, stack)
                except Exception as exc:
                    cleanup_errors.append(f"stack cleanup failed ({type(exc).__name__})")
            for container in containers:
                try:
                    container_remove(container, run_id)
                except Exception as exc:
                    cleanup_errors.append(f"container cleanup failed ({type(exc).__name__})")
            if rabbit_created:
                try:
                    rabbit_request(rabbit_base, rabbit_credentials, vhost_path,
                                   "DELETE", missing_ok=True)
                except Exception as exc:
                    cleanup_errors.append(f"vhost {name} cleanup failed ({type(exc).__name__})")
            if db_created:
                try:
                    mysql(root_password, f"DROP DATABASE IF EXISTS `{name}`; "
                          f"DROP USER IF EXISTS '{name}'@'%';")
                except Exception as exc:
                    cleanup_errors.append(f"database {name} cleanup failed ({type(exc).__name__})")
            if cleanup_errors:
                raise RuntimeError("; ".join(cleanup_errors))
            print("Removed isolated Heat containers, database and vhost", flush=True)


def terminate(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except Exception as exc:
        print(f"Heat adaptive E2E failed: {exc}", file=sys.stderr)
        sys.exit(1)
