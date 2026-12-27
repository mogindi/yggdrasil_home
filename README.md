# Yggdrasil Home

Yggdrasil Home is an infrastructure automation repository for standing up a full OpenStack environment with:

- host preparation and hardening,
- Docker and networking setup,
- Ceph deployment via `cephadm`,
- OpenStack control plane deployment via `kolla-ansible`, and
- Day-2 post-deploy bootstrap tasks (client, images, service initialization, alerting/LMA).

The repo is built around `make` targets that orchestrate Ansible playbooks and helper scripts.

---

## What this repository is for

Use this repository when you want to:

- Deploy an **all-in-one (AIO)** or multi-node OpenStack lab.
- Deploy a reproducible dev environment with Vagrant.
- Run specific lifecycle steps independently (prepare, deploy, reconfigure, upgrade, destroy).
- Bootstrap OpenStack test resources and service integrations (Octavia, RGW, Magnum, Manila, Trove).
- Deploy Senlin-backed VM autoscaling for OpenStack 2025.2.
- Enable LMA alerts and optional PagerDuty integration.

---

## Prerequisites

Minimum tooling:

```bash
apt install -y git make ansible bash-completion
ansible-galaxy collection install ansible.netcommon:2.5.1
```

Clone:

```bash
git clone git@github.com:yggdrasil-cloud-dk/open-yggdrasil-stack.git
cd open-yggdrasil-stack
```

### Build the Omarchy OpenStack image

The Omarchy image builder runs the Omarchy ISO inside a nested KVM guest,
which itself runs in an LXC VM. It creates a clean, unencrypted image with a
locked `omarchy` account, cloud-init, OpenSSH, and the QEMU guest agent. The
Yggdrasil console supplies the instance password or keypair at launch time.
The nested installer and uploaded image use BIOS firmware by default, which
is compatible with the Omarchy ISO in this nested build environment. Set
`OMARCHY_INSTALL_FIRMWARE=uefi` only on a host where the Omarchy ISO's UEFI
loader is known to work.

Initialize LXD once on the build host and source OpenStack credentials before
running the builder. On a host that already has the Home Dev Infra checkout and
only has a normal root filesystem, use the storage-safe initializer:

```bash
dev_infra/lxc-omarchy-initialize.sh
source workspace/etc/kolla/admin-openrc.sh
export OMARCHY_OPENSTACK_BIN=workspace/kolla-venv/bin/openstack
make openstack-omarchy-image
```

The regular `dev_infra/lxc-initialize.sh` remains available for the dedicated
120-GiB ZFS Dev Infra layout. The Omarchy initializer uses a thin `dir` pool
and `10.227.42.0/24` so it does not collide with a host on `10.227.41.0/24`.

The builder resolves the current ISO URL from `https://omarchy.org`, verifies
its adjacent `.sha256` file, and publishes the image as `omarchy-latest`.
Nested KVM is required; set `OMARCHY_ALLOW_TCG=1` only when a slow software
emulation fallback is acceptable. Useful overrides include:

```bash
OMARCHY_IMAGE_NAME=omarchy-latest \
  OMARCHY_IMAGE_VISIBILITY=private \
  OMARCHY_DISK_SIZE=64G \
  make openstack-omarchy-image
```

The nested disk must be at least 32G for Omarchy.

The default LXC network is `lxdbr0`; override it with
`OMARCHY_LXC_NETWORK` when using a different managed LXD network. The builder
uses the official `ubuntu:24.04` LXD VM image by default; override it with
`OMARCHY_LXC_IMAGE_SOURCE` for a local or mirrored image.

Use `make openstack-omarchy-image OMARCHY_ARGS=--no-upload` to retain a local
artifact for inspection. Set `OMARCHY_KEEP_ARTIFACTS=1` to preserve the build
directory during an uploaded build, or use `--keep-builder` to retain the
temporary LXC VM.

---

## Inventory and variables

The Makefile uses these variables:

- `ENV` (default: `hetzner-vagrant-dev01`): selects inventory directory under `ansible/inventory/<ENV>`.
- `ARGS`: extra flags passed through to some `ansible-playbook` commands.
- `TAGS`: tags used by `kollaansible-*tag*` targets.
- Ansible vault password: Ansible targets always use `~/.ansible_vault`. Make exits with an error if the file does not exist.

Available inventories in-tree:

- `ansible/inventory/aio`
- `ansible/inventory/vagrant-dual-vm`

Examples:

```bash
# Show active ENV value
make print-ENV

# Use AIO inventory for a full deployment
make all-up ENV=aio

# Pass extra ansible options
make harden ENV=aio ARGS='--limit control01 -v'

# Ansible targets use ~/.ansible_vault as their vault password file
install -m 600 /path/to/vault-password ~/.ansible_vault
make harden ENV=aio
```

---

## Quick start flows

### AIO inventory ("all-up")

If you want the full end-to-end deployment for the AIO inventory:

