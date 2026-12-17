import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
previous_prometheus = sys.modules.get("prometheus_client")
fake_prometheus = types.ModuleType("prometheus_client")


class FakeGauge:
    def __init__(self, name, description):
        self.name = name
        self.description = description
        self.value = None

    def set(self, value):
        self.value = value


fake_prometheus.Gauge = FakeGauge
fake_prometheus.start_http_server = lambda port: None
sys.modules["prometheus_client"] = fake_prometheus
import collector
if previous_prometheus is None:
    del sys.modules["prometheus_client"]
else:
    sys.modules["prometheus_client"] = previous_prometheus


class CollectorMetricsTest(unittest.TestCase):
    def setUp(self):
        collector.metric_list.clear()
        collector.metric_object_list.clear()

    def test_reads_numeric_json_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "signup.json"
            path.write_text(json.dumps({"test_custom_metric": 3}), encoding="utf-8")

            collector.parse_metrics(str(path))

            index = collector.metric_list.index("test_custom_metric")
            self.assertEqual(collector.metric_object_list[index].value, 3)

    def test_ignores_temporary_files_and_skips_malformed_json(self):
        with tempfile.TemporaryDirectory() as directory:
            temporary_path = Path(directory) / ".signup.tmp"
            temporary_path.write_text("{", encoding="utf-8")
            malformed_path = Path(directory) / "broken.json"
            malformed_path.write_text("{", encoding="utf-8")

            collector.parse_metrics(str(temporary_path))
            with patch("builtins.print") as print_message:
                collector.parse_metrics(str(malformed_path))

            self.assertEqual(collector.metric_list, [])
            print_message.assert_called_once()


if __name__ == "__main__":
    unittest.main()
