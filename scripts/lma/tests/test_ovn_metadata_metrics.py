import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


METRICS = Path(__file__).resolve().parents[1] / "custom_metrics"


class CustomMetricsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.output = root / "metrics"
        self.output.mkdir()
        docker = root / "docker"
        docker.write_text(
            "#!/bin/bash\n"
            'case "$1" in\n'
            '  exec) [[ ${FAKE_DOCKER_OK:-0} == 1 ]] ;;\n'
            '  ps) printf "%s\\n" "good,Up 2 minutes (healthy)" '
            '"bad,Up 2 minutes (unhealthy)" "starting,Up 2 minutes (health: starting)" '
            '"plain,Up 2 minutes" "stopped,Exited (1) 2 minutes ago" ;;\n'
            '  *) exit 1 ;;\n'
            "esac\n"
        )
        docker.chmod(0o755)
        self.env = dict(
            os.environ,
            PATH=f"{root}:{os.environ['PATH']}",
            CUSTOM_METRICS_DIR=str(self.output),
        )

    def run_metric(self, script, **env):
        subprocess.run(
            ["bash", str(METRICS / script)], env=dict(self.env, **env), check=True
        )

    def test_socket_check_reports_success_and_failure(self):
        for expected in (1, 0):
            with self.subTest(expected=expected):
                before = int(time.time())
                self.run_metric("ovn_metadata.sh", FAKE_DOCKER_OK=str(expected))
                data = json.loads((self.output / "ovn_metadata.json").read_text())
                self.assertEqual(data["ovn_metadata_docker_socket_ok"], expected)
                self.assertLessEqual(before, data["ovn_metadata_check_timestamp_seconds"])
                self.assertLessEqual(data["ovn_metadata_check_timestamp_seconds"], int(time.time()))

    def test_docker_health_states(self):
        self.run_metric("docker.sh")
        data = json.loads((self.output / "docker_containers_status.json").read_text())
        self.assertEqual(data, {
            "docker_container_good_healthy": 1,
            "docker_container_bad_healthy": 0,
            "docker_container_starting_healthy": 0.5,
            "docker_container_plain_healthy": 1,
            "docker_container_stopped_healthy": 0,
        })


if __name__ == "__main__":
    unittest.main()