```bash
make all-up ENV=aio
```

This runs, in order:

1. `infra-up` (host/network/storage prerequisites)
2. `kollaansible-up` (images, configure, bootstrap, deploy, LMA)
3. `postdeploy-up` (post-deploy + OpenStack resources/services)

### Dev environment with Vagrant

```bash
make dev-up
```

This brings up Vagrant nodes and then executes `all-up` using the default `ENV`.

### Custom inventory

```bash
cp -r ansible/inventory/aio ansible/inventory/<env_name>
$EDITOR ansible/inventory/<env_name>/*
make all-up ENV=<env_name>
```

### Kata-backed Zun containers

The supplied inventories enable Kata Containers 3.31.0 for Zun. Kata runs
each application container in a lightweight VM, while Kolla control-plane
containers continue to use Docker's default `runc` runtime.

Before deployment, every node in `deployment_nodes` must provide `/dev/kvm`.
Enable CPU virtualization in firmware on bare metal. For virtual deployment
nodes, enable nested virtualization on the outer hypervisor; the included
Terraform and Vagrant libvirt definitions use host CPU passthrough. Kata is
not supported when a deployment node is itself an ordinary LXC or Docker
container.

For a custom inventory, set `openstack_zun_kata_enabled: true` to enable Zun
and copy the pinned `kata_version`, `kata_architectures`, and `kata_checksums`
values from one of the supplied inventories. The deployment then performs
these steps in order:

1. `ansible/docker.yml` installs Docker without exposing its remote API and
   removes any legacy unauthenticated listener override.
2. `ansible/devices.yml` installs and validates Kata, creates the private
   Docker PKI, and enables a mutually authenticated Docker listener on each
   node's OpenStack management address at port 2376.
3. Kolla image preparation patches Zun's interactive-exec proxy to use those
   TLS credentials.
4. `scripts/kolla-ansible/configure.sh` selects Kata for Zun, mounts the
   client credentials, and prevents API callers (including administrators)
   from overriding the runtime.

The CA and signing key remain on the deployment controller under
`/etc/yggdrasil/zun-docker-pki`. Server certificates are unique per node;
leaf certificates are renewed when fewer than 30 days remain. The Docker API
is no longer available on unauthenticated port 2375.

After host preparation, useful checks on each deployment node are:

```bash
/opt/kata/bin/kata-runtime check
docker info --format '{{json .Runtimes}}'
docker run --rm --runtime kata busybox true
ss -ltn '( sport = :2375 or sport = :2376 )'
```

Also create a Zun smoke container, confirm its Docker
`HostConfig.Runtime` is `kata`, test Kuryr networking, and open an interactive
exec session. Existing Zun containers retain their original runtime: pause
new container creation during rollout and recreate existing workloads after
the hosts and Zun services have been reconfigured.

### Build your own inventory and deploy your own private cloud (step-by-step)

Use this flow if you want to deploy on your own hardware or VMs instead of the bundled examples.

1. **Prepare machines and access**
   - Provision hosts running a supported Linux distribution (Ubuntu is assumed by this repo).
   - Ensure passwordless SSH from your deployment controller to all target hosts.
   - Ensure hostnames resolve from the deployment controller (`/etc/hosts` or DNS).
   - Confirm each target host has the network interfaces you plan to use for:
     - primary connectivity,
     - OpenStack management VLAN,
     - Ceph public/cluster VLANs,
     - provider/external network.

2. **Create a new inventory**

   ```bash
   export ENV=my-private-cloud
   cp -r ansible/inventory/vagrant-dual-vm ansible/inventory/${ENV}
   ```

3. **Define hosts and groups in `hosts.yml`**
   - Edit `ansible/inventory/${ENV}/hosts.yml`.
   - In `all.hosts`, add your deployment controller and all cloud nodes.
   - Set per-host fields:
     - `ansible_host` (reachable IP or DNS name),
     - `inventory_index` (unique integer per deployment node),
     - `ansible_user` if your remote user is not default.
   - Keep group membership accurate:
     - `deployment_controller` should contain your control host.
     - `deployment_nodes` should contain all cloud nodes (compute/storage/control nodes used by playbooks).

4. **Set cloud networking variables**
   In `all.vars`, adapt these values to your network plan:
   - `network_primary_interface` (e.g. `bond0` or `eth0`),
   - `network_provider_gateway_interface`,
   - `network_netplan_overrides_file` VLAN IDs and subnet CIDRs,
   - `network_additional_iptable_rules` (default: `[]`), a list of complete
     iptables rules to apply to `INPUT` before its default `DROP` policy,
   - `openstack_network_interface`,
   - `openstack_neutron_external_interface`,
   - `openstack_kolla_internal_vip_address`,
   - `openstack_public_network` (`cidr`, `gateway_ip`, allocation range),
   - Octavia/amphora network values (`openstack_amphora_*`).

