from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call

from yggdrasil_senlin_zun_profile.capsule import CapsuleProfile


class CapsuleSecurityGroupProfileTest(TestCase):
    def test_security_group_schema_validates_ids(self):
        security_groups = CapsuleProfile.properties_schema[
            CapsuleProfile.SECURITY_GROUPS
        ]

        security_groups.validate(["sg-one", "sg-two"])

    def setUp(self):
        self.profile = object.__new__(CapsuleProfile)
        self.profile.properties = {
            CapsuleProfile.TEMPLATE: {
                "kind": "capsule",
                "spec": {"containers": [{"image": "nginx"}]},
            },
            CapsuleProfile.SECURITY_GROUPS: ["sg-one", "sg-two"],
            CapsuleProfile.LOAD_BALANCER_ENABLED: True,
        }

    def test_create_applies_groups_to_each_capsule_neutron_port(self):
        session = Mock()
        response = Mock()
        response.json.return_value = {"capsule": {"uuid": "capsule-id"}}
        session.post.return_value = response
        connection = Mock()
        capsule = {
            "status": "Running",
            "addresses": {
                "network-a": [
                    {"port": "port-one"},
                    {"port": "port-two"},
                    {"port": "port-one"},
                ]
            },
        }
        self.profile._session_and_base_url = Mock(
            return_value=(session, "http://zun.example/v1/", connection)
        )
        self.profile._make_template = Mock(return_value={"kind": "capsule"})
        self.profile._wait_for_state = Mock(return_value=capsule)
        obj = SimpleNamespace(user="user", project="project", name="capsule-node")

        result = self.profile.do_create(obj)

        self.assertEqual("capsule-id", result)
        self.assertEqual(
            [
                call("port-one", security_group_ids=["sg-one", "sg-two"]),
                call("port-two", security_group_ids=["sg-one", "sg-two"]),
            ],
            connection.network.update_port.call_args_list,
        )

    def test_create_leaves_default_groups_when_none_are_selected(self):
        self.profile.properties[CapsuleProfile.SECURITY_GROUPS] = []
        connection = Mock()

        self.profile._apply_security_groups(
            connection, {"addresses": {"network-a": [{"port": "port-one"}]}}
        )

        connection.network.update_port.assert_not_called()
