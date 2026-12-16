#!/usr/bin/env python3
"""Render the real Kolla HAProxy role with and without the Zun override."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
KOLLA = ROOT / "workspace/kolla-ansible/ansible"
ANSIBLE = ROOT / "workspace/kolla-venv/bin/ansible-playbook"
OVERRIDE = ROOT / "ansible/templates/zun_wsproxy_haproxy.cfg.j2"


@unittest.skipUnless(KOLLA.is_dir() and ANSIBLE.is_file(), "Kolla is not installed")
class ZunWsproxyHaproxyTest(unittest.TestCase):
    def render(self, directory, override, external):
        config = directory / "config"
        output = directory / "rendered"
        (config / "haproxy-config").mkdir(parents=True)
        (output / "haproxy/services.d").mkdir(parents=True)
        if override:
            shutil.copyfile(OVERRIDE, config / "haproxy-config/zun-wsproxy.cfg")

        hosts = {"controller": {"ansible_connection": "local"}}
        for name in ("node1", "node2"):
            hosts[name] = {
                "ansible_connection": "local",
                "api_interface": "eth0",
                "api_address_family": "ipv4",
            }
        inventory = {
            "all": {
                "hosts": hosts,
                "children": {"zun-wsproxy": {"hosts": {"node1": {}, "node2": {}}}},
            }
        }
        services = {
            "zun-wsproxy": {
                "enabled": True,
                "group": "zun-wsproxy",
                "haproxy": {
                    "zun_wsproxy": {"enabled": True, "mode": "http", "port": 6784},
                    "zun_wsproxy_external": {
                        "enabled": True, "mode": "http", "port": 6784, "external": True,
                    },
                },
            },
            "other-service": {
                "enabled": True,
                "group": "zun-wsproxy",
                "haproxy": {"other": {"enabled": True, "mode": "http", "port": 1234}},
            },
        }
        play = [{
            "hosts": "controller",
            "gather_facts": False,
            "vars": {
                "project_name": "zun",
                "project_services": services,
                "node_custom_config": str(config),
                "node_config_directory": str(output),
                "enable_haproxy": True,
                "enable_external_api_firewalld": False,
                "haproxy_single_external_frontend": False,
                "haproxy_enable_external_vip": external,
                "kolla_internal_vip_address": "192.0.2.100",
                "kolla_external_vip_address": "192.0.2.101",
                "kolla_enable_tls_internal": False,
                "kolla_enable_tls_external": False,
                "haproxy_enable_http2": False,
            },
            "pre_tasks": [{
                "ansible.builtin.set_fact": {
                    "hostname": "{{ item.name }}",
                    "eth0": {"ipv4": {"address": "{{ item.address }}"}},
                    "cacheable": True,
                },
                "delegate_to": "{{ item.name }}",
                "delegate_facts": True,
                "loop": [
                    {"name": "node1", "address": "192.0.2.1"},
                    {"name": "node2", "address": "192.0.2.2"},
                ],
            }],
            "roles": ["haproxy-config"],
            "handlers": [{
                "name": "Restart haproxy container",
                "ansible.builtin.debug": {"msg": "Rendering test only"},
            }],
        }]
        (directory / "inventory.json").write_text(json.dumps(inventory))
        (directory / "playbook.json").write_text(json.dumps(play))
        (directory / "ansible.cfg").write_text("[defaults]\n")
        environment = os.environ.copy()
        environment.update({
            "ANSIBLE_CONFIG": str(directory / "ansible.cfg"),
            "ANSIBLE_ROLES_PATH": str(KOLLA / "roles"),
            "ANSIBLE_FILTER_PLUGINS": str(KOLLA / "filter_plugins"),
            "ANSIBLE_TRANSFORM_INVALID_GROUP_CHARS": "ignore",
            "ANSIBLE_LOCAL_TEMP": str(directory / "local-tmp"),
            "ANSIBLE_REMOTE_TEMP": str(directory / "remote-tmp"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        result = subprocess.run(
            [str(ANSIBLE), "-i", "inventory.json", "playbook.json"],
            cwd=directory, env=environment, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return {
            name: (output / "haproxy/services.d" / name).read_text()
            for name in ("zun-wsproxy.cfg", "other-service.cfg")
        }

    def test_only_zun_backends_get_a_timeout_on_all_nodes(self):
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory(
                prefix=".zun-haproxy-test-", dir=ROOT
            ) as temporary:
                root = Path(temporary)
                (root / "baseline").mkdir()
                (root / "override").mkdir()
                baseline = self.render(root / "baseline", False, external)
                updated = self.render(root / "override", True, external)
                zun = updated["zun-wsproxy.cfg"]
                self.assertEqual(zun.count("timeout tunnel 30m"), 2 if external else 1)
                self.assertIn("server node1 192.0.2.1:6784", zun)
                self.assertIn("server node2 192.0.2.2:6784", zun)
                lines = [line.strip() for line in zun.splitlines()
                         if line.strip() and line.strip() != "timeout tunnel 30m"]
                self.assertEqual(lines, [line.strip() for line in
                                 baseline["zun-wsproxy.cfg"].splitlines() if line.strip()])
                self.assertEqual(updated["other-service.cfg"], baseline["other-service.cfg"])


if __name__ == "__main__":
    unittest.main()
