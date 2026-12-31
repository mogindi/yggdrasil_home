SHELL:=/bin/bash

ENV = hetzner-vagrant-dev01
ARGS = 
TAGS = 
# The Make target is intentionally destructive by default. Set this variable
# to an empty value to invoke the playbook in its read-only mode instead.
FREE_DISK_SPACE_ARGS ?= -e free_disk_space_apply=true -e free_disk_space_confirm=true
# Keystone roles used by Yggdrasil's project-scoped policies and enabled
# service integrations. Kolla creates many of the service roles itself, but
# keeping the complete list here makes post-deploy role setup repeatable.
OPENSTACK_ROLES ?= reader data_reader data_editor data_admin migration \
	project_admin creator observer audit rating heat_stack_owner heat_stack_user \
	load-balancer_observer load-balancer_global_observer \
	load-balancer_member load-balancer_admin load-balancer_quota_admin \
	key-manager:service-admin ResellerAdmin locked
# Ansible vault password file is shared across environments.
override VAULT_PASSWORD_FILE := $(HOME)/.ansible_vault
ifeq ($(wildcard $(VAULT_PASSWORD_FILE)),)
$(error Ansible vault password file not found: $(VAULT_PASSWORD_FILE))
endif
VAULT_ARGS := --vault-password-file "$(VAULT_PASSWORD_FILE)"
SECRET_FILE ?= home-secrets.yaml

#########
# Setup #
#########

# TODO: run in ansible so it runs on all nodes
prepare-ansible:
	rm -rf /etc/ansible/
	mkdir -p /etc/ansible
	ln -sfr ansible/inventory/$(ENV) /etc/ansible/hosts
	ln -sfr ansible/ansible.cfg /etc/ansible/ansible.cfg

harden:
	ansible-playbook ansible/harden.yml $(VAULT_ARGS) $(ARGS)

docker:
	ansible-playbook ansible/docker.yml $(VAULT_ARGS) $(ARGS)

vpn: 
	ansible-playbook ansible/vpn.yml $(VAULT_ARGS) $(ARGS)

provider-gateway-vip: 
	ansible-playbook ansible/provider_gateway_vip.yml $(VAULT_ARGS) $(ARGS)

# Requires a ready RGPU VM port and a multi-node deployment inventory. The
# playbook briefly stops the current VIP owner's Keepalived container to prove
# forwarding survives the VIP moving to a peer, then restarts the owner.
RGPU_PROXY_VIP_FAILOVER_PROBE_PORT ?=
.PHONY: rgpu-proxy-vip-failover-test
rgpu-proxy-vip-failover-test:
	@test -n "$(RGPU_PROXY_VIP_FAILOVER_PROBE_PORT)" || (echo "Set RGPU_PROXY_VIP_FAILOVER_PROBE_PORT to a ready VM's reserved port (22000-22999)" >&2; exit 2)
	ansible-playbook ansible/test_rgpu_proxy_vip_failover.yml $(VAULT_ARGS) \
		-e yggdrasil_rgpu_proxy_vip_failover_probe_port=$(RGPU_PROXY_VIP_FAILOVER_PROBE_PORT) $(ARGS)

devices-configure:
	ansible-playbook ansible/devices.yml $(VAULT_ARGS) $(ARGS)

checks:
	ansible-playbook ansible/checks.yml $(VAULT_ARGS) $(ARGS)

cephadm-deploy:
	ansible-playbook ansible/cephadm.yml $(VAULT_ARGS) $(ARGS)

# kolla-ansible #

kollaansible-images:
	ansible-playbook ansible/prepare_images.yml $(VAULT_ARGS) $(ARGS)

.PHONY: kollaansible-heat-adaptive-images
kollaansible-heat-adaptive-images:
	ansible-playbook ansible/prepare_heat_adaptive_workers.yml $(if $(INVENTORY),-i "$(INVENTORY)",) $(VAULT_ARGS) $(ARGS)

.PHONY: kollaansible-zun-wsproxy-image
kollaansible-zun-wsproxy-image:
	@test -n "$(INVENTORY)" || (echo "Set INVENTORY to the deployment inventory" >&2; exit 2)
	ansible-playbook -i "$(INVENTORY)" ansible/prepare_zun_wsproxy_image.yml $(VAULT_ARGS) $(ARGS)

kollaansible-prepare-full:
	ansible-playbook ansible/kolla_ansible.yml $(VAULT_ARGS) $(ARGS)

kollaansible-prepare:
	ansible-playbook ansible/kolla_ansible.yml -t configure $(VAULT_ARGS) $(ARGS)

