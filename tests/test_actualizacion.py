"""Validación de las actualizaciones de PC en directorios temporales."""
from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from visor_camaras import __version__, actualizaciones as updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        tempdir = patch.object(updates.tempfile, "gettempdir", return_value=tmp.name)
        tempdir.start()
        self.addCleanup(tempdir.stop)

    def test_releases_for_pc_only(self):
        standard = "https://example.invalid/visor.zip"
        with patch.object(updates.requests, "get") as fetch:
            fetch.return_value.json.return_value = [
                {"tag_name": "android-v9.9.9"},
                {"tag_name": "pc-v1.6.13", "draft": True},
                {"tag_name": "pc-v1.6.14", "prerelease": True},
                {"tag_name": "pc-v1.6.17-incompleta"},
                {"tag_name": "pc-v1.6.11"},
                {"tag_name": "pc-v1.6.12", "assets": [
                    {"name": "Camaras_Toapanta_PC_v1.6.12.zip", "browser_download_url": standard}
                ]},
            ]
            info = updates.check_latest("1.6.11")
            self.assertEqual(info.download_url, standard)
            self.assertEqual(info.version, "1.6.12")
            self.assertIsNone(updates.check_latest("1.6.12"))

    def stage(self, version, extra=""):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as package:
            package.writestr("seguridad_casa.py", "")
            package.writestr("visor_camaras/__init__.py", f'__version__ = "{version}"')
            if extra:
                package.writestr(extra, "")
        info = updates.UpdateInfo(__version__, "pc-v" + __version__, "", "", "https://example.invalid/pc.zip")
        response = MagicMock()
        response.__enter__.return_value.iter_content.return_value = [payload.getvalue()]
        with patch.object(updates.requests, "get", return_value=response):
            return updates.download_update(info)

    def test_installer_script_and_version(self):
        staged = self.stage(__version__)
        target = self.folder / "Mis camaras"
        script = updates.write_update_script(staged, target)
        raw = script.read_bytes()
        self.assertNotIn(b"\r\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        run_install = raw.index(b'call "INSTALAR_UNA_VEZ.bat"')
        self.assertLess(raw.index(b"if errorlevel 1", run_install), raw.index(b'start "" "CAMARAS_TOAPANTA.bat"'))
        with self.assertRaises(ValueError):
            self.stage("0.0.0")

    def test_portable_does_not_install_standard_zip(self):
        runtime = self.folder / "runtime"
        runtime.mkdir()
        (runtime / "python.exe").touch()
        self.assertEqual(updates.update_mode(self.folder), "")

    def test_package_is_confined_to_staging_folder(self):
        with self.assertRaises(ValueError):
            self.stage(__version__, "../contenido_extra/archivo")


if __name__ == "__main__":
    unittest.main()
