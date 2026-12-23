# Heat adaptive workers

The inventory flag `openstack_heat_adaptive_workers_enabled` selects two
optional Kolla image overlays. It defaults to `false`. The overlays currently
support Kolla 2025.2 on Ubuntu Noble with the uWSGI Heat API provider.

The API overlay enables uWSGI cheaper mode. It starts with one process,
scales up to `openstack_heat_adaptive_api_max_workers` (default 4), and
retires idle processes. The engine overlay applies `heat-adaptive-rpc.patch`
to the installed Heat package. It uses futurist's dynamic native thread pool
for each Heat RPC server and periodically retires idle threads. The existing
Heat `executor_thread_pool_size` setting supplies the per-server maximum
(default 64). Engine processes remain controlled by `heat_engine_workers`.
Heat stack execution threads have their own lifecycle.

## Deployment

Set these values in the deployment inventory.

```yaml
openstack_heat_adaptive_workers_enabled: true
openstack_heat_adaptive_api_max_workers: 4
```

From `yggdrasil_home`, build the overlays on every deployment node and
regenerate the Kolla configuration before reconfiguring Heat.

```bash
make kollaansible-heat-adaptive-images INVENTORY=../yggdrasil_inventory/aio/ansible_inventory
make kollaansible-prepare ARGS="-i ../yggdrasil_inventory/aio/ansible_inventory"
scripts/kolla-ansible/kolla-ansible.sh reconfigure -t heat
```

The standard `kollaansible-images` target also builds the overlays when the
flag is enabled. By default each node builds and retains local images under
`localhost/yggdrasil`. Set `openstack_heat_adaptive_base_image_prefix` to
change the upstream image registry. To use a shared registry, set
`openstack_heat_adaptive_image_prefix` to its repository prefix and set
`openstack_heat_adaptive_push_images: true` to publish the built images from
the first deployment node. Authenticate Docker to the registry before
building. Registry publication also supports explicit Kolla pull operations.

Tune the engine maximum using the standard Heat configuration override for
`[DEFAULT] executor_thread_pool_size`. The maximum applies separately to
each RPC server in each engine process. Read-only stack listing and showing
normally call the engine over RPC, so both overlays can affect polling.

To disable scaling, set the flag to `false`, regenerate Kolla configuration
and reconfigure Heat. Existing overlay images can remain on the nodes.

## Maintenance and tests

The engine patch is applied with zero fuzz during the image build. Recheck
the patch and the oslo.messaging server integration when changing Heat,
oslo.messaging, or futurist versions. The adapter uses oslo.messaging's
private `_executor_cls` hook. Bump the overlay tag in
`ansible/vars/heat_adaptive_workers.yml` when changing the patch for a release.

The tests in `tests/heat_adaptive_workers` cover Kolla selection, RPC
round trips and pool growth and retirement. The uWSGI test runs in the API
overlay. The console's `e2e-heat-adaptive-workers` target creates a disposable
project and runs Cypress against isolated Heat services, a temporary database
and RabbitMQ vhost. The live test requires the built images, Docker access to
the AIO database and broker, the Kolla password file, and the workspace
Console and Keystone URLs. A test-only delay models slow stack reads so the
live workload reliably overlaps in the engine. The temporary stack, containers,
database, vhost, and project are removed after the test.