5. **Set storage/Ceph variables**
   In `all.vars`, adapt:
   - `storage_create_loop_devices` (set to `false` on real disks),
   - `storage_ceph_osd_devices` (real block devices for OSDs),
   - `storage_ceph_default_pool_size` and `storage_ceph_default_min_pool_size` (for production, use replica values matching your failure domains).

6. **Set OpenStack release and service values**
   In `all.vars`, confirm:
   - `openstack_release`,
   - `openstack_network_guard_enabled` (default: `false`), which enables the
     opt-in Neutron packet-logging signal used by the network-guard detector.
     The flag is safe to toggle on a later Kolla reconfigure; setting it back
     to `false` disables packet logging again.
   - DNS forwarders (`openstack_designate_forwarders_*`),
   - `openstack_ceph_rgw_hosts` values,
   - the RadosGW Cinder backup settings (`openstack_cinder_backup_s3_*`);
     keep `openstack_cinder_backup_s3_secret_key` in the encrypted
     `group_vars/all/secrets.yaml`,
   - any environment-specific quotas and worker counts.
   - Nova utilization-aware scheduling is enabled by default with
     `cpu.virt_driver` and `cpu.percent=-1.0`. Override these with
     `openstack_nova_compute_monitors` and
     `openstack_nova_metrics_weight_setting` when needed.
   - `openstack_zun_host_shared_with_nova` defaults to `true`, so Zun and
     Nova use the same Placement provider on shared compute hosts. In this
     mode, Zun preserves the Nova/Placement allocation ratios; the
     `openstack_zun_*_allocation_ratio` values apply when Zun uses its own
     provider.

For example, an environment can allow a private service port with:

```yaml
network_additional_iptable_rules:
  - "-A INPUT -s 10.20.0.0/16 -p tcp --dport 9443 -j ACCEPT"
```

Rules are applied in the order listed, after the built-in hardening rules and
before the default `INPUT DROP` policy.

To enable the signal for a deployment, pass the flag during Kolla
configuration and reconfigure Neutron:

```bash
make kollaansible-prepare ENV=aio ARGS='-e openstack_network_guard_enabled=true'
scripts/kolla-ansible/kolla-ansible.sh reconfigure -t neutron
```

Omit the extra variable, or set it to `false`, to keep packet logging disabled.

Kolla-specific settings that are not exposed as dedicated Yggdrasil
variables can be supplied through `kolla_globals`. Values in this mapping
are written to `workspace/etc/kolla/globals.d/99-yggdrasil-ansible.yml`
after the generated defaults, so they override those defaults:

```yaml
kolla_globals:
  enable_ironic: true
  nova_compute_virt_type: qemu
  docker_custom_config:
    live-restore: true
```

Per-host Kolla service configuration can be supplied through
`kolla_custom_configs`. The map is organized as service, deployment-node
hostname, filename, and literal file content. Files are rendered using
Kolla's native host-specific layout:

```yaml
kolla_custom_configs:
  nova:
    hyper01:
      nova.conf: |
        [DEFAULT]
        cpu_allocation_ratio = 8.0
```

The example creates
`workspace/etc/kolla/config/nova/hyper01/nova.conf`. Service names may
contain nested path components such as `cinder/cinder-volume`; hostnames
and filenames must be single safe path components. Inventory-generated
files are tracked and removed when they are deleted from
`kolla_custom_configs`.

The AIO inventory overrides MariaDB's InnoDB redo-log file size to 1024 MiB
and binary-log retention to one day. The Kolla defaults remain 2048 MiB and
14 days for inventories that do not provide these overrides.

7. **Validate inventory before deployment**

   ```bash
   make print-ENV ENV=${ENV}
   make init ENV=${ENV}
   make ping-nodes ENV=${ENV}
   make print-ansible-vars ENV=${ENV}
   ```

8. **Deploy infra and private cloud in phases**
   Run phased deployment first (recommended for first run):

   ```bash
   make infra-up ENV=${ENV}
   make kollaansible-up ENV=${ENV}
   make postdeploy-up ENV=${ENV}
   ```

   Or run full orchestration in one command:

   ```bash
   make all-up ENV=${ENV}
   ```

