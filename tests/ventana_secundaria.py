"""Prueba de la ventana real en un proceso independiente de los hilos de red."""
import os
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

# Al ejecutar el archivo directamente, la carpeta de trabajo es la del visor.
sys.path.insert(0, os.getcwd())

from visor_camaras.configuracion import SecretStore
from visor_camaras.segunda_pc import SecondaryViewer


class SecondaryLayoutTests(unittest.TestCase):
    def test_zoom_and_restore_before_first_frame(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0.0)
        # Probar la cuadrícula real sin ocupar la pantalla ni abrir un vínculo.
        with patch.object(SecretStore, "get", return_value=""), \
                patch.object(SecondaryViewer, "setup", lambda self: None), patch.object(root, "attributes"):
            viewer = SecondaryViewer(root)
            for width, height in ((800, 600), (1280, 720)):
                with self.subTest(screen=(width, height)), \
                        patch.object(root, "winfo_screenwidth", return_value=width), \
                        patch.object(root, "winfo_screenheight", return_value=height):
                    root.geometry(f"{width}x{height}")
                    root.update_idletasks()
                    viewer.fullscreen()
                    root.update_idletasks()
                    for key in ("arlo1", "arlo2"):
                        viewer.toggle(key)
                        root.update_idletasks()
                        panel = viewer.panels[key]
                        self.assertTrue(panel.winfo_ismapped())
                        self.assertGreaterEqual(panel._display.winfo_width(), viewer.content.winfo_width() - 2)
                        self.assertEqual(panel._display.winfo_height(), viewer.content.winfo_height())
                        viewer.toggle(key)
                        root.update_idletasks()
                        self.assertTrue(all(p.winfo_ismapped() for p in viewer.panels.values()))
                    viewer.restore()
                    root.update_idletasks()
                    self.assertTrue(viewer.bar.winfo_ismapped())
                    self.assertTrue(viewer.status.winfo_ismapped())
                    self.assertTrue(all(p._header.winfo_ismapped() for p in viewer.panels.values()))


if __name__ == "__main__":
    unittest.main()