kollaansible-create-certs:
	scripts/kolla-ansible/kolla-ansible.sh octavia-certificates $(VAULT_ARGS)

kollaansible-bootstrap:
	scripts/kolla-ansible/kolla-ansible.sh bootstrap-servers $(VAULT_ARGS)

kollaansible-prechecks:
	scripts/kolla-ansible/kolla-ansible.sh prechecks $(VAULT_ARGS)

kollaansible-deploy:
	scripts/kolla-ansible/kolla-ansible.sh deploy $(VAULT_ARGS) $(ARGS) || scripts/kolla-ansible/kolla-ansible.sh deploy $(VAULT_ARGS) $(ARGS)

kollaansible-upgrade:
	scripts/kolla-ansible/kolla-ansible.sh upgrade $(VAULT_ARGS) $(ARGS)

kollaansible-postdeploy:
	scripts/kolla-ansible/kolla-ansible.sh post-deploy $(VAULT_ARGS)

kollaansible-lma:
	ansible-playbook ansible/lma.yml -v $(VAULT_ARGS) $(ARGS)
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -t prometheus $(VAULT_ARGS)

# Install the Octavia certificate collector and deploy its Prometheus alerts.
.PHONY: octavia-cert-monitoring
octavia-cert-monitoring:
	ansible-playbook ansible/octavia_cert_monitoring.yml $(VAULT_ARGS) $(ARGS)
	ansible-playbook ansible/lma.yml -v -t copy_rules $(VAULT_ARGS) $(ARGS)
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -t prometheus $(VAULT_ARGS)

prometheus-alerts:
	ansible-playbook ansible/lma.yml -v -t copy_rules $(VAULT_ARGS) $(ARGS)
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -t prometheus $(VAULT_ARGS)

alertmanager-pagerduty:
	ansible-playbook ansible/lma.yml -v -t pagerduty $(VAULT_ARGS) $(ARGS)
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -t prometheus $(VAULT_ARGS)

# openstack #

openstack-client-install:
	ansible-playbook ansible/client.yml $(VAULT_ARGS) $(ARGS)

free-disk-space:
	ansible-playbook ansible/free_disk_space.yml $(VAULT_ARGS) $(FREE_DISK_SPACE_ARGS) $(ARGS)

openstack-opensearch-replicas:
	ansible-playbook ansible/openstack_initialize/opensearch_replicas.yml $(VAULT_ARGS) $(ARGS)

YGGDRASIL_HOME_RUNTIME_ROOT ?= $(CURDIR)
FINOPS_REPO_ROOT ?= $(CURDIR)/../yggdrasil_finops
.PHONY: openstack-extra-volume-types
openstack-extra-volume-types:
	@test -n "$(INVENTORY)" || (echo "INVENTORY is required, for example: make openstack-extra-volume-types INVENTORY=ansible/inventory/production/ansible_inventory" >&2; exit 2)
	ansible-playbook -i "$(INVENTORY)" ansible/openstack_initialize/extra_volume_types.yml $(VAULT_ARGS) \
		-e yggdrasil_home_runtime_root="$(YGGDRASIL_HOME_RUNTIME_ROOT)" \
		-e finops_repo_root="$(FINOPS_REPO_ROOT)" $(ARGS)

.PHONY: openstack-rgpu-guard
openstack-rgpu-guard: INVENTORY ?= $(or $(YGGDRASIL_ANSIBLE_INVENTORY),$(realpath /etc/ansible/hosts))
openstack-rgpu-guard:
	@test -n "$(INVENTORY)" || (echo "INVENTORY is empty; set INVENTORY or YGGDRASIL_ANSIBLE_INVENTORY" >&2; exit 2)
	ansible-playbook -i "$(INVENTORY)" ansible/prepare_nova_api_rgpu_guard.yml $(VAULT_ARGS) -e yggdrasil_home_runtime_root="$(YGGDRASIL_HOME_RUNTIME_ROOT)" $(ARGS)
	ansible-playbook -i "$(INVENTORY)" ansible/openstack_initialize/nova_rgpu_guard.yml $(VAULT_ARGS) -e nova_rgpu_force_reconfigure=true -e yggdrasil_home_runtime_root="$(YGGDRASIL_HOME_RUNTIME_ROOT)" $(ARGS)