9. **Verify cluster and API availability**
   - Source OpenStack credentials generated by Kolla post-deploy (`/etc/kolla/admin-openrc.sh` on the controller).
   - Verify API:

   ```bash
   source /etc/kolla/admin-openrc.sh
   openstack endpoint list
   openstack compute service list
   openstack network agent list
   openstack volume service list
   ```

   To inventory the resources visible to one project, run the repository CLI
   after sourcing the same credentials and client virtual environment:

   ```bash
   source workspace/kolla-venv/bin/activate
   scripts/openstack/list-project-resources.py --project admin
   scripts/openstack/list-project-resources.py --project admin --format json
   scripts/openstack/list-project-resources.py --project admin --hide-errors
   scripts/openstack/list-project-resources.py --project admin --strict
   # equivalent Make target:
   make openstack-project-resources PROJECT=admin
   ```

   To delete a project resource inventory, save the strict JSON output and
   review the ordered dry run first:

   ```bash
   scripts/openstack/list-project-resources.py --project demo --format json --strict > /tmp/demo-resources.json
   scripts/openstack/delete-project-resources.py /tmp/demo-resources.json
   scripts/openstack/delete-project-resources.py /tmp/demo-resources.json --yes
   # equivalent Make target:
   make openstack-project-resources-delete REPORT=/tmp/demo-resources.json ARGS=--yes
   ```

   The deletion utility removes workflow triggers and executions, workflows,
   Heat stacks, Zun containers and capsules, then follows the existing
   dependency order through compute, storage, networking, and security-group
   resources. It refuses inventories with errors or unknown resource types and
   can refresh and verify the inventory with `--project --yes --verify`. A
   failed or incomplete inventory leaves the project in place for investigation;
   this is intentional, because deletion cannot be considered safe until every
   listed service has been inventoried.

   The CLI first reads the authenticated Keystone catalog through
   `openstacksdk` (the Python equivalent of `openstack endpoint list -f json`).
   It uses the core `openstack endpoint list -f json` command only as a
   fallback if the SDK cannot read the catalog. It then resolves each selected
   endpoint to an installed `openstacksdk` service proxy or legacy Python
   client and enumerates its project-scoped resources. By default, it
   continues when a client or individual resource request fails and includes
   the failure in the table or JSON `errors` field. Use `--hide-errors` to
   omit those reported errors and SDK error logs from the output, or
   `--strict` to make them nonzero. New services integrated into
   `openstacksdk` or registered as OpenStack client plugins are discovered
   without editing this script. The deployment's `panel`, `LMS`,
   `cloudformation`, and Gnocchi catalog endpoints are intentionally ignored
   because they are dashboard,
   metrics, or compatibility APIs, rather than project-resource services.

   For a Heat stack whose owner project was deleted, use the operator recovery
   CLI. It restores the original project UUID when needed, then asks Heat to
   remove the stack and its resources through the normal resource cleanup path.
   Any restored project is deliberately left in place:

   ```bash
   scripts/openstack/recover-heat-stack.sh recover STACK_UUID
   # Optional stages when investigating or retrying:
   scripts/openstack/recover-heat-stack.sh restore-only STACK_UUID
   scripts/openstack/recover-heat-stack.sh delete-only STACK_UUID
   # Explicit project removal after cleanup and a complete empty inventory:
   scripts/openstack/recover-heat-stack.sh cleanup-project PROJECT_UUID --yes
   ```

   To source the Kolla admin credentials with system scope in the current
   shell, use `source scripts/openstack/admin-openrc-system-scope.sh`. The
   helper accepts `OPENSTACK_KOLLA_WORKSPACE` and `OPENSTACK_RC` overrides.
   Project cleanup is separate and explicit. It checks a strict resource
   inventory and confirms through the Heat Engine that the project has no
   active or nested stacks; it requires `--yes` before deleting the project.
   A failed inventory or any remaining resource leaves the project untouched.

10. **Operate and maintain**
    - Reconfigure services after variable updates:
      - `make kollaansible-reconfigure ENV=${ENV}`
    - Upgrade:
      - `make all-upgrade ENV=${ENV}`
    - Destroy/decommission when needed (destructive):
      - `make clean ENV=${ENV}`

Production notes:
- The sample inventories are lab-oriented defaults. Review all IP ranges, interface names, storage device paths, and replica settings before using in production.
- Always run from a host with stable SSH connectivity to all nodes.

---

## Gnocchi metric storage

Gnocchi is configured to use the native Ceph backend for aggregate metrics.
The 2025.2 deployment also uses the Valkey Sentinel cluster for incoming
measures and coordination. The Ceph pool and dedicated `client.gnocchi`
keyring are created by `cephadm-deploy` and distributed to the deployment and
OpenStack nodes before Kolla is configured.

The AIO inventory deliberately keeps the Gnocchi pool at replica size one.
Multi-node inventories must set `ceph_gnocchi_pool_size` and
`ceph_gnocchi_pool_min_size` for their Ceph failure domains; a typical
three-node production cluster uses `3` and `2` respectively. A two-node lab
profile uses `2` and `1`.

Changing from the old file backend does not migrate existing aggregate files.
Back up the Gnocchi database and `/var/lib/gnocchi` before deployment. For
noncritical telemetry, existing history can be left behind and new measures
will populate Ceph; history that must be retained needs an explicit export and
re-ingest procedure.

---

## Disk cleanup

Use `ansible/free_disk_space.yml` for disk cleanup across a multi-node
inventory. It targets only `deployment_nodes`, processes node-local work with
`serial: 1`, and evaluates the OpenSearch cleanup once for the cluster. The
playbook itself is read-only by default, but the Make target passes the
mutation guards by default:

