#!/bin/bash

mongodb_backup_source_revision() {
  printf '%s\n' "${TROVE_MONGODB_BACKUP_SOURCE_REV:-1cb061cbc3a2eccb50beb8c524f94afa65fcbf65}"
}

mongodb_tools_version() {
  printf '%s\n' "${TROVE_MONGODB_TOOLS_VERSION:-100.20.1}"
}

mongodb_tools_sha256() {
  printf '%s\n' "${TROVE_MONGODB_TOOLS_SHA256:-20f43dcaa37f5a4841ac5a91da685a488a5ebbd81113c018e25a6b544cc350ea}"
}

build_trove_mongodb_image() (
  set -euo pipefail
  local source_dir="$1" image_url="$2" image_name="$3"
  local mongodb_image="$4" commands="$5" force_rebuild="${6:-}"
  local backup_revision tools_version tools_sha256 backup_image
  local payload backup_source tools_archive tools_url

  backup_revision=$(mongodb_backup_source_revision)
  tools_version=$(mongodb_tools_version)
  tools_sha256=$(mongodb_tools_sha256)
  if [[ ! "$backup_revision" =~ ^[a-f0-9]{40}$ ]] ||
     [[ ! "$tools_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
     [[ ! "$tools_sha256" =~ ^[a-f0-9]{64}$ ]]; then
    echo "Invalid MongoDB backup source or Database Tools pin" >&2
    return 2
  fi

  if openstack image show "$image_name" >/dev/null 2>&1 &&
     [[ -z "$force_rebuild" ]]; then
    echo "MongoDB guest image $image_name already exists"
    return 0
  fi

  payload=$(mktemp -d ./trove-mongodb-payload-XXXXXX)
  backup_source=$(mktemp -d ./trove-mongodb-backup-XXXXXX)
  trap 'rm -rf -- "$payload" "$backup_source"' EXIT
  cp "$source_dir/manager.py" "$source_dir/service.py" \
    "$source_dir/swift_backup.py" "$payload/"

  # Trove guests may not have access to Docker Hub. Bundle the exact MongoDB
  # image pulled during this build and tag it with the configured guest ref.
  docker pull "$mongodb_image"
  docker image inspect --format '{{.Id}}' "$mongodb_image" \
    > "$payload/mongodb-container-id"
  docker save "$mongodb_image" | gzip -1 > \
    "$payload/mongodb-container.tar.gz"

  git -C "$backup_source" init -q
  git -C "$backup_source" fetch -q --depth=1 \
    https://opendev.org/openstack/trove.git "$backup_revision"
  git -C "$backup_source" checkout -q FETCH_HEAD -- backup
  patch -d "$backup_source/backup" -p1 < "$source_dir/backup-main.patch"
  grep -q '^RUN ./install.sh ' "$backup_source/backup/Dockerfile"
  sed -i "/^RUN \.\/install.sh /a\\RUN sed -i 's|security.ubuntu.com|archive.ubuntu.com|g' /etc/apt/sources.list.d/ubuntu.sources" \
    "$backup_source/backup/Dockerfile"
  mkdir -p "$backup_source/backup/drivers"
  cp "$source_dir/mongodb_backup.py" \
    "$backup_source/backup/drivers/mongodb.py"

  tools_archive="mongodb-database-tools-ubuntu2404-x86_64-${tools_version}.tgz"
  tools_url="https://fastdl.mongodb.org/tools/db/${tools_archive}"
  curl -fsSL "$tools_url" -o "$backup_source/backup/$tools_archive"
  echo "$tools_sha256  $backup_source/backup/$tools_archive" | sha256sum -c -
  cat >> "$backup_source/backup/Dockerfile" <<DOCKERFILE
COPY $tools_archive /tmp/$tools_archive
RUN tar -xzf /tmp/$tools_archive --strip-components=2 -C /usr/local/bin \\
      mongodb-database-tools-ubuntu2404-x86_64-${tools_version}/bin/mongodump \\
      mongodb-database-tools-ubuntu2404-x86_64-${tools_version}/bin/mongorestore \\
    && rm -f /tmp/$tools_archive \\
    && mongodump --version \\
    && mongorestore --version
DOCKERFILE

  backup_image="yggdrasil/trove-db-backup-mongodb:${tools_version}-${backup_revision:0:12}"
  docker build --network host \
    --build-arg DATASTORE=postgresql --build-arg DATASTORE_VERSION=17 \
    -t "$backup_image" "$backup_source/backup"
  printf '%s\n' "$backup_image" > "$payload/mongodb-backup-container-ref"
  docker save "$backup_image" | gzip -1 > \
    "$payload/mongodb-backup-container.tar.gz"
  chmod 0755 "$payload"
  chmod 0644 "$payload"/*

  create_openstack_linux_image "$image_url" "$image_name" "$commands" \
    "--private --property hw_rng_model=virtio --property hw_qemu_guest_agent=yes --property trove_mongodb_injected=true --tag trove --tag mongodb" \
    "" "" "$payload" \
    "/opt/guest-agent-venv/lib/python3.12/site-packages/trove/guestagent/datastore/experimental/mongodb" \
    "$force_rebuild"
)
