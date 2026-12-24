#!/usr/bin/env python3
"""Render the real Kolla Ceph RGW HAProxy role with the upload timeout."""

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
OVERRIDE = ROOT / "ansible/templates/ceph_rgw_haproxy.cfg.j2"


@unittest.skipUnless(KOLLA.is_dir() and ANSIBLE.is_file(), "Kolla is not installed")
class CephRgwHaproxyTest(unittest.TestCase):
    def render(self, directory, override, external):
        config = directory / "config"
        output = directory / "rendered"
        (config / "haproxy-config").mkdir(parents=True)
        (output / "haproxy/services.d").mkdir(parents=True)
        if override:
            shutil.copyfile(OVERRIDE, config / "haproxy-config/ceph-rgw.cfg")

        hosts = {
            "controller": {"ansible_connection": "local"},
            "node1": {
                "ansible_connection": "local",
                "api_interface": "eth0",
                "api_address_family": "ipv4",
            },
        }
        inventory = {
            "all": {
                "hosts": hosts,
                "children": {"ceph-rgw": {"hosts": {"node1": {}}}},
            }
        }
        services = {
            "ceph-rgw": {
                "enabled": True,
                "group": "ceph-rgw",
                "haproxy": {
                    "radosgw": {
                        "enabled": True,
                        "mode": "http",
                        "port": 6780,
                        "custom_member_list": ["server rgw 192.0.2.1:6780 check"],
                    },
                    "radosgw_external": {
                        "enabled": True,
                        "mode": "http",
                        "port": 6780,
                        "external": True,
                        "custom_member_list": ["server rgw 192.0.2.1:6780 check"],
                    },
                },
            },
            "other-service": {
                "enabled": True,
                "group": "ceph-rgw",
                "haproxy": {"other": {"enabled": True, "mode": "http", "port": 1234}},
            },
        }
        play = [{
            "hosts": "controller",
            "gather_facts": False,
            "vars": {
                "project_name": "ceph-rgw",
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
                    "hostname": "node1",
                    "eth0": {"ipv4": {"address": "192.0.2.1"}},
                    "cacheable": True,
                },
                "delegate_to": "node1",
                "delegate_facts": True,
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
            for name in ("ceph-rgw.cfg", "other-service.cfg")
        }

    def test_only_ceph_rgw_gets_long_upload_timeouts(self):
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory(
                prefix=".ceph-rgw-haproxy-test-", dir=ROOT
            ) as temporary:
                root = Path(temporary)
                (root / "baseline").mkdir()
                (root / "override").mkdir()
                baseline = self.render(root / "baseline", False, external)
                updated = self.render(root / "override", True, external)
                ceph = updated["ceph-rgw.cfg"]
                self.assertIn("timeout client 30m", ceph)
                self.assertIn("timeout server 30m", ceph)
                self.assertIn("server rgw 192.0.2.1:6780 check", ceph)
                lines = [
                    line.strip()
                    for line in ceph.splitlines()
                    if line.strip() not in {"timeout client 30m", "timeout server 30m"}
                    and line.strip()
                ]
                self.assertEqual(
                    lines,
                    [line.strip() for line in baseline["ceph-rgw.cfg"].splitlines() if line.strip()],
                )
                self.assertEqual(updated["other-service.cfg"], baseline["other-service.cfg"])


if __name__ == "__main__":
    unittest.main()