The older `scripts/openstack/ops/free_disk_space.sh` remains a single-host
compatibility helper and does not read Ansible inventory.

```bash
make free-disk-space ENV=my-private-cloud
```

The target applies journal rotation and vacuuming, clears the kernel ring and
traditional system logs, removes rotated host/Kolla/Docker logs, truncates live
host/Kolla/Docker logs, deletes dated `flog-*` indices older than one day,
prunes dangling images and builder cache, and cleans package caches. Kolla
rotated logs are discovered through the `kolla_logs` Docker volume.

To invoke the playbook in its read-only mode, clear the Make target's default
extra variables:

```bash
make free-disk-space ENV=my-private-cloud FREE_DISK_SPACE_ARGS=''
```

After removing enough data to bring every OpenSearch data node below
`free_disk_space_opensearch_max_disk_percent` (90% by default), recover
flood-stage blocks explicitly with:

```bash
make free-disk-space ENV=my-private-cloud FREE_DISK_SPACE_ARGS='-e free_disk_space_apply=true -e free_disk_space_confirm=true -e free_disk_space_opensearch_clear_read_only_all_indices=true -e free_disk_space_opensearch_clear_create_index_block=true'
```

The playbook reports the node disk threshold and cluster create-index setting
before it acts. The all-index and persistent cluster-setting changes stay
disabled unless their switches are supplied.

The following higher-impact operations remain separate opt-ins:

- `free_disk_space_docker_volume_prune=true` prunes anonymous volumes;
  `free_disk_space_aggressive=true` also prunes named volumes and all unused
  images.
- `free_disk_space_mariadb_binlog_cleanup=true` additionally requires
  `free_disk_space_mariadb_replication_confirmed=true`; the playbook checks
  that every Galera node is synced and the cluster has the expected size.
- `free_disk_space_discard_fluentd_retry=true` discards queued logs on each
  node and restarts Fluentd even if deletion fails.

Host-log cleanup, Kolla log cleanup, Docker JSON-log cleanup, and dated
`flog-*` retention are enabled by default by the Make target. Override their
variables to `false` when preserving those logs is required.

Store `free_disk_space_mariadb_root_password` in an encrypted vars file and
pass it with `-e @file.yml` when the controller's `/etc/kolla/passwords.yml`
is unavailable. Review the plan and inventory before enabling any destructive
option.

## LMA alerts and PagerDuty integration

Application custom-metric writing from Signup and FinOps is documented in [CUSTOM_METRICS.md](CUSTOM_METRICS.md).

Deploy full LMA bundle:

```bash
make kollaansible-lma
```

Deploy only Prometheus alert rules:

```bash
make prometheus-alerts
```

Render/apply Alertmanager PagerDuty config:

```bash
export PAGERDUTY_INTEGRATION_KEY=<pagerduty-integration-key>
export PAGERDUTY_SEVERITY_MAP='critical|error|warning|info|P3|P4|P5'
make alertmanager-pagerduty
```

Notes:

- `PAGERDUTY_INTEGRATION_KEY` enables PagerDuty notifications.
- `PAGERDUTY_SEVERITY_MAP` is used for Alertmanager route matching. The
  default includes the standard severities plus the existing `P3`, `P4`, and
  `P5` labels.
- PagerDuty severity is mapped as `P3` → `error`, `P4` → `warning`, and
  `P5` → `info`; standard `critical`, `error`, `warning`, and `info` values
  are passed through.
- Set `PAGERDUTY_SEVERITY_MAP='critical'` when only critical alerts should be
  sent to PagerDuty.

---

## Make target inventory

Below is a complete catalog of Make targets in this repo.

### Setup / infrastructure targets

- `prepare-ansible` — links `/etc/ansible` to selected in-repo inventory/config.
- `harden` — runs the host hardening playbook, idempotently installing dependencies and enabling the `security_*` systemd services.
- `docker` — configures Docker.
- `vpn` — configures VPN.
- `provider-gateway-vip` — configures provider gateway VIP.
- `rgpu-proxy-vip-failover-test` — briefly stops the RGPU VIP owner's Keepalived container, checks that the VIP and a live GPU SSH port move to a peer, then restores the owner. Requires a multi-node inventory and a ready RGPU VM.
- `devices-configure` — configures host devices.
- `checks` — runs validation checks.
- `cephadm-deploy` — deploys Ceph via cephadm playbook.

### Kolla-Ansible deployment targets

- `kollaansible-images` — prepare/pull Kolla images.
- `kollaansible-prepare-full` — full Kolla prepare/configure playbook.
- `kollaansible-prepare` — Kolla configure-only stage (`-t configure`).
- `kollaansible-create-certs` — creates Octavia certificates.
- `kollaansible-bootstrap` — runs Kolla bootstrap servers.
- `kollaansible-prechecks` — runs Kolla prechecks.
- `kollaansible-deploy` — deploys OpenStack with retry-once behavior.
- `kollaansible-upgrade` — performs Kolla upgrade.
- `kollaansible-postdeploy` — runs Kolla post-deploy tasks and adds the
  Freezer and Watcher API versions required by the installed clients to the
  generated `workspace/etc/kolla/admin-openrc.sh`.
