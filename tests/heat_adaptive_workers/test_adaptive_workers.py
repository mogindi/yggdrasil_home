"""Run inside the built Heat engine image with the Kolla Python interpreter."""

import threading
import time
import unittest
from unittest import mock

from oslo_config import cfg
from oslo_messaging import server as messaging_server
import oslo_messaging

from heat.common import adaptive_rpc
from heat.common import context
from heat.common import messaging


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Condition was not reached before timeout")


class AdaptiveWorkersTest(unittest.TestCase):
    def test_pool_grows_and_shrinks_when_idle(self):
        gate = threading.Event()
        with mock.patch.object(adaptive_rpc, "MAINTENANCE_INTERVAL", 0.02):
            pool = adaptive_rpc.make_executor(max_workers=4)
            try:
                futures = [pool.submit(gate.wait) for _ in range(16)]
                wait_until(lambda: pool.num_workers == 4)
                self.assertLessEqual(pool.num_workers, 4)
                gate.set()
                for future in futures:
                    future.result(timeout=5)
                wait_until(lambda: pool.num_workers == 1)
            finally:
                gate.set()
                pool.shutdown()
            self.assertFalse(pool._maintenance_thread.is_alive())
            with self.assertRaises(RuntimeError):
                pool.submit(lambda: None)

    def test_single_thread_limit(self):
        pool = adaptive_rpc.make_executor(max_workers=1)
        try:
            self.assertEqual(42, pool.submit(lambda: 42).result(timeout=5))
            self.assertEqual(1, pool.num_workers)
        finally:
            pool.shutdown()

    def test_heat_rpc_round_trip_and_shutdown(self):
        cfg.CONF([], project="heat", default_config_files=[])
        cfg.CONF.register_opts(messaging_server._pool_opts)
        cfg.CONF.set_override("executor_thread_pool_size", 4)
        messaging.setup("fake://")
        target = oslo_messaging.Target(topic="heat-adaptive-test",
                                       server="test")

        class Endpoint:
            def echo(self, ctxt, value):
                return value

        server = messaging.get_rpc_server(target, Endpoint())
        try:
            self.assertIsInstance(server, adaptive_rpc.AdaptiveRPCServer)
            server.start()
            client = messaging.get_rpc_client(topic=target.topic,
                                              server=target.server)
            self.assertEqual("ok", client.call(context.RequestContext(),
                                                "echo", value="ok"))
        finally:
            server.stop()
            server.wait()
            messaging.cleanup()
            cfg.CONF.clear_override("executor_thread_pool_size")


if __name__ == "__main__":
    unittest.main()
