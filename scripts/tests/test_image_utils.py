import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


HELPER = Path(__file__).resolve().parents[1] / "openstack" / "image-utils.sh"

# Simulate host tools without touching real block devices or mounts.
TOOLS = r"""#!/usr/bin/env bash
set -eu
tool=${0##*/}
event() { printf '%s\n' "$*" >> "$FAKE_ROOT/events"; }
case "$tool" in
  lsblk)
    if [[ $1 == -dn ]]; then
      if (( $# == 4 )); then
        devices=${4##*/}
      else
        echo 'sda 0B'
        devices=$FAKE_DEVICES
      fi
      for name in $devices; do
        if [[ -d $FAKE_ROOT/$name ]]; then
          echo "$name 1G"
        else
          echo "$name 0B"
        fi
      done
    else
      name=${!#}
      echo "$name disk 1024"
      echo "${name}p1 part 100"
      echo "${name}p2 part 900"
    fi
    ;;
  qemu-nbd)
    if [[ $1 == --connect=* ]]; then
      name=${1##*/}; name=${name#*=}
      event "connect $name"
      /bin/sleep "${FAKE_CONNECT_DELAY:-0}"
      if [[ ${FAKE_FAIL_CONNECT:-} == "$name" ]]; then
        mkdir "$FAKE_ROOT/$name"
        event "external $name"
        exit 1
      fi
      mkdir "$FAKE_ROOT/$name" || exit 1
      if [[ ${FAKE_SIGNAL_CONNECT:-} == 1 ]]; then kill -TERM "$PPID"; fi
    elif [[ $1 == --disconnect && $# == 2 ]]; then
      name=${2##*/}
      event "disconnect $name"
      [[ ${FAKE_FAIL_DISCONNECT:-} != 1 ]] || exit 1
      rmdir "$FAKE_ROOT/$name"
    else
      exit 2
    fi
    ;;
  mount)
    device=${@: -2:1}; target=${@: -1}
    event "mount $device"
    [[ ${FAKE_FAIL_MOUNT:-} != 1 ]] || exit 1
    if [[ ${FAKE_SIGNAL_MOUNT:-} == 1 ]]; then kill -TERM "$PPID"; fi
    ;;
  umount)
    target=${@: -1}
    event "umount"
    [[ ${FAKE_FAIL_UMOUNT:-} != 1 ]] || exit 1
    if [[ -d $target ]]; then
      mkdir -p "$FAKE_ROOT/contents"
      cp -a "$target"/. "$FAKE_ROOT/contents"/
      find "$target" -mindepth 1 -delete
    fi
    ;;
  chroot) event chroot; exit "${FAKE_CHROOT_RESULT:-0}" ;;
  sleep|sync|modprobe) event "$tool" ;;
  openstack) event "openstack $*"; exit 1 ;;
  wget) event wget; printf image > "$3" ;;
  qemu-img) event qemu-img ;;
  *) exit 2 ;;
esac
"""


class ImageUtilsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix=".image-utils-test-", dir=Path(__file__).resolve().parent
        )
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for tool in (
            "lsblk", "qemu-nbd", "mount", "umount", "chroot", "sleep",
            "sync", "modprobe", "openstack", "wget", "qemu-img",
        ):
            executable = self.bin / tool
            executable.write_text(TOOLS)
            executable.chmod(0o755)
        (self.root / "mounts").mkdir()
        self.source = self.root / "source with spaces"
        self.source.mkdir()
        (self.source / "marker").write_text("injected")
        (self.source / "cached.pyc").write_text("discard")
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            FAKE_ROOT=str(self.root),
            FAKE_DEVICES="nbd900 nbd901",
            YGGDRASIL_NBD_LOCK_DIR=str(self.root / "locks"),
            YGGDRASIL_IMAGE_MOUNT_ROOT=str(self.root / "mounts"),
            HELPER=str(HELPER),
            SOURCE=str(self.source),
        )

    def command(self, expression, **environment):
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail; source "$HELPER"; ' + expression],
            cwd=self.root, env=dict(self.env, **environment),
            text=True, capture_output=True,
        )

    def events(self):
        path = self.root / "events"
        return path.read_text().splitlines() if path.exists() else []

    def copy(self, **environment):
        return self.command(
            'copy_files_to_qcow2_image "image with spaces.qcow2" "$SOURCE" /target',
            **environment,
        )

    def test_sourcing_has_no_host_side_effects(self):
        self.assertEqual(self.command(":").returncode, 0)
        self.assertEqual(self.events(), [])

    def test_copy_mounts_largest_partition_and_cleans_up(self):
        result = self.copy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "contents/target/marker").read_text(), "injected")
        self.assertFalse((self.root / "contents/target/cached.pyc").exists())
        self.assertEqual(list((self.root / "mounts").iterdir()), [])
        self.assertEqual(
            self.events(),
            ["connect nbd900", "sleep", "mount /dev/nbd900p2", "sync",
             "umount", "disconnect nbd900"],
        )

    def test_no_free_nbd_ignores_other_zero_size_devices(self):
        (self.root / "nbd900").mkdir()
        result = self.copy(FAKE_DEVICES="nbd900")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.events(), [])
        self.assertTrue((self.root / "nbd900").is_dir())

    def test_failed_attachment_never_disconnects_external_device(self):
        result = self.copy(FAKE_DEVICES="nbd900", FAKE_FAIL_CONNECT="nbd900")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.events(), ["connect nbd900", "external nbd900"])
        self.assertTrue((self.root / "nbd900").is_dir())

    def test_failed_attachment_can_try_another_device(self):
        result = self.copy(FAKE_FAIL_CONNECT="nbd900")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "nbd900").is_dir())
        self.assertNotIn("disconnect nbd900", self.events())
        self.assertEqual(self.events()[-1], "disconnect nbd901")

    def test_failed_mount_disconnects_only_owned_device(self):
        result = self.copy(FAKE_FAIL_MOUNT="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("umount", self.events())
        self.assertEqual(self.events()[-1], "disconnect nbd900")
        self.assertEqual(list((self.root / "mounts").iterdir()), [])

    def test_command_failure_is_preserved_and_mount_is_cleaned(self):
        result = self.command(
            'run_linux_cmd_in_qcow2_image image.qcow2 "false"',
            FAKE_CHROOT_RESULT="42",
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual(self.events()[-3:], ["chroot", "umount", "disconnect nbd900"])

    def test_unmount_failure_leaves_device_attached(self):
        result = self.copy(FAKE_FAIL_UMOUNT="1")
        self.assertEqual(result.returncode, 125)
        self.assertNotIn("disconnect nbd900", self.events())
        self.assertTrue((self.root / "nbd900").is_dir())
        self.assertEqual(len(list((self.root / "mounts").iterdir())), 1)

    def test_disconnect_failure_is_reported(self):
        result = self.copy(FAKE_FAIL_DISCONNECT="1")
        self.assertEqual(result.returncode, 125)
        self.assertTrue((self.root / "nbd900").is_dir())
        self.assertEqual(self.events()[-1], "disconnect nbd900")

    def test_signal_during_attachment_or_mount_cleans_up_owned_resources(self):
        for signal in ("FAKE_SIGNAL_CONNECT", "FAKE_SIGNAL_MOUNT"):
            with self.subTest(signal=signal):
                result = self.copy(**{signal: "1"})
                self.assertEqual(result.returncode, 143, result.stderr)
                self.assertFalse((self.root / "nbd900").exists())
                self.assertEqual(list((self.root / "mounts").iterdir()), [])
                self.assertEqual(self.events()[-1], "disconnect nbd900")

    def test_concurrent_builds_lock_before_connecting(self):
        first = subprocess.Popen(
            ["bash", "-c", 'source "$HELPER"; copy_files_to_qcow2_image image "$SOURCE" /target'],
            cwd=self.root, env=dict(self.env, FAKE_CONNECT_DELAY="1"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 10
            while "connect nbd900" not in self.events() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIn("connect nbd900", self.events())
            second = self.copy()
            self.assertEqual(second.returncode, 0, second.stderr)
            _, stderr = first.communicate(timeout=10)
            self.assertEqual(first.returncode, 0, stderr)
            self.assertIn("connect nbd901", self.events())
            self.assertEqual(self.events().count("connect nbd900"), 1)
            self.assertIn("disconnect nbd900", self.events())
            self.assertIn("disconnect nbd901", self.events())
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    def test_failed_injection_does_not_upload_or_remove_other_builds(self):
        other = self.root / "image-build-other"
        other.mkdir()
        (other / "keep").write_text("other build")
        result = self.command(
            'create_openstack_linux_image url image "" "" "" "" "$SOURCE" /target',
            FAKE_FAIL_MOUNT="1",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(event.startswith("openstack image create") for event in self.events()))
        self.assertEqual(list(self.root.glob("image-build-*")), [other])
        self.assertEqual((other / "keep").read_text(), "other build")

    def test_cleanup_failure_retains_build_artifacts(self):
        result = self.command(
            'create_openstack_linux_image url image "" "" "" "" "$SOURCE" /target',
            FAKE_FAIL_UMOUNT="1",
        )
        self.assertEqual(result.returncode, 125, result.stderr)
        builds = list(self.root.glob("image-build-*"))
        self.assertEqual(len(builds), 1)
        self.assertTrue((builds[0] / "image.qcow2").is_file())
        self.assertNotIn("disconnect nbd900", self.events())


if __name__ == "__main__":
    unittest.main()
