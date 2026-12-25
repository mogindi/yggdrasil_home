#!/bin/bash

mysql_backup_revision() {
  printf '%s\n' "${TROVE_MYSQL_BACKUP_SOURCE_REV:-1cb061cbc3a2eccb50beb8c524f94afa65fcbf65}"
}

mysql_guest_image_name() {
  local source_dir="$1" image_url="$2" fingerprint backup_revision
  backup_revision=$(mysql_backup_revision)
  fingerprint=$({ (cd "$source_dir" && sha256sum swift_backup.py yggdrasil_manager.py); \
    sha256sum "${BASH_SOURCE[0]}" "$source_dir/../image-utils.sh" | cut -d' ' -f1; \
    printf '%s\n' "$image_url" "$backup_revision"; } | sha256sum | cut -c1-16)
  printf 'trove-mysql-gtid-yggdrasil-%s\n' "$fingerprint"
}

build_trove_mysql_image() (
  set -euo pipefail
  local source_dir="$1" image_url="$2" image_name payload backup_revision backup_source backup_image
  backup_revision=$(mysql_backup_revision)
  if [[ ! "$backup_revision" =~ ^[a-f0-9]{40}$ ]]; then
    echo "Trove backup source must be pinned to a Git commit" >&2
    return 2
  fi
  image_name=$(mysql_guest_image_name "$source_dir" "$image_url")
  if openstack image show "$image_name" >/dev/null 2>&1; then
    echo "MySQL guest image $image_name already exists"
    return 0
  fi
  payload=$(mktemp -d ./trove-mysql-payload-XXXXXX)
  backup_source=$(mktemp -d ./trove-mysql-backup-XXXXXX)
  trap 'rm -rf -- "$payload" "$backup_source"' EXIT
  cp "$source_dir/swift_backup.py" "$source_dir/yggdrasil_manager.py" "$payload/"
  git -C "$backup_source" init -q
  git -C "$backup_source" fetch -q --depth=1 https://opendev.org/openstack/trove.git "$backup_revision"
  git -C "$backup_source" checkout -q FETCH_HEAD -- backup
  grep -q '^RUN ./install.sh ' "$backup_source/backup/Dockerfile"
  sed -i "/^RUN .\/install.sh /a\\RUN sed -i 's|security.ubuntu.com|archive.ubuntu.com|g' /etc/apt/sources.list.d/ubuntu.sources" \
    "$backup_source/backup/Dockerfile"
  backup_image="yggdrasil/trove-db-backup-mysql:8.4-${backup_revision:0:12}"
  docker build --network host --build-arg DATASTORE=mysql --build-arg DATASTORE_VERSION=8.4 \
    -t "$backup_image" "$backup_source/backup"
  printf '%s\n' "$backup_image" > "$payload/mysql-backup-container-ref"
  docker save "$backup_image" | gzip -1 > "$payload/mysql-backup-container.tar.gz"
  chmod 0755 "$payload"
  chmod 0644 "$payload"/*
  create_openstack_linux_image "$image_url" "$image_name" "" \
    "--private --property hw_rng_model=virtio --tag trove --tag mysql --tag yggdrasil-mysql" \
    "" "" "$payload" \
    "/opt/guest-agent-venv/lib/python3.12/site-packages/trove/guestagent/datastore/mysql" ""
)
