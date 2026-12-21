# NBD devices and their locks belong to the host running the build. Containers
# on that host must share the lock directory if they also build images.
attach_image_nbd() {
  local image_path="$1" devices name size current device lock_dir
  lock_dir="${YGGDRASIL_NBD_LOCK_DIR:-/run/yggdrasil-image-nbd}"
  mkdir -p -m 0700 -- "$lock_dir" || return 1

  devices=$(lsblk -dn -o NAME,SIZE) || return 1
  if ! awk '$1 ~ /^nbd[0-9]+$/ {found=1} END {exit !found}' <<< "$devices"; then
    modprobe nbd max_part=8 || return 1
    devices=$(lsblk -dn -o NAME,SIZE) || return 1
  fi

  while read -r name size; do
    [[ $name =~ ^nbd[0-9]+$ && $size == 0B ]] || continue
    device="/dev/$name"
    exec {nbd_lock_fd}>> "$lock_dir/$name.lock" || return 1
    if ! flock -n "$nbd_lock_fd"; then
      exec {nbd_lock_fd}>&-
      nbd_lock_fd=""
      continue
    fi

    # Recheck after taking the lock. Other tools may also use NBD devices.
    current=$(lsblk -dn -o NAME,SIZE "$device") || current=""
    if [[ ! $current =~ ^[[:space:]]*$name[[:space:]]+0B[[:space:]]*$ ]] ||
       [[ -e "/sys/class/block/$name/pid" ]]; then
      exec {nbd_lock_fd}>&-
      nbd_lock_fd=""
      continue
    fi

    # Defer signals until ownership has been recorded. Never disconnect a
    # device when qemu-nbd reports that its attachment failed.
    defer_image_signals
    if qemu-nbd --connect="$device" "$image_path" {nbd_lock_fd}>&-; then
      nbd_device="$device"
      nbd_attached=1
    fi
    resume_image_signals
    if (( nbd_attached )); then
      return 0
    fi
    exec {nbd_lock_fd}>&-
    nbd_lock_fd=""
  done <<< "$devices"

  echo "No free NBD device could be attached to $image_path" >&2
  return 1
}

defer_image_signals() {
  trap 'pending_signal=130' INT
  trap 'pending_signal=143' TERM
  trap 'pending_signal=129' HUP
}

resume_image_signals() {
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP
  if (( pending_signal )); then
    exit "$pending_signal"
  fi
}

cleanup_image_mount() {
  local result=$? failed=0
  trap - EXIT
  trap '' INT TERM HUP
  if (( image_mounted )); then
    if umount -- "$mount_dir"; then
      image_mounted=0
    else
      echo "Unable to unmount $mount_dir. Leaving $nbd_device attached." >&2
      failed=1
    fi
  fi
  if (( nbd_attached && ! image_mounted )); then
    if qemu-nbd --disconnect "$nbd_device" {nbd_lock_fd}>&-; then
      nbd_attached=0
    else
      echo "Unable to disconnect $nbd_device" >&2
      failed=1
    fi
  fi
  if [[ -n $mount_dir ]] && (( ! image_mounted )); then
    rmdir -- "$mount_dir" || failed=1
  fi
  if [[ -n $nbd_lock_fd ]]; then
    exec {nbd_lock_fd}>&-
  fi
  # A cleanup failure requires manual recovery. Keep the build artifacts.
  if (( failed )); then
    exit 125
  fi
  exit "$result"
}

with_image_mount() (
  local image_path="$1" mount_args="$2" callback="$3"
  local nbd_device="" nbd_lock_fd="" nbd_attached=0 image_mounted=0
  local mount_dir="" pending_signal=0 devices partition
  local -a mount_options=()
  shift 3
  trap cleanup_image_mount EXIT
  resume_image_signals
  attach_image_nbd "$image_path" || return 1
  mount_dir=$(mktemp -d "${YGGDRASIL_IMAGE_MOUNT_ROOT:-/mnt}/yggdrasil-image-XXXXXX") || return 1

  # Allow the kernel to publish partition devices after connecting.
  sleep 1
  devices=$(lsblk -bnr -o PATH,TYPE,SIZE "$nbd_device") || return 1
  partition=$(awk '$2 == "part" && $3 > size {path=$1; size=$3} END {print path}' <<< "$devices")
  partition=${partition:-$nbd_device}
  read -r -a mount_options <<< "$mount_args"
  defer_image_signals
  if mount "${mount_options[@]}" -- "$partition" "$mount_dir" {nbd_lock_fd}>&-; then
    image_mounted=1
  fi
  resume_image_signals
  (( image_mounted )) || return 1
  (
    # Processes started inside the image must not keep the host lock open.
    exec {nbd_lock_fd}>&-
    "$callback" "$mount_dir" "$@"
  )
)

