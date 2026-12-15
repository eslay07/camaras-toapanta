from __future__ import annotations

import os
import logging
import pickle
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import requests
from pyaarlo import PyArlo

from .autenticacion import Verification, create_client
from .configuracion import ArloConfig, app_data_dir


LOGGER = logging.getLogger(__name__)


def _legacy_windows() -> bool:
    """Windows 7/8: curl_cffi puede cerrar el programa de forma nativa."""
    if os.name != "nt":
        return False
    try:
        import sys

        return sys.getwindowsversion().major < 10  # type: ignore[attr-defined]
    except Exception:
        return False


def _curl_cffi_available() -> bool:
    if _legacy_windows():
        return False
    try:
        import curl_cffi  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


def add_url_credentials(url: str, username: str, password: str) -> str:
    """Añade credenciales a una URL sin modificar la configuración guardada."""
    url = url.strip()
    if not url or not username:
        return url

    parsed = urlsplit(url)
    if not parsed.scheme or not parsed.hostname:
        return url

    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    auth = quote(username, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    netloc = f"{auth}@{host}{port}"
    return urlunsplit(
        (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
    )


def strip_url_credentials(url: str) -> tuple[str, str, str]:
    """Quita usuario/clave de una URL para que nunca queden en config.json."""
    parsed = urlsplit(url.strip())
    if not parsed.scheme or not parsed.hostname:
        return url.strip(), "", ""

    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    clean = urlunsplit(
        (parsed.scheme, f"{host}{port}", parsed.path, parsed.query, parsed.fragment)
    )
    return (
        clean,
        unquote(parsed.username or ""),
        unquote(parsed.password or ""),
    )


@dataclass(frozen=True)
class ArloCameraInfo:
    name: str
    model: str
    hardware: str
    battery: str


@dataclass(frozen=True)
class StreamSpec:
    key: str
    title: str
    source_factory: Callable[[], str]
    detail: str = ""


class StreamUnavailableError(ConnectionError):
    """Arlo no pudo entregar una URL utilizable en este intento."""

    retry_after = 10


class ArloStreamSource:
    """Comparte una URL temporal entre video y audio sin reiniciar el stream."""

    def __init__(self, camera: object, lock: threading.Lock) -> None:
        self._camera = camera
        self._lock = lock
        self._url = ""
        self._used_remote_request = False

    @property
    def unavailable(self) -> bool:
        # Solo se usa tras un fallo de video. La última lectura de la base puede
        # ser antigua y no debe impedir la recuperación de una cámara.
        return bool(getattr(self._camera, "is_unavailable", False))

    def __call__(self) -> str:
        with self._lock:
            if self._url:
                return self._url

            # Una URL devuelta por "get" puede pertenecer a otra sesión o haber
            # vencido aunque Arlo todavía la anuncie como activa. Se solicita
            # primero una URL nueva para esta sesión. Esto no cierra las demás
            # sesiones y, al salir, tampoco se envía activityState=idle.
            get_stream_url = getattr(self._camera, "get_stream_url", None)
            self._detach_local_state()
            url = self._camera.start_stream(user_agent="arlo")
            if not url and self.unavailable:
                raise StreamUnavailableError("Arlo indica que la cámara está desconectada.")
            if not url:
                if callable(get_stream_url):
                    time.sleep(1)
                    url = get_stream_url(user_agent="arlo")
                    self._used_remote_request = bool(url)
            if not url:
                # Arlo puede contestar temporalmente "Unknown" mientras la
                # estación base cambia a transmisión. Se reintenta una vez de
                # forma local, sin mandar activityState=idle.
                time.sleep(1)
                self._detach_local_state()
                url = self._camera.start_stream(user_agent="arlo")
            if not url:
                name = str(getattr(self._camera, "name", "la cámara"))
                raise StreamUnavailableError(
                    f"{name}: Arlo no entregó video en este intento; "
                    "puede estar ocupado por otra sesión"
                )
            self._url = str(url)
            return self._url

    def invalidate(self) -> None:
        with self._lock:
            self._url = ""
            # Se limpia únicamente el estado local. No se envía activityState=idle,
            # porque ese comando cerraría también a los demás usuarios.
            self._detach_local_state()
            self._used_remote_request = False

    def _detach_local_state(self) -> None:
        camera_lock = getattr(self._camera, "_lock", None)
        try:
            if camera_lock is not None:
                with camera_lock:
                    local_users = getattr(self._camera, "_local_users", None)
                    if hasattr(local_users, "clear"):
                        local_users.clear()
                    setattr(self._camera, "_stream_url", None)
            else:
                setattr(self._camera, "_stream_url", None)
        except Exception:
            LOGGER.debug("No se pudo liberar el estado RTSP local.", exc_info=True)


class OnvifPtzController:
    """Control PTZ local para la cámara genérica compatible con ONVIF."""

    SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"
    PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
    SCHEMA_NS = "http://www.onvif.org/ver10/schema"

    def __init__(
        self,
        host: str,
        port: int = 8899,
        profile_token: str = "PROFILE_000",
    ) -> None:
        if not host:
            raise ValueError("Falta la dirección de la cámara genérica.")
        self.endpoint = f"http://{host}:{port}/onvif/ptz_service"
        self.profile_token = profile_token
        self._lock = threading.Lock()

    def _post(self, action: str, body: str) -> None:
        action_url = f"{self.PTZ_NS}/{action}"
        envelope = (
            f'<s:Envelope xmlns:s="{self.SOAP_NS}" '
            f'xmlns:tptz="{self.PTZ_NS}" xmlns:tt="{self.SCHEMA_NS}">'
            f"<s:Body>{body}</s:Body></s:Envelope>"
        )
        with self._lock:
            response = requests.post(
                self.endpoint,
                data=envelope.encode("utf-8"),
                headers={
                    "Content-Type": (
                        'application/soap+xml; charset=utf-8; '
                        f'action="{action_url}"'
                    )
                },
                timeout=5,
            )
            response.raise_for_status()
            if b":Fault" in response.content or b"<Fault" in response.content:
                raise ConnectionError("La cámara rechazó el comando de movimiento.")

    def move(self, x: float, y: float) -> None:
        body = (
            "<tptz:ContinuousMove>"
            f"<tptz:ProfileToken>{self.profile_token}</tptz:ProfileToken>"
            "<tptz:Velocity>"
            f'<tt:PanTilt x="{x:.2f}" y="{y:.2f}"/>'
            "</tptz:Velocity>"
            "<tptz:Timeout>PT2S</tptz:Timeout>"
            "</tptz:ContinuousMove>"
        )
        self._post("ContinuousMove", body)

    def stop(self) -> None:
        body = (
            "<tptz:Stop>"
            f"<tptz:ProfileToken>{self.profile_token}</tptz:ProfileToken>"
            "<tptz:PanTilt>true</tptz:PanTilt>"
            "<tptz:Zoom>true</tptz:Zoom>"
            "</tptz:Stop>"
        )
        self._post("Stop", body)

    def home(self) -> None:
        body = (
            "<tptz:GotoHomePosition>"
            f"<tptz:ProfileToken>{self.profile_token}</tptz:ProfileToken>"
            "</tptz:GotoHomePosition>"
        )
        self._post("GotoHomePosition", body)


def _persistent_arlo_storage() -> Path:
    """Migra la sesión temporal antigua a una carpeta estable por usuario."""
    storage = app_data_dir() / "arlo"
    storage.mkdir(parents=True, exist_ok=True)
    legacy = Path(tempfile.gettempdir()) / ".aarlo"
    if not legacy.exists():
        return storage
    try:
        for source in legacy.rglob("*"):
            relative = source.relative_to(legacy)
            target = storage / relative
            if source.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(source), str(target))
    except OSError:
        LOGGER.debug("No se pudo migrar toda la sesión Arlo anterior.", exc_info=True)
    return storage


def _read_session_info(path: Path, username: str) -> dict:
    try:
        with path.open("rb") as handle:
            info = pickle.load(handle)
    except Exception:
        return {"version": "2"}
    if not isinstance(info, dict):
        return {"version": "2"}
    if info.get("version") != "2":
        # Formato antiguo de PyAarlo: un único usuario sin clave.
        info = {"version": "2", username: info} if "user_id" in info else {"version": "2"}
    return info


def stored_device_id(storage: Path, username: str) -> str:
    entry = _read_session_info(storage / "session.pickle", username).get(username)
    if isinstance(entry, dict):
        return str(entry.get("device_id") or "")
    return ""


def ensure_device_id(storage: Path, username: str, device_id: str) -> str:
    """Garantiza que PyAarlo use siempre el mismo identificador de esta PC.

    Si session.pickle se perdió o se dañó, PyAarlo crearía un identificador
    nuevo y Arlo avisaría "Arlo Web no reconoce este dispositivo", pidiendo
    otra vez el código. Aquí se restaura el identificador guardado aparte en
    config.json.
    """
    path = storage / "session.pickle"
    info = _read_session_info(path, username)
    entry = info.get(username)
    if isinstance(entry, dict) and entry.get("device_id"):
        return str(entry["device_id"])
    if not device_id:
        return ""
    restored = {
        "user_id": None,
        "web_id": None,
        "sub_id": None,
        "token": None,
        "expires_in": 0,
        "browser_auth_code": None,
        "device_id": device_id,
    }
    if isinstance(entry, dict):
        restored.update({k: v for k, v in entry.items() if k in restored and v})
        restored["device_id"] = device_id
    info[username] = restored
    try:
        temporary = path.with_suffix(".tmp")
        with temporary.open("wb") as handle:
            pickle.dump(info, handle)
        temporary.replace(path)
        LOGGER.info("Se restauró el identificador Arlo de esta PC.")
    except OSError:
        LOGGER.warning("No se pudo restaurar el identificador Arlo de esta PC.")
    return device_id


class ArloSession:
    """Mantiene una sola sesión Arlo y genera URL nuevas para cada reconexión."""

    def __init__(self) -> None:
        self._arlo: PyArlo | None = None
        self._cameras: list[object] = []
        self._camera_locks: dict[str, threading.Lock] = {}
        self._stop_lock = threading.Lock()
        self._user = ""
        self._verification: Verification | None = None
        self.device_id = ""
        self.connection_strategy = 0

    @property
    def connected(self) -> bool:
        return bool(self._arlo and self._arlo.is_connected and self._cameras)

    def connected_as(self, user: str) -> bool:
        """True si ya existe una sesión activa para esa cuenta (sin re-login)."""
        return self.connected and self._user.casefold() == user.strip().casefold()

    def connect(
        self,
        config: ArloConfig,
        password: str,
        ask_second_factor: Callable[[str], str],
        status: Callable[[str], None],
        device_id: str = "",
        preferred_strategy: int = 0,
        on_disconnect: Callable[[Exception], None] | None = None,
        allow_login: bool = True,
        renew_trusted: bool = False,
    ) -> list[ArloCameraInfo]:
        if not config.usuario:
            return []
        if allow_login and not password:
            raise ValueError("Falta la contraseña de Arlo.")

        self.stop()
        status("Comprobando la sesión de Arlo…")
        storage = _persistent_arlo_storage()
        ensure_device_id(storage, config.usuario, device_id)
        check = Verification(
            config.segundo_factor, ask_second_factor, status,
            on_disconnect, allow_login=allow_login, renew_trusted=renew_trusted,
        )
        self._verification = check
        # El método 2 es el compatible con Windows 7. No se hace un sondeo
        # anónimo de getFactors, que puede recibir 403 aun con una sesión válida.
        legacy = preferred_strategy == 2 or not _curl_cffi_available()
        self.connection_strategy = 2 if legacy else 0
        try:
            self._arlo = create_client(
                check, username=config.usuario, password=password,
                tfa_nickname=config.usuario, storage_dir=str(storage),
                save_session=True, save_state=True,
                http_backend="cloudscraper" if legacy else "curl_cffi",
                user_agent="arlo" if legacy else "linux",
                wait_for_initial_setup=True, library_days=0, no_media_upload=True,
                refresh_devices_every=0, synchronous_mode=True, request_timeout=20,
            )
        except Exception as exc:
            LOGGER.warning("No se pudo abrir el cliente Arlo (%s).", type(exc).__name__)
            raise ConnectionError("No se pudo iniciar el cliente Arlo. Revise la instalación.") from None
        if check.error or not self._arlo.is_connected:
            self.stop()
            raise check.error or ConnectionError("Arlo no confirmó la sesión.")
        self._user = config.usuario
        try:
            self.device_id = stored_device_id(_persistent_arlo_storage(), config.usuario)
        except OSError:
            self.device_id = ""

        self._cameras = list(self._arlo.cameras)
        if not self._cameras:
            self.stop()
            raise LookupError("La cuenta Arlo no tiene cámaras compartidas o visibles.")

        self._camera_locks = {
            str(getattr(camera, "device_id", index)): threading.Lock()
            for index, camera in enumerate(self._cameras)
        }

        infos = self.camera_infos()
        status(f"Arlo conectado: {len(infos)} cámara(s).")
        return infos

    def camera_infos(self) -> List[ArloCameraInfo]:
        infos: List[ArloCameraInfo] = []
        for camera in self._cameras:
            battery = getattr(camera, "battery_level", None)
            infos.append(
                ArloCameraInfo(
                    name=str(getattr(camera, "name", "Arlo")),
                    model=str(getattr(camera, "model_id", "") or ""),
                    hardware=str(getattr(camera, "hw_version", "") or ""),
                    battery=(
                        f"{battery}%"
                        if isinstance(battery, (int, float)) and battery > 0
                        else ""
                    ),
                )
            )
        return infos

    def build_streams(self, preferred_names: list[str]) -> list[StreamSpec]:
        ordered: list[object] = []
        names = [name.casefold() for name in preferred_names if name]

        for wanted in names:
            match = next(
                (
                    camera
                    for camera in self._cameras
                    if str(getattr(camera, "name", "")).casefold() == wanted
                ),
                None,
            )
            if match is not None and match not in ordered:
                ordered.append(match)

        ordered.extend(camera for camera in self._cameras if camera not in ordered)
        specs: list[StreamSpec] = []
        for index, camera in enumerate(ordered[:2], start=1):
            name = str(getattr(camera, "name", f"Arlo {index}"))
            model = str(getattr(camera, "model_id", "") or "")
            hardware = str(getattr(camera, "hw_version", "") or "")
            battery = getattr(camera, "battery_level", None)
            parts = [part for part in (model, hardware) if part]
            if isinstance(battery, (int, float)) and battery > 0:
                parts.append(f"batería {battery}%")
            detail = " · ".join(parts)
            specs.append(
                StreamSpec(
                    key=f"arlo{index}",
                    title=name,
                    source_factory=self._factory_for(camera),
                    detail=detail,
                )
            )
        return specs

    def _factory_for(self, camera: object) -> ArloStreamSource:
        device_id = str(getattr(camera, "device_id", id(camera)))
        lock = self._camera_locks.setdefault(device_id, threading.Lock())
        return ArloStreamSource(camera, lock)

    def set_privacy(self, enabled: bool) -> tuple[int, list[str]]:
        """Apaga o reactiva las cámaras Arlo también para sus otras aplicaciones."""
        cameras = list(self._cameras)
        changed = 0
        errors: list[str] = []
        for camera in cameras:
            name = str(getattr(camera, "name", "Arlo"))
            try:
                action = getattr(camera, "turn_off" if enabled else "turn_on")
                action()
                changed += 1
            except Exception as exc:
                LOGGER.warning(
                    "No se pudo cambiar la privacidad de %s: %s",
                    name,
                    exc.__class__.__name__,
                )
                errors.append(name)
        return changed, errors

    def close(self) -> None:
        self.stop()

    def stop(self) -> None:
        with self._stop_lock:
            if self._verification:
                self._verification.on_disconnect = None
                self._verification = None
            self._cameras = []
            self._user = ""
            arlo, self._arlo = self._arlo, None
            if arlo is not None:
                try:
                    arlo.stop(logout=False)
                except Exception:
                    LOGGER.debug("No se pudo cerrar Arlo limpiamente.", exc_info=True)


def configure_logging() -> Path:
    log_path = app_data_dir() / "visor.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8")],
        force=True,
    )
    # PyArlo puede incluir datos de sesión en los mensajes de error del servidor.
    logging.getLogger("pyaarlo").setLevel(logging.CRITICAL)
    return log_path
