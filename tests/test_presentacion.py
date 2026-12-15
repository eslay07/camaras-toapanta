"""Verifica que cada imagen conserve sus cuatro esquinas y su proporción."""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from visor_camaras import app
from visor_camaras.app import SecurityApp
from visor_camaras.configuracion import AppConfig
from visor_camaras.presentacion import (
    BACKGROUND, MODE_FILL, MODE_FIT, MODE_STRETCH, SEPARATOR_COLOR,
    compose, placement, stack_arlo_pair,
)


class FullscreenTests(unittest.TestCase):
    def viewer(self, view):
        ui = SecurityApp.__new__(SecurityApp)
        ui.config = AppConfig(vista=view, ajuste_video=MODE_FILL, ajuste_ventana=MODE_STRETCH)
        ui.root = Mock()
        ui._privacy_active = False
        ui._camera_fullscreen_key = None
        ui._global_fullscreen = False
        ui.panels = {name: Mock() for name in ("arlo1", "arlo2", "generica")}
        for attr in ("_content", "_toolbar", "_top", "_fit_button", "_set_global",
                     "_secondary_combo", "_sync_visible_workers", "_sync_audio"):
            setattr(ui, attr, Mock())
        ui.root.winfo_screenwidth.return_value = 800
        ui.root.winfo_screenheight.return_value = 600
        return ui

    def test_f11_starts_in_fit_even_after_custom_or_legacy_settings(self):
        for view in ("dual", "three"):
            for saved in (MODE_FILL, MODE_FIT, MODE_STRETCH):
                with self.subTest(view=view, saved=saved), patch("visor_camaras.app.save_config") as save:
                    ui = self.viewer(view)
                    ui.config.ajuste_video = saved
                    before = ui._visible_keys()
                    self.assertEqual(ui._current_fit_mode(), MODE_STRETCH)
                    ui.toggle_fullscreen()
                    self.assertEqual(ui._current_fit_mode(), MODE_FIT)
                    self.assertEqual(ui._visible_keys(), before)
                    ui.cycle_fit_mode()
                    ui.cycle_fit_mode()
                    self.assertEqual(ui._current_fit_mode(), MODE_FILL)
                    ui._handle_escape()
                    self.assertEqual(ui._current_fit_mode(), MODE_STRETCH)
                    ui.set_fullscreen(True)
                    self.assertEqual(ui._current_fit_mode(), MODE_FIT)
                    self.assertEqual(ui.config.ajuste_video, saved)
                    save.assert_not_called()

    def test_enlarge_a_camera_from_multiple_keeps_all_edges(self):
        for view in ("dual", "three"):
            ui = self.viewer(view)
            ui.set_camera_fullscreen("arlo1")
            self.assertEqual(ui._visible_keys(), ("arlo1",))
            self.assertEqual(ui._current_fit_mode(), MODE_FIT)
            ui.set_camera_fullscreen("arlo1")
            self.assertFalse(ui._is_fullscreen())

    @patch("visor_camaras.app.save_config")
    def test_single_keeps_separate_saved_modes(self, save):
        ui = self.viewer("single")
        ui.set_fullscreen(True)
        self.assertEqual(ui._current_fit_mode(), MODE_FILL)
        ui.cycle_fit_mode()
        save.assert_called_once_with(ui.config)
        ui.set_fullscreen(False)
        self.assertEqual(ui.config.ajuste_video, MODE_FIT)
        self.assertEqual(ui._current_fit_mode(), MODE_STRETCH)

    def test_panel_order_and_orientation(self):
        self.assertTrue(stack_arlo_pair(800, 600))
        self.assertFalse(stack_arlo_pair(1920, 1080))
        ui = self.viewer("dual")
        ui.config.camara_principal = "arlo2"
        ui.config.camara_secundaria = "arlo1"
        ui.toggle_fullscreen()
        self.assertEqual(ui.panels["arlo2"].grid.call_args.kwargs["row"], 0)
        self.assertEqual(ui.panels["arlo1"].grid.call_args.kwargs["row"], 1)
        ui.toggle_fullscreen()
        self.assertEqual(ui.panels["arlo1"].grid.call_args.kwargs["column"], 1)
        ui.config.camara_secundaria = "generica"
        ui.toggle_fullscreen()
        self.assertEqual(ui.panels["generica"].grid.call_args.kwargs["column"], 1)


class SecondaryLayoutTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32" or os.environ.get("DISPLAY"), "Tk necesita pantalla")
    def test_zoom_and_restore_before_first_frame(self):
        # Python 3.8 puede liberar el intérprete Tcl desde un hilo que atiende
        # otra prueba. Cada visor real tiene su propio proceso, igual que aquí.
        check = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().with_name("ventana_secundaria.py"))],
            cwd=str(Path(app.__file__).resolve().parents[1]),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
        )
        self.assertEqual(check.returncode, 0, check.stdout.decode(errors="replace"))


class CompositionTests(unittest.TestCase):
    def test_fit_uses_full_source_and_preserves_ratio(self):
        for w, h in ((800, 600), (1366, 768), (1920, 1080), (1024, 768), (1280, 1024), (1080, 1920)):
            for panel in ((w//2-1, h), (w, h//2-1), (w//2-1, h//2-1)):
                for sw, sh in ((1920, 1080), (640, 480), (480, 640), (960, 540)):
                    with self.subTest(panel=panel, frame=(sw, sh)):
                        crop, (x, y, dw, dh) = placement(sw, sh, *panel, MODE_FIT)
                        self.assertEqual(crop, (0, 0, sw, sh))
                        self.assertLessEqual(abs(dw * sh - dh * sw), max(sw, sh))
                        self.assertLessEqual(abs(panel[0] - dw - x*2), 1)
                        self.assertLessEqual(abs(panel[1] - dh - y*2), 1)
                        self.assertTrue(dw == panel[0] or dh == panel[1])

    def test_fit_keeps_each_colored_corner(self):
        colors = [(255, 255, 0), (10, 255, 215), (0, 0, 255), (200, 90, 90)]
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        for (y, x), color in zip(((0, 0), (0, 936), (516, 0), (516, 936)), colors):
            frame[y:y+24, x:x+24] = color[::-1]
        for panel in ((399, 600), (800, 299), (399, 299), (959, 1080), (1200, 280)):
            pic = compose(frame, *panel, MODE_FIT)
            self.assertEqual(pic.size, panel)
            _, (x, y, w, h) = placement(960, 540, *panel, MODE_FIT)
            for point, color in zip(((x, y), (x+w-1, y), (x, y+h-1), (x+w-1, y+h-1)), colors):
                self.assertEqual(pic.getpixel(point), color)
            if x or y:
                self.assertEqual(pic.getpixel((0, 0)), BACKGROUND)

    def test_separator_does_not_cover_either_lens(self):
        # Este patrón también detecta el descarte de la última fila impar.
        frame = np.zeros((721, 640, 3), dtype=np.uint8)
        frame[:360] = (30, 130, 80)
        frame[360:] = (70, 10, 210)
        frame[359] = (60, 50, 40)
        frame[360] = (90, 80, 70)
        frame[-1] = (225, 185, 50)
        for panel, sep in (((640, 726), "h"), ((1284, 362), "v")):
            result = compose(frame, *panel, MODE_FIT, dual=True)
            self.assertEqual(result.size, panel)
            x, y = panel[0]//2, panel[1]//2
            self.assertEqual(result.getpixel((x, y)), SEPARATOR_COLOR)
            if sep == "h":
                self.assertEqual(result.getpixel((x, y-3)), (40, 50, 60))
                self.assertEqual(result.getpixel((x, y+2)), (70, 80, 90))
                self.assertEqual(result.getpixel((x, panel[1]-1)), (50, 185, 225))
            else:
                self.assertEqual(result.getpixel((x-3, y)), (80, 130, 30))
                self.assertEqual(result.getpixel((x+3, y)), (210, 10, 70))


if __name__ == "__main__":
    unittest.main()
