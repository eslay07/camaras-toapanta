"""Actualizaciones del cliente de PC publicadas en GitHub Releases.

Flujo:
1. Se consulta la API pública de GitHub y se elige la versión más alta cuya
   etiqueta empiece por ``pc-v`` (por ejemplo ``pc-v1.6.0``).
2. Si el usuario acepta, se descarga el ZIP adjunto ``Camaras_Toapanta_PC_*.zip``
   (o, si no existe, el código fuente de la etiqueta) a la carpeta temporal.
3. Se genera un .bat que espera a que el visor se cierre, copia los archivos
   nuevos sobre la carpeta ``pc`` (sin tocar ``.venv`` ni la configuración de
   ``%APPDATA%``), revisa los componentes y vuelve a abrir el visor.

La misma línea ``pc-v`` sirve para Windows 7 (Python 3.8.10) y Windows 10/11:
el instalador elige ``requirements-py38-win7.txt`` o ``requirements.txt``
según el Python del equipo.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

import requests

from . import __version__

LOGGER = logging.getLogger(__name__)

REPOSITORY = "eslay07/camaras-toapanta"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=30"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
TAG_PREFIX = "pc-v"
ASSET_PREFIX = "camaras_toapanta_pc"
USER_AGENT = f"CamarasToapanta-PC/{__version__}"


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    notes: str
    page_url: str
    download_url: str


def parse_version(value: str) -> Tuple[int, ...]:
    numbers = re.findall(r"\d+", value or "")
    return tuple(int(number) for number in numbers[:4]) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def check_latest(current: str = __version__, timeout: float = 10) -> Optional[UpdateInfo]:
    """Devuelve la actualización disponible o None si ya está al día."""
    response = requests.get(
        RELEASES_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    best: Optional[UpdateInfo] = None
    for release in response.json():
        if not isinstance(release, dict):
            continue
        if release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name", ""))
        if not tag.startswith(TAG_PREFIX):
            continue
        version = tag[len(TAG_PREFIX):]
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version):
            continue
        if best is not None and parse_version(version) <= parse_version(best.version):
            continue
        download = ""
        for asset in release.get("assets") or []:
            name = str(asset.get("name", "")).lower()
            if name.startswith(ASSET_PREFIX) and name.endswith(".zip"):
                download = str(asset.get("browser_download_url", ""))
                break
        if not download:
            download = str(release.get("zipball_url", ""))
        best = UpdateInfo(
            version=version,
            tag=tag,
            notes=str(release.get("body") or "").strip(),
            page_url=str(release.get("html_url") or RELEASES_PAGE),
            download_url=download,
        )
    if best is not None and is_newer(best.version, current) and best.download_url:
        return best
    return None


def pc_directory() -> Path:
    """Carpeta ``pc`` instalada (la que contiene seguridad_casa.py)."""
    return Path(__file__).resolve().parent.parent


def git_root(target: Optional[Path] = None) -> Optional[Path]:
    """Raíz del repositorio si el visor se ejecuta desde una copia de Git."""
    target = target or pc_directory()
    for candidate in (target, target.parent):
        if (candidate / ".git").exists():
            return candidate
    return None


def update_mode(target: Optional[Path] = None) -> str:
    """Cómo se puede actualizar esta instalación sin intervención.

    "zip": carpeta normal en Windows (se copian los archivos nuevos).
    "git": copia de Git (se avanza a la etiqueta publicada con fast-forward).
    "": no es posible actualizar automáticamente.
    """
    if os.name != "nt":
        return ""
    target = target or pc_directory()
    if (target / "runtime" / "python.exe").is_file():
        # El ZIP estándar no actualiza el intérprete de la edición portátil.
        return ""
    if git_root(target) is not None:
        return "git" if shutil.which("git") else ""
    return "zip"


def can_self_update(target: Optional[Path] = None) -> bool:
    return update_mode(target) != ""


def _run_git(root: Path, *args: str, timeout: float = 120) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=flags,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"git {' '.join(args[:2])}: {detail[:300]}")
    return result.stdout.decode("utf-8", "replace")


def git_update(info: UpdateInfo, progress: Optional[Callable[[str], None]] = None) -> Path:
    """Avanza la copia de Git hasta la etiqueta publicada (solo fast-forward).

    No toca cambios locales: si hay archivos modificados o el historial se
    separó, no actualiza y lo informa.
    """
    root = git_root()
    if root is None:
        raise RuntimeError("Esta instalación no es una copia de Git.")
    if progress:
        progress(f"Descargando versión {info.version} desde GitHub…")
    _run_git(root, "fetch", "--tags", "--force", "origin")
    if _run_git(root, "status", "--porcelain", "--untracked-files=no").strip():
        raise RuntimeError(
            "Hay cambios locales sin guardar en la copia de Git; no se actualizó."
        )
    _run_git(root, "merge", "--ff-only", f"refs/tags/{info.tag}")
    return root


def _find_pc_root(extracted: Path) -> Path:
    for candidate in [extracted, *extracted.rglob("*")]:
        if (
            candidate.is_dir()
            and (candidate / "seguridad_casa.py").is_file()
            and (candidate / "visor_camaras" / "__init__.py").is_file()
        ):
            return candidate
    raise FileNotFoundError("El paquete descargado no contiene la carpeta pc.")


def download_update(
    info: UpdateInfo,
    progress: Optional[Callable[[str], None]] = None,
) -> Path:
    """Descarga y descomprime la versión; devuelve la carpeta pc preparada."""
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", info.version):
        raise ValueError("Versión de actualización no válida.")
    work = Path(tempfile.gettempdir()) / "CamarasToapanta_actualizacion" / info.version
    if work.exists():
        shutil.rmtree(str(work), ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    archive = work / "paquete.zip"
    if progress:
        progress(f"Descargando versión {info.version}…")
    with requests.get(
        info.download_url,
        headers={"User-Agent": USER_AGENT},
        timeout=30,
        stream=True,
    ) as response:
        response.raise_for_status()
        with archive.open("wb") as output:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if chunk:
                    output.write(chunk)
    if progress:
        progress("Verificando el paquete descargado…")
    extracted = work / "contenido"
    root_path = extracted.resolve()
    with zipfile.ZipFile(str(archive)) as package:
        for member in package.namelist():
            destination = (extracted / member).resolve()
            if destination != root_path and root_path not in destination.parents:
                raise ValueError("El paquete contiene rutas no válidas.")
        package.extractall(str(extracted))
    root = _find_pc_root(extracted)
    version_text = (root / "visor_camaras" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', version_text)
    if not match or parse_version(match.group(1)) != parse_version(info.version):
        raise ValueError("La versión del paquete no coincide con la publicada.")
    for unwanted in (".venv", "__pycache__"):
        shutil.rmtree(str(root / unwanted), ignore_errors=True)
    return root


def write_update_script(staged: Optional[Path], target: Optional[Path] = None) -> Path:
    """Script que espera el cierre del visor, aplica la versión y lo reabre.

    Con ``staged=None`` (copia de Git ya actualizada) solo reinstala
    componentes y reabre el visor.
    """
    target = target or pc_directory()
    work = Path(tempfile.gettempdir()) / "CamarasToapanta_actualizacion"
    work.mkdir(parents=True, exist_ok=True)
    script = work / "ACTUALIZAR_CAMARAS_TOAPANTA.bat"
    lines = [
        "@echo off",
        "setlocal",
        "title Actualizando Camaras Toapanta",
        "echo Actualizando Camaras Toapanta. No cierre esta ventana...",
        "ping -n 4 127.0.0.1 >nul",
    ]
    if staged is not None:
        lines += [
            f'xcopy "{staged}\\*" "{target}" /E /I /Y /Q >nul',
            "if errorlevel 1 (",
            "  echo No se pudieron copiar los archivos nuevos.",
            "  echo Cierre Camaras Toapanta y vuelva a intentarlo.",
            "  pause",
            "  exit /b 1",
            ")",
        ]
    lines += [
        f'cd /d "{target}"',
        'call "INSTALAR_UNA_VEZ.bat" /silencioso',
        "if errorlevel 1 (",
        "  echo No se pudo completar la instalacion. Ejecute INSTALAR_UNA_VEZ.bat al recuperar la conexion.",
        "  pause",
        "  exit /b 1",
        ")",
        'start "" "CAMARAS_TOAPANTA.bat"',
        "exit /b 0",
    ]
    # cmd.exe interpreta los .bat con la página de códigos OEM de la consola
    # (p. ej. 850): así funcionan rutas con tildes como "Cámaras".
    encoding = "oem" if os.name == "nt" else "utf-8"
    script.write_bytes(("\r\n".join(lines) + "\r\n").encode(encoding))
    return script


def launch_update_script(script: Path) -> None:
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(
        ["cmd.exe", "/c", str(script)],
        cwd=str(script.parent),
        creationflags=flags,
        close_fds=True,
    )