.PHONY: openstack-zun-wsproxy-timeout
openstack-zun-wsproxy-timeout:
	@test -n "$(INVENTORY)" || (echo "Set INVENTORY to the deployment inventory" >&2; exit 2)
	ansible-playbook -i "$(INVENTORY)" ansible/configure_zun_wsproxy_haproxy.yml $(VAULT_ARGS) $(ARGS)

.PHONY: openstack-ceph-rgw-timeout
openstack-ceph-rgw-timeout:
	@test -n "$(INVENTORY)" || (echo "Set INVENTORY to the deployment inventory" >&2; exit 2)
	ansible-playbook -i "$(INVENTORY)" ansible/configure_ceph_rgw_haproxy.yml $(VAULT_ARGS) $(ARGS)

openstack-roles: kollaansible-postdeploy openstack-client-install
	OPENSTACK_KOLLA_WORKSPACE="$(CURDIR)/workspace" \
	OPENSTACK_ROLES="$(OPENSTACK_ROLES)" \
	scripts/openstack/ensure-roles.sh

openstack-project-resources:
	@test -n "$(PROJECT)" || (echo "PROJECT is required, for example: make openstack-project-resources PROJECT=admin" >&2; exit 2)
	@if [[ -f workspace/kolla-venv/bin/activate ]]; then source workspace/kolla-venv/bin/activate; fi; scripts/openstack/list-project-resources.py --project "$(PROJECT)" $(ARGS)

openstack-project-resources-delete:
	@test -n "$(REPORT)" || (echo "REPORT is required and must be JSON output from list-project-resources.py" >&2; exit 2)
	@if [[ -f workspace/kolla-venv/bin/activate ]]; then source workspace/kolla-venv/bin/activate; fi; scripts/openstack/delete-project-resources.py "$(REPORT)" $(ARGS)

openstack-resources-init:
	ansible-playbook ansible/init_resources.yml $(VAULT_ARGS) $(ARGS)
	#scripts/openstack/init-resources.sh

openstack-images-upload:
ifeq ($(ENV),aio)
	@echo "AIO: uploading Ubuntu Noble; Magnum uploads Fedora CoreOS 38 separately."
	scripts/openstack/upload-images.sh --noble-only
else
	scripts/openstack/upload-images.sh
endif

openstack-omarchy-image:
	dev_infra/omarchy-image-builder.sh $(OMARCHY_ARGS)