run_image_command() {
  local mount_dir="$1" cmd="$2"
  chroot "$mount_dir" /bin/bash -c '
    set -e
    resolver_dir=$(mktemp -d /etc/.yggdrasil-resolver.XXXXXX)
    restore_resolver() {
      local result=$?
      trap - EXIT
      if [[ -e $resolver_dir/resolv.conf || -L $resolver_dir/resolv.conf ]]; then
        mv -fT -- "$resolver_dir/resolv.conf" /etc/resolv.conf || exit 125
      fi
      rmdir -- "$resolver_dir" || exit 125
      exit "$result"
    }
    trap restore_resolver EXIT
    trap "exit 130" INT
    trap "exit 143" TERM
    trap "exit 129" HUP
    mv -T -- /etc/resolv.conf "$resolver_dir/resolv.conf"
    printf "nameserver 8.8.8.8\n" > /etc/resolv.conf
    /bin/bash -x -c "$1"
  ' -- "$cmd"
}

run_linux_cmd_in_qcow2_image() {
  local image_path="$1" cmd="$2" mount_args="${3:-}"
  [[ -n $cmd ]] || return 0
  with_image_mount "$image_path" "$mount_args" run_image_command "$cmd"
}

copy_image_files() {
  local mount_dir="$1" source_dir="$2" target_dir="$3"
  mkdir -p -- "$mount_dir/$target_dir" || return 1
  cp -a -- "$source_dir"/. "$mount_dir/$target_dir"/ || return 1
  find "$mount_dir/$target_dir" -type f -name '*.pyc' -delete || return 1
  find "$mount_dir/$target_dir" -depth -type d -name __pycache__ -delete || return 1
  sync -f "$mount_dir"
}

copy_files_to_qcow2_image() {
  local image_path="$1" source_dir="$2" target_dir="$3" mount_args="${4:-}"
  if [[ ! -d $source_dir ]]; then
    echo "Injection source directory does not exist: $source_dir" >&2
    return 1
  fi
  with_image_mount "$image_path" "$mount_args" copy_image_files "$source_dir" "$target_dir"
}

create_openstack_linux_image() (
  local image_url="$1" image_name="$2" cmd="${3:-}" extra_args="${4:-}"
  local xz_decompress="${5:-}" mount_args="${6:-}" injection_source_dir="${7:-}"
  local injection_target_dir="${8:-}" force_rebuild="${9:-}"
  local existing_image_id="" new_image_id build_dir="" result
  local -a image_options=()
  read -r -a image_options <<< "$extra_args"
  if openstack image show "$image_name" >/dev/null 2>&1; then
    existing_image_id=$(openstack image show "$image_name" -f value -c id) || return 1
  fi
  if [[ -n $existing_image_id && -z $force_rebuild ]]; then
    return 0
  fi

  cleanup_image_build() {
    result=$?
    trap - EXIT
    if [[ -n $build_dir ]]; then
      if (( result == 125 || result >= 128 )); then
        echo "Image build retained for recovery: $build_dir" >&2
      else
        rm -rf -- "$build_dir" || result=1
      fi
    fi
    exit "$result"
  }
  trap cleanup_image_build EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP
  echo "Building $image_name"
  build_dir=$(mktemp -d ./image-build-XXXXXX) || return 1
  if [[ -n $xz_decompress ]]; then
    wget -q -O "$build_dir/image.qcow2.xz" -- "$image_url" || return 1
    xz -dc -- "$build_dir/image.qcow2.xz" > "$build_dir/image.qcow2" || return 1
  else
    wget -q -O "$build_dir/image.qcow2" -- "$image_url" || return 1
  fi
  run_linux_cmd_in_qcow2_image "$build_dir/image.qcow2" "$cmd" "$mount_args" || return $?
  if [[ -n $injection_source_dir ]]; then
    copy_files_to_qcow2_image "$build_dir/image.qcow2" \
      "$injection_source_dir" "$injection_target_dir" "$mount_args" || return $?
  fi
  qemu-img convert "$build_dir/image.qcow2" "$build_dir/image.raw" || return 1
  if [[ -n $existing_image_id ]]; then
    # Upload the replacement before deleting the active image.
    new_image_id=$(openstack image create "$image_name" --file "$build_dir/image.raw" \
      --progress "${image_options[@]}" -f value -c id) || return 1
    [[ -n $new_image_id ]] || return 1
    if ! openstack image delete "$existing_image_id"; then
      echo "Unable to replace existing image $existing_image_id; deleting replacement $new_image_id" >&2
      openstack image delete "$new_image_id" || true
      return 1
    fi
  else
    openstack image create "$image_name" --file "$build_dir/image.raw" "${image_options[@]}" || return 1
  fi
)
