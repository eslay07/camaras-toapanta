"""Pruebas de los estados del visor, sin cuenta real ni ventanas."""
from __future__ import annotations

import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from visor_camaras.app import SecurityApp
from visor_camaras.autenticacion import ArloTransientError, VerificationCancelled
from visor_camaras.configuracion import AppConfig, ArloConfig, load_config, save_config


class ViewerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict("os.environ", APPDATA=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.ui = ui = SecurityApp.__new__(SecurityApp)
        ui.config = AppConfig(arlo=ArloConfig(usuario="usuario@example.invalid"))
        ui.root = Mock()
        ui.demo = False
        ui._closing = threading.Event()
        ui._privacy_active = False
        ui._connecting = True
        ui._force_arlo_login = False
        ui._arlo_retry_delay = 15
        ui._arlo_retry_job = None
        ui.android_bridge = Mock()
        ui.stream_specs = {"arlo1": Mock(), "arlo2": Mock(), "generica": Mock()}
        ui.panels = {k: Mock() for k in ui.stream_specs}
        ui.workers = {k: Mock() for k in ui.stream_specs}
        ui.audio_worker = None
        ui._set_global = Mock()
        ui._sync_audio = Mock()
        ui.events = queue.Queue()
        ui.arlo = Mock()

    def deliver(self, error):
        self.ui._report_arlo_error(error)
        for kind, data in self.ui._drain_events():
            self.ui._handle_event(kind, data)

    def test_local_pause_persists_on_restart_and_does_not_stop_generic(self):
        ui = self.ui
        with patch("visor_camaras.app.time.time", return_value=1900000000):
            self.deliver(ArloTransientError("Acceso denegado (403)", blocked=True))
            ui.config = load_config()
            self.assertEqual(ui.config.arlo_bloqueo_hasta, 1900001800)
            self.assertEqual(ui.config.arlo_bloqueos_seguidos, 1)
            self.assertEqual(set(ui.workers), {"generica"})
            ui.workers["generica"].request_stop.assert_not_called()
            with patch("visor_camaras.app.threading.Thread") as thread:
                ui._begin_arlo()
                thread.assert_not_called()
                ui.arlo.connect.assert_not_called()
                self.assertGreaterEqual(ui.root.after.call_args.args[0], 1800 * 1000)

    def test_block_escalates_and_success_clears_backoff(self):
        ui = self.ui
        for n, duration in enumerate((1800, 7200, 21600), start=1):
            with patch("visor_camaras.app.time.time", return_value=1900000000 + n*22000):
                self.deliver(ArloTransientError("Límite (429)", blocked=True))
                ui.config = load_config()
                self.assertEqual(ui.config.arlo_bloqueo_hasta, 1900000000 + n*22000 + duration)
                self.assertEqual(ui.config.arlo_bloqueos_seguidos, n)
        ui.arlo.device_id = "equipo-ejemplo"
        ui.arlo.connection_strategy = 0
        ui._reactivate_arlo_pending = False
        ui._refresh_camera_choices = Mock()
        ui._sync_visible_workers = Mock()
        ui._handle_arlo_ready([], [])
        self.assertEqual(load_config().arlo_bloqueos_seguidos, 0)
        self.assertEqual(load_config().arlo_bloqueo_hasta, 0)
        self.assertEqual(load_config().arlo_device_id, "equipo-ejemplo")

    def test_cancel_means_manual_only(self):
        self.deliver(VerificationCancelled("Cancelada"))
        self.ui.root.after.assert_not_called()
        self.assertFalse(self.ui._connecting)
        self.assertIn("generica", self.ui.workers)

    def test_automatic_retries_only_arlo(self):
        ui = self.ui
        ui._begin_arlo = Mock()
        ui.connect = Mock()
        ui._connecting = False
        ui._retry_arlo()
        ui._begin_arlo.assert_called_once_with(automatic=True)
        ui.connect.assert_not_called()
        ui.workers["generica"].request_stop.assert_not_called()

    def test_live_connection_reused_after_manual_reconnect(self):
        ui = self.ui
        ui.arlo.connected_as.return_value = True
        ui._connect_arlo()
        ui.arlo.connect.assert_not_called()
        ui.arlo.camera_infos.assert_called_once()
        self.assertEqual(ui.events.get_nowait()[0], "arlo_ready")

    def test_separate_config_and_secret(self):
        ui = self.ui
        self.assertFalse(ui.config.compartir_arlo_pc)
        ui.config.compartir_arlo_pc = True
        save_config(ui.config)
        self.assertTrue(load_config().compartir_arlo_pc)
        self.assertEqual(load_config().android_codigo, ui.config.android_codigo)


if __name__ == "__main__":
    unittest.main()
