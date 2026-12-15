"""Comprobaciones del enlace cifrado con dos clientes locales y video sintético."""
from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import numpy as np
import requests

from visor_camaras.enlace_pc import LinkClient, PATH, cipher, new_key, parse_address
from visor_camaras.puente_android import AndroidBridge


class SecondaryTests(unittest.TestCase):
    def setUp(self):
        self.key = new_key()
        self.server = AndroidBridge(lambda: {}, "synthetic-android", 0, bind_address="127.0.0.1")
        address = self.server.start()
        self.assertTrue(address)
        self.address = "127.0.0.1:" + address.split(":")[1]
        self.primary = self.server.shared
        self.primary.configure(self.key)
        self.a = self.client()
        self.b = self.client()
        self.frame = np.full((120, 160, 3), (70, 140, 200), dtype=np.uint8)

    def client(self, key=""):
        client = LinkClient(self.address, key or self.key)
        self.addCleanup(client.close)
        return client

    def tearDown(self):
        self.server.stop()

    def test_two_concurrent_viewers_and_restart(self):
        self.assertEqual(self.a.read("arlo2")[0], "waiting")
        self.assertEqual(self.primary.requested(), {"arlo2"})
        self.primary.publish("arlo2", self.frame)
        with ThreadPoolExecutor(max_workers=2) as pool:
            both = list(pool.map(lambda viewer: viewer.read("arlo2"), [self.a, self.b]))
        self.assertEqual([status for status, _ in both], ["online", "online"])
        self.assertEqual(both[0][1].shape, self.frame.shape)
        self.assertTrue(np.array_equal(both[0][1], both[1][1]))
        self.b.close()
        self.assertEqual(self.a.read("arlo2")[0], "online")
        self.assertEqual(self.client().read("arlo2")[0], "online")
        self.primary.configure(self.key)
        self.assertEqual(self.b.read("arlo2")[0], "waiting")
        self.primary.publish("arlo2", self.frame)
        self.assertEqual(self.b.read("arlo2")[0], "online")

    def test_privacy_discards_frames(self):
        self.a.read("arlo1")
        self.primary.publish("arlo1", self.frame)
        self.server.set_privacy(True)
        self.assertEqual(self.a.read("arlo1"), ("privacy", None))
        self.assertFalse(self.primary.requested())
        self.server.set_privacy(False)
        self.assertEqual(self.a.read("arlo1"), ("waiting", None))

    def test_wrong_key_and_revocation(self):
        self.assertEqual(self.client(new_key()).read("arlo1"), ("denied", None))
        self.assertFalse(self.primary.requested())
        self.primary.configure("")
        self.assertEqual(self.a.read("arlo2"), ("denied", None))
        self.primary.configure(new_key())
        self.assertEqual(self.a.read("arlo2"), ("denied", None))

    def test_no_plaintext_video_or_credential(self):
        self.a.read("arlo2")
        self.primary.publish("arlo2", self.frame)
        received = []
        original = self.primary.response
        def record(request, privacy):
            data = original(request, privacy)
            received.append((request, data))
            return data
        with patch.object(self.primary, "response", record):
            self.assertEqual(self.a.read("arlo2")[0], "online")
        header, payload = received[0]
        self.assertNotIn(self.key, header)
        self.assertNotIn(b"\xff\xd8", payload)
        self.assertNotIn(b"rtsps://", payload)
        with patch.object(self.primary, "response", return_value=payload):
            self.assertEqual(self.b.read("arlo2"), ("denied", None))

    def test_unavailable_camera_keeps_other_camera_and_recovers(self):
        for camera in ("arlo1", "arlo2"):
            self.a.read(camera)
            self.primary.publish(camera, self.frame)
        self.primary.clear("arlo1", unavailable=True)
        self.assertEqual(self.a.read("arlo1"), ("unavailable", None))
        self.assertEqual(self.b.read("arlo2")[0], "online")
        self.assertEqual(self.primary.requested(), {"arlo1", "arlo2"})
        self.primary.publish("arlo1", self.frame)
        self.assertEqual(self.a.read("arlo1")[0], "online")

    def test_expired_frame_and_demand(self):
        self.a.read("arlo1")
        self.primary.publish("arlo1", self.frame)
        self.assertEqual(self.a.read("arlo1")[0], "online")
        self.assertEqual(self.a.read("arlo2")[0], "waiting")
        with patch("visor_camaras.enlace_pc.time.monotonic", return_value=1e15):
            self.assertEqual(self.primary.requested(), set())
        self.assertEqual(self.a.read("arlo1")[0], "waiting")

    def test_client_survives_interrupted_http_response(self):
        import queue
        import threading
        from urllib3.exceptions import ProtocolError
        from visor_camaras.segunda_pc import SecondaryViewer

        done = threading.Event()
        output = queue.Queue(maxsize=1)
        def retry(key):
            if retry.calls == 0:
                retry.calls += 1
                raise ProtocolError("lectura interrumpida")
            done.set()
            return "online", self.frame
        retry.calls = 0
        with patch.object(LinkClient, "read", side_effect=retry), patch.object(done, "wait", return_value=False):
            SecondaryViewer.receive(self.address, self.key, "arlo1", output, done)
        self.assertEqual(output.get_nowait()[0], "online")

    def test_failed_pc_link_does_not_lock_android(self):
        stale = self.client(new_key())
        for _ in range(self.server.MAX_FAILURES):
            self.assertEqual(stale.read("arlo1"), ("denied", None))
        with requests.Session() as session:
            session.trust_env = False
            resp = session.get(f"http://{self.address}/api/v1/status",
                               headers={"X-Camaras-Codigo": "synthetic-android"}, timeout=3)
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(self.server._is_locked("pc:127.0.0.1"))

    def test_link_limited_to_private_pc_and_arlo(self):
        self.assertEqual(parse_address("192.168.1.2"), "192.168.1.2:8765")
        for text in ("192.168.1.1:1", "8.8.8.8", "example.org", "127.0.0.1/test", "10.0.0.1:77777"):
            with self.assertRaises(ValueError):
                parse_address(text)
        with self.assertRaises(ValueError):
            self.a.read("generica")
        with self.assertRaises(ValueError):
            cipher("123456")
        with requests.Session() as session:
            session.trust_env = False
            resp = session.get(f"http://{self.address}{PATH}", headers={"X-Camaras-Codigo": "synthetic-android"}, timeout=3)
            self.assertEqual(resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
