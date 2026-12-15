"""Pruebas sin red. Se ejecuta el protocolo de PyArlo con respuestas locales."""
from __future__ import annotations

import builtins
import tempfile
import unittest
from pathlib import Path
from requests.cookies import create_cookie
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import pyaarlo
from pyaarlo.constant import (
    AUTH_FINISH_PATH, AUTH_GET_FACTORID, AUTH_GET_FACTORS, AUTH_PATH,
    AUTH_START_PAIRING, AUTH_START_PATH, AUTH_VALIDATE_PATH, SESSION_PATH,
)
from visor_camaras.autenticacion import (
    ArloTransientError, Verification, VerificationCancelled, ViewerBackend,
    ViewerConfig, normalize_code,
)
from visor_camaras.servicios import ArloSession, ensure_device_id, stored_device_id
from visor_camaras.configuracion import ArloConfig
from visor_camaras.video import VideoWorker


def access(complete=True):
    return dict(token="synthetic", userId="test", expiresIn=3600, authCompleted=complete)


class LocalService:
    """Sustituye únicamente el transporte HTTP, sin conectar a Arlo."""
    def __init__(self):
        self.headers = {}
        self.calls = []
        self.responses = {
            AUTH_PATH: (200, access(False)),
            AUTH_GET_FACTORID: (401, None),
            AUTH_GET_FACTORS: (200, {"items": [
                dict(factorType=f.upper(), factorNickname="test", factorId=f)
                for f in ("email", "sms", "push")
            ]}),
            AUTH_START_PATH: (200, dict(factorAuthCode="challenge")),
            AUTH_FINISH_PATH: (200, dict(access(), browserAuthCode="pair")),
            AUTH_VALIDATE_PATH: (200, {}),
            AUTH_START_PAIRING: (200, {}),
            SESSION_PATH: (200, {}),
        }

    def options(self, *args, **kwargs):
        pass

    def get(self, url, **kwargs):
        path = urlsplit(url).path
        self.calls.append((path, kwargs.get("json")))
        result = self.responses[path]
        if isinstance(result, list):
            result = result.pop(0)
        code, body = result
        response = Mock(status_code=code, headers={"Content-Type": "application/json"})
        response.json.return_value = {"meta": {"code": code}, "data": body}
        return response

    post = get

    def count(self, endpoint):
        return sum(path == endpoint for path, _ in self.calls)


class ArloTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.http = LocalService()
        self.status = Mock()
        self.ask = Mock(return_value=" 01 2-345 ")
        self.disconnect = Mock()
        self.user = "prueba@example.invalid"

        def create_session(backend, curve=None):
            backend._session = self.http

        transport = patch.object(ViewerBackend, "_create_session", create_session)
        transport.start()
        self.addCleanup(transport.stop)

    def connect(self, method="email", allow=True, backend="cloudscraper", renew=False):
        self.check = Verification(method, self.ask, self.status, self.disconnect, allow, renew)
        client = Mock()
        client.cfg = ViewerConfig(
            client, username=self.user, password="local", save_session=True,
            storage_dir=str(self.folder), http_backend=backend,
            verification=self.check, tfa_type=method, tfa_delay=0, tfa_retries=3,
            tfa_source="push" if method == "push" else self.check,
        )
        result = ViewerBackend(client)
        self.addCleanup(result.stop)
        return result

    def test_code(self):
        self.assertEqual(normalize_code(" 0 12-345\n"), "012345")
        for bad in ("", "12345", "ABC123", "código 234567", "1234567", "１２３４５６"):
            self.assertEqual(normalize_code(bad), "")

    def test_email_and_reopen(self):
        self.assertTrue(self.connect().is_connected, self.check.error)
        identifier = stored_device_id(self.folder, self.user)
        self.assertTrue(identifier)
        self.assertTrue(self.connect(allow=False).is_connected, self.check.error)
        self.assertEqual(identifier, stored_device_id(self.folder, self.user))
        self.ask.assert_called_once()
        self.assertEqual(self.http.count(AUTH_PATH), 1)
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 1)
        self.assertEqual(self.http.count(AUTH_START_PAIRING), 1)
        self.assertEqual(self.http.count(AUTH_VALIDATE_PATH), 2)
        payload = dict(self.http.calls)[AUTH_FINISH_PATH]
        self.assertEqual(payload["otp"], "012345")
        self.assertEqual(payload["factorAuthCode"], "challenge")

    def test_fix_incomplete_sms_locally(self):
        self.ask.side_effect = ["12345", "012345"]
        self.assertTrue(self.connect("sms").is_connected, self.check.error)
        self.assertEqual(self.ask.call_count, 2)
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 1)
        self.assertEqual(dict(self.http.calls)[AUTH_START_PATH]["factorId"], "sms")

    def test_cancel(self):
        self.ask.return_value = ""
        self.assertFalse(self.connect().is_connected)
        self.assertIsInstance(self.check.error, VerificationCancelled)
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 0)

    def test_no_method(self):
        self.http.responses[AUTH_GET_FACTORS] = (200, {"items": []})
        self.assertFalse(self.connect("push").is_connected)
        self.assertIn("método", str(self.check.error))
        self.assertEqual(self.http.count(AUTH_START_PATH), 0)

    def test_approve_on_phone(self):
        self.http.responses[AUTH_FINISH_PATH] = [(400, None), (200, access())]
        self.assertTrue(self.connect("push").is_connected, self.check.error)
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 2)
        self.assertNotIn("otp", dict(self.http.calls)[AUTH_FINISH_PATH])
        self.ask.assert_not_called()

    def test_remembered_pc(self):
        self.http.responses[AUTH_GET_FACTORID] = (200, {"factorId": "remembered"})
        self.http.responses[AUTH_START_PATH] = (200, access())
        self.assertTrue(self.connect().is_connected, self.check.error)
        self.ask.assert_not_called()
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 0)
        self.assertEqual(self.http.count(AUTH_GET_FACTORS), 0)

    def test_account_does_not_request_otp(self):
        self.http.responses[AUTH_PATH] = (200, access())
        self.assertTrue(self.connect(backend="curl_cffi").is_connected, self.check.error)
        self.ask.assert_not_called()

    def test_denied_login(self):
        for code in (401, 403, 429, 500, 503):
            with self.subTest(code=code):
                self.http.calls.clear()
                self.http.responses[AUTH_PATH] = (code, None)
                self.assertFalse(self.connect().is_connected)
                self.assertEqual(self.http.count(AUTH_PATH), 1)
                self.assertIn(str(code), str(self.check.error))
                self.assertEqual(getattr(self.check.error, "blocked", False), code in (403, 429))
        self.ask.assert_not_called()

    def test_rejected_code_is_not_repeated(self):
        for code in (400, 401, 403, 429, 500):
            with self.subTest(code=code):
                self.http.calls.clear()
                self.http.responses[AUTH_FINISH_PATH] = (code, None)
                self.assertFalse(self.connect().is_connected)
                self.assertEqual(self.http.count(AUTH_START_PATH), 1)
                self.assertEqual(self.http.count(AUTH_FINISH_PATH), 1)
                self.assertEqual("no aceptó el código" in str(self.check.error), code in (400, 401))
                self.assertEqual(getattr(self.check.error, "blocked", False), code in (403, 429))

    def test_block_when_waiting_for_phone(self):
        self.http.responses[AUTH_FINISH_PATH] = (429, None)
        self.assertFalse(self.connect("push").is_connected)
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 1)
        self.assertEqual(self.check.error.retry_after, 1800)

    def test_failure_after_code(self):
        self.http.responses[AUTH_START_PAIRING] = (403, None)
        self.assertFalse(self.connect().is_connected)
        self.assertIn("recordar esta PC", str(self.check.error))
        self.assertTrue(self.connect(allow=False).is_connected, self.check.error)
        self.ask.assert_called_once()

    def test_recovery_and_backoff(self):
        b = self.connect()
        self.assertTrue(b.is_connected, self.check.error)
        self.http.responses[AUTH_VALIDATE_PATH] = [(503, None), (200, {})]
        self.assertFalse(b._login())
        self.assertFalse(b._login())
        self.assertEqual(self.http.count(AUTH_VALIDATE_PATH), 2)
        b._next_restore = 0
        self.assertTrue(b._login())
        self.assertEqual(self.http.count(AUTH_VALIDATE_PATH), 3)
        self.assertEqual(self.http.count(AUTH_PATH), 1)
        self.disconnect.assert_not_called()
        self.ask.assert_called_once()

    def test_outage_does_not_trigger_password(self):
        b = self.connect()
        self.assertTrue(b.is_connected, self.check.error)
        self.http.responses[AUTH_VALIDATE_PATH] = (403, None)
        for _ in range(30):
            self.assertFalse(b._login())
        self.assertEqual(self.http.count(AUTH_PATH), 1)
        self.assertEqual(self.http.count(AUTH_VALIDATE_PATH), 2)
        self.disconnect.assert_called_once()
        self.assertIsInstance(self.check.error, ArloTransientError)
        self.ask.assert_called_once()

    def test_old_session_400_before_verification(self):
        self.assertTrue(self.connect().is_connected)
        self.http.responses[AUTH_VALIDATE_PATH] = [(400, None), (200, {})]
        self.assertTrue(self.connect().is_connected, self.check.error)
        self.assertEqual(self.http.count(AUTH_PATH), 2)
        self.assertEqual(self.http.count(AUTH_START_PATH), 2)
        self.assertEqual(self.http.count(AUTH_VALIDATE_PATH), 3)

    def test_unauthorized_saved_session_during_background_check(self):
        self.assertTrue(self.connect().is_connected)
        for invalid in ((400, None), (200, False), (200, {"valid": False})):
            self.http.responses[AUTH_VALIDATE_PATH] = invalid
            self.assertFalse(self.connect(allow=False).is_connected)
        self.assertEqual(self.http.count(AUTH_PATH), 1)

    def test_manual_renewal_only(self):
        b = self.connect()
        self.http.responses[AUTH_VALIDATE_PATH] = (401, None)
        self.assertFalse(b._login())
        self.assertFalse(self.connect(allow=False).is_connected)
        self.assertEqual(self.http.count(AUTH_PATH), 1)
        self.http.responses[AUTH_VALIDATE_PATH] = [(401, None), (200, {})]
        self.assertTrue(self.connect().is_connected, self.check.error)
        self.assertEqual(self.http.count(AUTH_PATH), 2)

    def test_trusted_renewal_after_sleep(self):
        b = self.connect(renew=True)
        b._cookies.set_cookie(create_cookie("trusted", "test", domain="example.invalid", expires=2147483647, discard=False))
        self.http.responses[AUTH_VALIDATE_PATH] = [(400, None), (200, {}), (400, None)]
        self.http.responses[AUTH_GET_FACTORID] = (200, {"factorId": "trusted"})
        self.http.responses[AUTH_START_PATH] = (200, access())
        self.assertTrue(b._login(), self.check.error)
        self.assertEqual(self.http.count(AUTH_PATH), 2)
        self.assertFalse(b._login())
        self.assertEqual(self.http.count(AUTH_PATH), 2)
        self.ask.assert_called_once()
        self.assertEqual(self.http.count(AUTH_FINISH_PATH), 1)

    def test_trust_lost_no_otp_on_restart(self):
        b = self.connect(renew=True)
        b._cookies.set_cookie(create_cookie("trusted", "test", domain="example.invalid", expires=2147483647, discard=False))
        b._save_cookies(b._cookies)
        self.http.responses[AUTH_VALIDATE_PATH] = (400, None)
        self.assertFalse(self.connect(allow=False, renew=True).is_connected)
        self.assertEqual(self.http.count(AUTH_PATH), 2)
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)
        self.assertEqual(self.http.count(AUTH_GET_FACTORS), 1)
        self.assertIsInstance(self.check.error, VerificationCancelled)
        self.ask.assert_called_once()

    def test_no_auth_in_automatic_mode(self):
        self.assertFalse(self.connect(allow=False).is_connected)
        self.assertFalse(self.http.calls)

    def test_device_id(self):
        ensure_device_id(self.folder, self.user, "test-device")
        self.assertTrue(self.connect().is_connected, self.check.error)
        self.assertEqual(stored_device_id(self.folder, self.user), "test-device")

    def test_app_cancel_does_not_change_globals(self):
        original = (builtins.input, pyaarlo.ArloCfg, pyaarlo.ArloBackEnd)
        self.ask.return_value = ""
        with patch("visor_camaras.servicios._persistent_arlo_storage", return_value=self.folder):
            session = ArloSession()
            with self.assertRaises(VerificationCancelled):
                session.connect(ArloConfig(usuario=self.user), "test", self.ask, self.status,
                                preferred_strategy=2)
        self.assertEqual(original, (builtins.input, pyaarlo.ArloCfg, pyaarlo.ArloBackEnd))
        self.assertEqual(self.http.count(AUTH_START_PATH), 1)

    def test_stream_cannot_claim_online_without_frames(self):
        levels = []
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.return_value = False, None
        worker = VideoWorker("arlo1", lambda: "offline", lambda s: levels.append(s.level))
        with patch.object(worker, "_open", return_value=capture), \
             patch.object(worker, "_wait", side_effect=lambda delay: delay > 1):
            worker._run()
        self.assertNotIn("online", levels)
        self.assertIn("error", levels)
        capture.release.assert_called_once()


if __name__ == "__main__":
    unittest.main()
