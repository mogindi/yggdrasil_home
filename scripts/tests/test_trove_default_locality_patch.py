import importlib.util
import tempfile
import unittest
from pathlib import Path


PATCH_PATH = Path(__file__).resolve().parents[1] / 'kolla-ansible' / \
    'patch-trove-default-locality.py'
SPEC = importlib.util.spec_from_file_location(
    'patch_trove_default_locality', PATCH_PATH)
PATCH_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH_MODULE)


class TroveDefaultLocalityPatchTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.site_packages = Path(self.temp_dir.name)
        config = self.site_packages / 'trove' / 'common' / 'cfg.py'
        service = self.site_packages / 'trove' / 'instance' / 'service.py'
        cluster_service = (self.site_packages / 'trove' / 'cluster' /
                           'service.py')
        config.parent.mkdir(parents=True)
        service.parent.mkdir(parents=True)
        cluster_service.parent.mkdir(parents=True)
        config.write_text('common_opts = [\n    cfg.IPOpt(\'bind_host\'),\n]\n')
        service.write_text(
            "        locality = body['instance'].get('locality')\n")
        cluster_service.write_text(
            "        locality = body['cluster'].get('locality')\n"
            "        if locality:\n"
            "            locality_domain = ['affinity', 'anti-affinity']\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_patch_registers_locality_and_defaults_primary_creates(self):
        self.assertTrue(PATCH_MODULE.patch(self.site_packages))

        config = (self.site_packages / 'trove' / 'common' / 'cfg.py').read_text()
        service = (self.site_packages / 'trove' / 'instance' /
                   'service.py').read_text()
        cluster_service = (self.site_packages / 'trove' / 'cluster' /
                           'service.py').read_text()
        self.assertIn("'default_locality'", config)
        self.assertIn("if not slave_of_id and locality is None:", service)
        self.assertIn('locality = CONF.default_locality', service)
        self.assertIn('if locality is None:', cluster_service)
        self.assertIn("'soft-anti-affinity'", cluster_service)

    def test_patch_is_idempotent(self):
        self.assertTrue(PATCH_MODULE.patch(self.site_packages))
        self.assertFalse(PATCH_MODULE.patch(self.site_packages))

    def test_patch_fails_when_upstream_anchor_changes(self):
        service = (self.site_packages / 'trove' / 'instance' /
                   'service.py')
        service.write_text('changed upstream source\n')
        with self.assertRaises(RuntimeError):
            PATCH_MODULE.patch(self.site_packages)


if __name__ == '__main__':
    unittest.main()