- `kollaansible-lma` — deploys LMA playbook + reconfigures prometheus/alertmanager.
- `prometheus-alerts` — copies Prometheus rules + reconfigures Prometheus.
- `alertmanager-pagerduty` — renders Alertmanager config + reconfigures Alertmanager.

### OpenStack initialization targets

- `openstack-rgpu-guard` — builds the Nova API middleware overlay and enables
  the Nova RGPU flavor/VM guard. The flavors stay public underneath because
  project-scoped Heat needs to use them; the Nova API middleware hides them
  from tenant catalogs and blocks direct use. The guard compares the Heat
  template and nested Fedora CoreOS template against snapshots fetched from
  the internal marketplace, and requires the platform SSH key. Snapshots are
  bundled in the Nova API overlay image and retained by content hash so
  existing model stacks remain manageable after a marketplace template update.
  Tenant users, including project admins, cannot
  list or request those flavors or see/manage the Heat-owned VM; only a
  system-scoped platform admin bypasses the guard. Run after deploying the
  `yggdrasil-rgpu-reader` Heat read role, marketplace, and public Fedora CoreOS
  image. This target uses the
  `../yggdrasil_inventory/aio/ansible_inventory` inventory and the normal
  `~/.ansible_vault` password file. Optional non-secret guard denial reasons
  can be enabled for troubleshooting with
  `make openstack-rgpu-guard ARGS='-e nova_rgpu_guard_verbose=true'`. Verbose
  logging is off by default.
- `openstack-client-install` — installs OpenStack client tooling.
- `free-disk-space` — runs the guarded, multi-node disk cleanup playbook;
  node-local work is serialized and OpenSearch cleanup runs once per cluster.
- `openstack-roles` — ensures the project-scoped and service integration
  roles used by Yggdrasil exist in Keystone. Override `OPENSTACK_ROLES`
  to customize the space-separated role list. This includes the deny-only
  `locked` role used while an expired trial is awaiting upgrade; it is
  intentionally not referenced by any service policy.
- `openstack-project-resources` — lists all resources visible to `PROJECT`,
  using the Python SDKs discovered from the endpoint catalog. Pass
  `ARGS="--format json"` for machine-readable output; resource failures are
  reported while other resources continue. Pass `ARGS="--strict"` to make
  client and list failures hard errors, or `ARGS="--hide-errors"` to omit
  reported errors and SDK error logs from the output.
- `openstack-resources-init` — initializes OpenStack resources.
- `openstack-images-upload` — uploads the default cloud image set. When run with
  `ENV=aio`, this target uploads only the Ubuntu Noble image; the Magnum
  initialization also uploads the Fedora CoreOS 38 image required by its
  cluster template.
  Image modifications use a host-local lock for each NBD device. Builds on the
  same host must share `YGGDRASIL_NBD_LOCK_DIR` if it is overridden, including
  builds running in containers. A cleanup failure leaves the image artifacts
  for recovery and reports the affected device or mount. Unmount the filesystem
  before disconnecting its NBD device.
- `openstack-cinder-backup-test` — creates temporary volumes and backups to
  verify the RadosGW-backed Cinder full, incremental, restore, and
  create-from-backup workflows, then removes them.
- `openstack-freezer-test` — verifies the Keystone `backup` service and
  endpoint, the `freezer` CLI, and the Freezer v2 API.
- `openstack-senlin-test` — verifies the Senlin cluster lifecycle and VM
  scaling path. Set `SENLIN_TEST_IMAGE`, `SENLIN_TEST_FLAVOR`,
  `SENLIN_TEST_NETWORK`, and `SENLIN_TEST_KEYPAIR` for the target cloud.
- `scripts/openstack/install-freezer-agent.sh` — installs the release-pinned
  Freezer agent and scheduler into a self-managed virtual environment.
- `symlink-etc-kolla` — symlinks `workspace/etc/kolla/*` into `/etc/kolla/`.
- `openstack-octavia` — initializes Octavia resources.
- `openstack-rgw` — initializes RGW resources and configures Cinder's S3
  backup driver to use the root RadosGW endpoint at the internal VIP on the
  configured `openstack_ceph_rgw_vip_port` (`6780` in AIO). It creates a
  dedicated non-admin RGW S3 user and stores its generated
  secret only in the ignored Kolla `globals.d` configuration.
