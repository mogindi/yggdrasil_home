#!/bin/bash
# Keep the PostgreSQL container available even when guest networks have no
# access to a public registry. The image index digest is immutable.
postgresql_container_image() {
  printf '%s\n' "${TROVE_POSTGRESQL_CONTAINER_IMAGE:-postgres@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49}"
}

postgresql_backup_revision() {
  printf '%s\n' "${TROVE_POSTGRESQL_BACKUP_SOURCE_REV:-1cb061cbc3a2eccb50beb8c524f94afa65fcbf65}"
}

postgresql_guest_image_name() {
  local source_dir="$1" image_url="$2" fingerprint container_image backup_revision
  container_image=$(postgresql_container_image)
  backup_revision=$(postgresql_backup_revision)
  fingerprint=$({ (cd "$source_dir" && sha256sum wal.py swift_backup.py yggdrasil_manager.py); \
    sha256sum "${BASH_SOURCE[0]}" "$source_dir/../image-utils.sh" | cut -d' ' -f1; \
    printf '%s\n' "$image_url" "$container_image" "$backup_revision"; } | sha256sum | cut -c1-16)
  printf 'trove-postgresql-yggdrasil-%s\n' "$fingerprint"
}

build_trove_postgresql_image() (
  set -euo pipefail
  local source_dir="$1" image_url="$2" image_name commands container_image payload
  local backup_revision backup_source backup_image
  container_image=$(postgresql_container_image)
  backup_revision=$(postgresql_backup_revision)
  if [[ ! "$container_image" =~ ^[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}$ ]]; then
    echo "PostgreSQL container image must be pinned by digest" >&2
    return 2
  fi
  if [[ ! "$backup_revision" =~ ^[a-f0-9]{40}$ ]]; then
    echo "Trove backup source must be pinned to a Git commit" >&2
    return 2
  fi
  image_name=$(postgresql_guest_image_name "$source_dir" "$image_url")
  if openstack image show "$image_name" >/dev/null 2>&1; then
    echo "PostgreSQL guest image $image_name already exists"
    return
  fi
  payload=$(mktemp -d ./trove-postgresql-payload-XXXXXX)
  backup_source=$(mktemp -d ./trove-postgresql-backup-XXXXXX)
  trap 'rm -rf -- "$payload" "$backup_source"' EXIT
  cp "$source_dir/wal.py" "$source_dir/swift_backup.py" "$source_dir/yggdrasil_manager.py" "$payload/"
  docker pull "$container_image"
  docker image inspect --format '{{.Id}}' "$container_image" > "$payload/postgres-container-id"
  docker save "$container_image" | gzip -1 > "$payload/postgres-container.tar.gz"
  # Match the guest agent's backup protocol and make restores available on
  # guests without access to a container registry.
  git -C "$backup_source" init -q
  git -C "$backup_source" fetch -q --depth=1 https://opendev.org/openstack/trove.git "$backup_revision"
  git -C "$backup_source" checkout -q FETCH_HEAD -- backup
  # Ubuntu's security mirror can retain an index after removing a package.
  # Use the archive mirror for the final package installation in the build.
  grep -q '^RUN ./install.sh ' "$backup_source/backup/Dockerfile"
  sed -i "/^RUN .\/install.sh /a\\RUN sed -i 's|security.ubuntu.com|archive.ubuntu.com|g' /etc/apt/sources.list.d/ubuntu.sources" \
    "$backup_source/backup/Dockerfile"
  backup_image="yggdrasil/trove-db-backup-postgresql:17-${backup_revision:0:12}"
  docker build --network host --build-arg DATASTORE=postgresql --build-arg DATASTORE_VERSION=17 \
    -t "$backup_image" "$backup_source/backup"
  printf '%s\n' "$backup_image" > "$payload/postgres-backup-container-ref"
  docker save "$backup_image" | gzip -1 > "$payload/postgres-backup-container.tar.gz"
  # Image injection preserves directory permissions. The guest agent runs as
  # ubuntu and needs to traverse the PostgreSQL package directory.
  chmod 0755 "$payload"
  chmod 0644 "$payload"/*
  # Retain the collation fix applied to the standard PostgreSQL guest image.
  commands="sed -i -e '/LOG.info(f\"Creating database {database.name}\")/a\\' -e '        database.collate = \"en_US.utf8\"' /opt/guest-agent-venv/lib/python3.12/site-packages/trove/guestagent/datastore/postgres/service.py"
  create_openstack_linux_image "$image_url" "$image_name" "$commands" \
    "--private --property hw_rng_model=virtio --property yggdrasil_postgresql_recovery=1 --tag trove --tag yggdrasil-postgresql" \
    "" "" "$payload" \
    "/opt/guest-agent-venv/lib/python3.12/site-packages/trove/guestagent/datastore/postgres" ""
)
