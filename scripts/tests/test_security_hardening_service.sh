#!/bin/bash

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
test_dir=$(mktemp -d)
trap 'rm -rf "$test_dir"' EXIT

template="$repo_root/ansible/templates/security_hardening.service.j2"

cat > "$test_dir/inventory.yaml" <<'EOF'
all:
  children:
    deployment_nodes:
      hosts:
        test-controller:
          ansible_connection: local
          ansible_default_ipv4:
            address: 10.0.10.11
EOF

ANSIBLE_STDOUT_CALLBACK=default ansible localhost -c local \
  -m ansible.builtin.template \
  -a "src=$template dest=$test_dir/early.service" \
  -e '{"item":{"script":"auditd.sh","early":true}}' >/dev/null

ANSIBLE_STDOUT_CALLBACK=default ansible localhost -c local \
  -m ansible.builtin.template \
  -a "src=$template dest=$test_dir/late.service" \
  -e '{"item":{"script":"auditd.sh","after":"apt-daily.service apt-daily-upgrade.service"}}' >/dev/null

ANSIBLE_STDOUT_CALLBACK=default ansible test-controller -i "$test_dir/inventory.yaml" -c local \
  -m ansible.builtin.template \
  -a "src=$template dest=$test_dir/iptables.service" \
  -e '{"item":{"script":"iptables.sh","early":true},"network_openstack_mgmt_ip":"10.0.10.11/24","network_ceph_public_ip":"10.0.50.11/24","network_ceph_cluster_ip":"10.0.60.11/24","openstack_amphora_network":{"cidr":"10.1.0.99/24"},"openstack_public_network":{"subnets":[{"cidr":"192.168.150.0/24"}]},"vpn_ip":"10.84.0.1/24"}' >/dev/null

ANSIBLE_STDOUT_CALLBACK=default ansible test-controller -i "$test_dir/inventory.yaml" -c local \
  -m ansible.builtin.template \
  -a "src=$template dest=$test_dir/iptables-no-octavia.service" \
  -e '{"item":{"script":"iptables.sh","early":true},"network_openstack_mgmt_ip":"10.0.10.11/24","network_ceph_public_ip":"10.0.50.11/24","network_ceph_cluster_ip":"10.0.60.11/24","openstack_public_network":{"subnets":[{"cidr":"192.168.150.0/24"}]},"vpn_ip":"10.84.0.1/24"}' >/dev/null

grep -Fqx 'Wants=network-pre.target' "$test_dir/early.service"
grep -Fqx 'Before=network-pre.target shutdown.target' "$test_dir/early.service"
grep -Fqx 'After=local-fs.target' "$test_dir/early.service"
grep -Fqx 'DefaultDependencies=no' "$test_dir/early.service"
grep -Fqx 'WantedBy=sysinit.target' "$test_dir/early.service"
! grep -Fq 'network-online.target' "$test_dir/early.service"

grep -Fqx 'Wants=network-online.target' "$test_dir/late.service"
grep -Fqx 'After=network-online.target apt-daily.service apt-daily-upgrade.service' "$test_dir/late.service"
grep -Fqx 'WantedBy=multi-user.target' "$test_dir/late.service"
! grep -Fq 'DefaultDependencies=no' "$test_dir/late.service"

grep -Fqx 'Environment="OCTAVIA_MGMT_NET=10.1.0.0/24"' "$test_dir/iptables.service"
! grep -Fq 'OCTAVIA_MGMT_NET=' "$test_dir/iptables-no-octavia.service"

echo "security hardening service ordering test passed"