- `openstack-magnum` — initializes Magnum resources.
- `openstack-manila` — initializes Manila resources.
- `openstack-trove` — uploads the adapted MongoDB guest image and initializes Trove
  resources, including the MongoDB datastore. Set `TROVE_MONGODB_REBUILD=1` when
  refreshing the existing image after changing the injected guest adapter. This
  uploads a replacement image and removes the previous image because Glance cannot
  replace active image data in place. Set
  `TROVE_MONGODB_VERSION` to override the default MongoDB version (`8.0`). The
  injected adapter is experimental and supports standalone
  lifecycle/configuration operations plus unauthenticated MongoDB replica-set
  clusters with two or more members. Pass `topology=sharded` in
  `--extended-properties` to create a sharded cluster with config servers, one
  shard replica set, and one or more `mongos` routers; use `num_configsvr` and
  `num_mongos` to size those roles. Sharded clusters can add complete shards or
  routers with `cluster grow`, and remove complete shards or routers with
  `cluster shrink`; config-server membership remains fixed for the life of the
  cluster. Cluster configuration changes are applied with a rolling restart
  when Trove marks them restart-required. MongoDB database/user administration
  and restore snapshots are not included. Full backups use MongoDB Database
  Tools and Trove's Swift streaming/checksum pipeline. Standalone backups lock
  writes for the dump; replica-set backups include and replay the oplog.
  Sharded-cluster backups are rejected because a single member dump cannot
  provide a coordinated snapshot. Authentication is disabled, so use it only
  in an isolated test environment.
  New Trove databases and cluster members use Nova `soft-anti-affinity` by
  default, so read replicas and cluster members are spread across compute
  hosts when possible while still provisioning when host capacity is limited.
  Set `TROVE_DEFAULT_LOCALITY`
  to `anti-affinity`, `affinity`, `soft-affinity`, or `soft-anti-affinity` to
  choose another policy. This affects new databases; existing Nova placement
  is not changed.
- `openstack-trove-mongodb-image` — uploads or refreshes only the adapted MongoDB
  guest image. Use this when rebuilding the image independently of Trove setup.
- `openstack-trove-mongodb-test` — exercises the supported MongoDB matrix:
  standalone lifecycle and port reachability, configuration attach/detach,
  restart-required configuration changes, replica-set rolling updates and
  multi-member grow/shrink, and sharded config-server, shard, and query-router
  creation, rolling updates, scaling, reachability, router removal, complete
  shard removal, and invalid partial-removal guards. It uses `m1.small` by
  default; override the flavor with `TROVE_MONGODB_TEST_FLAVOR` when the
  deployment has different capacity. Use `TROVE_MONGODB_TEST_SCOPE=replica`
  or `sharding` for focused runs; the default scope is `all`.
- `openstack-remove-test-resources` — removes test resources.

### File-level backups with Freezer

Freezer is enabled by `scripts/kolla-ansible/configure.sh` and deployed as a
custom Kolla extension. The extension keeps the OpenStack 2025.2 release,
builds local `freezer-api` and `freezer-scheduler` images, and installs
Freezer 17.0.0. `kolla-ansible-freezer.patch` is applied automatically when
the Kolla-Ansible checkout is installed; it adds the API, scheduler,
inventory, load-balancer, logging, database, and password integration.

Agents are intentionally self-managed. On every host whose files need to be
protected, install the agent and provide a project-scoped credential:

```bash
sudo OPENSTACK_RELEASE=2025.2 \
  scripts/openstack/install-freezer-agent.sh

export OS_AUTH_URL=https://keystone.example/v3
export OS_PROJECT_ID=<project-id>
export OS_APPLICATION_CREDENTIAL_ID=<application-credential-id>
export OS_APPLICATION_CREDENTIAL_SECRET=<application-credential-secret>
export OS_ENDPOINT_TYPE=internal
export OS_BACKUP_API_VERSION=2

/opt/freezer-agent/bin/freezer-scheduler \
  --client-id "${OS_PROJECT_ID}_$(hostname -s)" \
  --interval 60 start
```

Create the application credential with only the roles required by the
deployment's Freezer policy, keep its secret on the agent host, and register
the resulting client ID in the Skyline **Storage → File Backups** page. The
page supports filesystem, MySQL, MongoDB, and SQL Server sources; Swift, S3,
SSH/SFTP, FTP, FTPS, and local targets; tar/rsync engines; scheduled jobs;
and a 30-day retention action by default. Database configuration files and
all source paths are read on the agent host.

For non-Swift targets, keep credentials on the agent host rather than in the
Freezer API. The wrapper accepts `FREEZER_ACCESS_KEY`, `FREEZER_SECRET_KEY`,
and `FREEZER_ENDPOINT` for S3; `FREEZER_SSH_HOST`, `FREEZER_SSH_USERNAME`,
`FREEZER_SSH_KEY` or `FREEZER_SSH_PASSWORD`, and `FREEZER_SSH_PORT` for SSH;
and corresponding `FREEZER_FTP_*` values for FTP/FTPS. These variables are
intended for a root-owned service environment file and are never sent to the
console or stored in a Freezer job.