symlink-etc-kolla:
	ln -sfr workspace/etc/kolla/* /etc/kolla/

openstack-octavia:
	ansible-playbook ansible/openstack_initialize/octavia.yml $(VAULT_ARGS) $(ARGS)

openstack-rgw:
	ansible-playbook ansible/openstack_initialize/rgw.yml $(VAULT_ARGS) $(ARGS)

openstack-cinder-backup-test:
	scripts/tests/cinder-backup.sh

openstack-freezer-test:
	scripts/tests/freezer.sh

openstack-zaqar-test:
	scripts/tests/zaqar.sh

openstack-senlin-test:
	scripts/tests/senlin.sh

openstack-magnum:
#	scripts/tests/magnum.sh
	ansible-playbook ansible/openstack_initialize/magnum.yml $(VAULT_ARGS) $(ARGS)

openstack-manila:
#	scripts/tests/manila.sh
	ansible-playbook ansible/openstack_initialize/manila.yml $(VAULT_ARGS) $(ARGS)

openstack-trove: openstack-trove-mongodb-image openstack-trove-postgresql-image
#	scripts/tests/trove_postgres.sh
	ansible-playbook ansible/openstack_initialize/trove.yml $(VAULT_ARGS) $(ARGS)

openstack-trove-mongodb-image:
	scripts/openstack/upload-images.sh --trove-mongodb

openstack-trove-postgresql-image:
	scripts/openstack/upload-images.sh --trove-postgresql

openstack-trove-mongodb-test:
	ansible-playbook ansible/openstack_initialize/trove_mongodb.yml $(VAULT_ARGS) $(ARGS)

openstack-remove-test-resources:
	scripts/tests/remove-all.sh


###########
# Bundles #
###########

init: prepare-ansible

infra-up: harden docker vpn devices-configure provider-gateway-vip checks 

ceph-up: cephadm-deploy 

kollaansible-up: kollaansible-images kollaansible-prepare-full kollaansible-create-certs kollaansible-bootstrap kollaansible-prechecks kollaansible-deploy kollaansible-lma

postdeploy-up: kollaansible-postdeploy openstack-client-install openstack-roles openstack-resources-init symlink-etc-kolla openstack-services openstack-opensearch-replicas

all-up: infra-up ceph-up kollaansible-up postdeploy-up

all-upgrade: kollaansible-upgrade

dev-up: vagrant-up all-up

dev-down: vagrant-destroy

openstack-services:
	ls ~/.ssh/id_rsa.pub || ssh-keygen -b 2048 -t rsa -f ~/.ssh/id_rsa -q -N ""
	$(MAKE) -j 1 -Oline openstack-images-upload openstack-octavia openstack-rgw openstack-magnum  openstack-manila openstack-trove
#	$(MAKE) openstack-remove-test-resources


########
# Util #
########

vagrant-install:
	cd vagrant && ./setup.sh

vagrant-up:
	cd vagrant && vagrant up

vagrant-destroy:
	cd vagrant && vagrant destroy -f

# print make vars. Use like this "make print-ENV" to print ENV 
print-%  : ; @echo $* = $($*)

secret-encrypt:
	export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible_vault && \
	echo -n '$(SECRET_VALUE)' | ansible-vault encrypt_string --stdin-name $(SECRET_KEY) 2>/dev/null

secret-decrypt:
	export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible_vault && \
	secret_file="/etc/ansible/hosts/group_vars/all/$(SECRET_FILE)"; \
	if [ ! -f "$$secret_file" ] && [ -f /etc/ansible/hosts/group_vars/all/secrets.yaml ]; then \
		secret_file=/etc/ansible/hosts/group_vars/all/secrets.yaml; \
	fi; \
	yq .$(SECRET_KEY) "$$secret_file" | ansible-vault decrypt 2>/dev/null; echo




# ping nodes
ping-nodes:
	scripts/ping-nodes.sh

# print ansible inventory vars
print-ansible-vars:
	ansible all $(VAULT_ARGS) -m debug -a "var=hostvars"
	
# missing tags that are used with "import_playbook" list nova
print-tags:
	@grep "^        tags:" workspace/kolla-ansible/ansible/site.yml | sed 's/        tags: //g; s/ }//g; s/,.*//g; s/\[//g' | xargs | sed 's/ /,/g' | sed 's/,ovn,ovn/,ovn,nova/' |  tee /tmp/print-tags

kollaansible-tags-deploy: kollaansible-prepare
	scripts/kolla-ansible/kolla-ansible.sh deploy -t $(TAGS) $(VAULT_ARGS)

kollaansible-tags-upgrade: kollaansible-prepare
	scripts/kolla-ansible/kolla-ansible.sh upgrade -t $(TAGS) $(VAULT_ARGS)

# Set single tag
kollaansible-fromtag-deploy: kollaansible-prepare print-tags
	all_tags=$$(cat /tmp/print-tags) && \
	remaining_tags=$$(echo $$all_tags | grep -o $(TAGS).*) && \
	scripts/kolla-ansible/kolla-ansible.sh deploy -t $$remaining_tags $(VAULT_ARGS)

kollaansible-fromtag-upgrade: kollaansible-prepare print-tags
	all_tags=$$(cat /tmp/print-tags) && \
	remaining_tags=$$(echo $$all_tags | grep -o $(TAGS).*) && \
	scripts/kolla-ansible/kolla-ansible.sh upgrade -t $$remaining_tags $(VAULT_ARGS)

kollaansible-up-upgrade: kollaansible-images kollaansible-prepare kollaansible-prechecks kollaansible-upgrade kollaansible-lma

kollaansible-tags-reconfigure: kollaansible-check-tags kollaansible-prepare
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -t $(TAGS) -v $(VAULT_ARGS)

kollaansible-check-tags:
	@test -n "$(strip $(TAGS))" || { echo "TAGS is required; use for example TAGS='nova,neutron'" >&2; exit 2; }

kollaansible-reconfigure: kollaansible-prepare
	scripts/kolla-ansible/kolla-ansible.sh reconfigure -v $(VAULT_ARGS)

kollaansible-destroy:
	scripts/kolla-ansible/kolla-ansible.sh destroy --yes-i-really-really-mean-it $(VAULT_ARGS)
	@echo -e "-----\nPLEASE REBOOT NODES\n-----"; sleep 5

kollaansible-purge: kollaansible-destroy
	@rm -rf workspace

cephadm-destroy:
	ansible-playbook ansible/cephadm.yml -t destroy $(VAULT_ARGS)

devices-destroy:
	ansible-playbook ansible/devices.yml -t destroy $(VAULT_ARGS)

openstack-resources-destroy:
	scripts/openstack/destroy-resources.sh

clean: kollaansible-purge cephadm-destroy devices-destroy