The Kolla scheduler is client-scoped and advertises the deployment allowlist
(`local,swift,ssh,s3,ftp,ftps`, filesystem/database modes, and safe engines).
Self-managed agents may use the same backends when their local credentials
and policy permit them. Stored-byte quota and billing are measured by the
cloud's normal object-storage accounting; Freezer itself does not provide a
native quota meter.

### Messaging with Zaqar

Zaqar is enabled by `scripts/kolla-ansible/configure.sh` and installed as a
local Kolla extension. The API image is built from the OpenStack 2025.2 Zaqar
source and runs behind Kolla's HAProxy. Both the message store and management
store use the existing Kolla Valkey Sentinel cluster. Kolla's Valkey URI is
Redis-protocol compatible; the extension changes its Sentinel query key from
`sentinel` to Zaqar's required `master` key.

The normal deployment pipeline builds the image and applies the extension:

```bash
make kollaansible-images ENV=aio
make kollaansible-prepare-full ENV=aio
make kollaansible-deploy ENV=aio
make openstack-zaqar-test ENV=aio
```

The Skyline console exposes **Messaging → Queues** after a new login. It can
create and delete project-scoped queues, inspect queue statistics, publish and
claim JSON messages, purge queues, and manage HTTP/HTTPS subscriptions. The
service is registered in Keystone as type `messaging`; the endpoint is the
normal unversioned service URL and the console uses its `/v2` API.

### Bundles / orchestrated targets

- `init` — alias for `prepare-ansible`.
- `infra-up` — runs `harden docker vpn devices-configure provider-gateway-vip checks cephadm-deploy`.
- `kollaansible-up` — runs images + prepare + certs + bootstrap + prechecks + deploy + LMA.
- `postdeploy-up` — runs post-deploy, client install, extra-role setup,
  resources init, kolla symlink, and service initialization.
- `all-up` — full pipeline: `infra-up kollaansible-up postdeploy-up`.
- `all-upgrade` — alias for `kollaansible-upgrade`.
- `dev-up` — `vagrant-up` then `all-up`.
- `dev-down` — destroys Vagrant VMs.
- `openstack-services` — parallel initialization of images + OpenStack services, then image cleanup.

### Utility and lifecycle targets

- `vagrant-install` — installs local Vagrant/KVM prerequisites from `vagrant/setup.sh`.
- `vagrant-up` — starts Vagrant environment.
- `vagrant-destroy` — destroys Vagrant VMs.
- `print-%` — prints value of any make variable (e.g. `make print-ENV`).
- `ping-nodes` — pings nodes from inventory.
- `print-ansible-vars` — dumps ansible `hostvars`.
- `print-tags` — extracts Kolla site tags to `/tmp/print-tags`.
- `kollaansible-tags-deploy` — deploys selected `TAGS`.
- `kollaansible-tags-upgrade` — upgrades selected `TAGS`.
- `kollaansible-fromtag-deploy` — deploy from a starting tag onward.
- `kollaansible-fromtag-upgrade` — upgrade from a starting tag onward.
- `kollaansible-up-upgrade` — images + prepare + prechecks + upgrade + LMA.
- `kollaansible-tags-reconfigure` — reconfigure selected `TAGS`.
- `kollaansible-reconfigure` — full Kolla reconfigure.
- `kollaansible-destroy` — destroys Kolla deployment (dangerous).
- `kollaansible-purge` — destroy then remove `workspace`.
- `cephadm-destroy` — destroys Ceph deployment (`-t destroy`).
- `devices-destroy` — destroys device configuration (`-t destroy`).
- `openstack-resources-destroy` — destroys initialized OpenStack resources.
- `clean` — purges Kolla, destroys Ceph and device configuration.

---

## Common command cookbook

```bash
# Full AIO deployment
make all-up ENV=aio

# Prepare only infrastructure
make infra-up ENV=aio

# Check RGPU VIP forwarding after failover (multi-node inventory and live GPU required)
make prepare-ansible ENV=hetzner-dual-server
make rgpu-proxy-vip-failover-test RGPU_PROXY_VIP_FAILOVER_PROBE_PORT=22000

# Run only Kolla deploy pipeline
make kollaansible-up ENV=aio

# Reconfigure specific services
make kollaansible-tags-reconfigure ENV=aio TAGS='nova,neutron'

# Upgrade from a specific tag onward
make kollaansible-fromtag-upgrade ENV=aio TAGS='keystone'

# Tear down OpenStack resources
make openstack-resources-destroy ENV=aio
```

---

## Safety notes

- Many targets require root privileges and direct access to deployment hosts.
- Destructive targets: `kollaansible-destroy`, `kollaansible-purge`, `cephadm-destroy`, `devices-destroy`, `clean`, `openstack-resources-destroy`.
- Review inventory and variables (`make print-ENV`, `make print-ansible-vars`) before running deployment commands.
