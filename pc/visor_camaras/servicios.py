from __future__ import annotations

import builtins
import os
import logging
import pickle
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import requests
import pyaarlo.cfg as pyaarlo_cfg
from pyaarlo import PyArlo

from .configuracion import ArloConfig, app_data_dir


LOGGER = logging.getLogger(__name__)


def _install_pyaarlo_session_reuse() -> None:
    """Reutiliza el token guardado y limita los inicios de sesión en PyAarlo 0.8.

    PyAarlo 0.8 envía un inicio de sesión completo (POST /api/auth) cada vez
    que se abre el programa y, si falla, lo repite hasta 3 veces. La protección
    de Arlo limita esa ruta por equipo: tras varios intentos responde 403
    aunque la contraseña sea correcta. Aquí:

    1. si el token guardado sigue vigente se valida con una consulta GET y se
       entra sin POST /api/auth (como hace la app Android): sin código y sin
       contar como intento de inicio de sesión;
    2. si hay que iniciar sesión, se envía un solo POST: ante 403/429 no se
       insiste dentro del mismo intento.
    """
    try:
        from pyaarlo import backend as pyaarlo_backend
        from pyaarlo.util import to_b64
    except Exception:
        LOGGER.warning("No se pudo ajustar PyAarlo; se usa su comportamiento original.")
        return
    backend_class = pyaarlo_backend.ArloBackEnd
    if getattr(backend_class, "_camaras_toapanta_patch", False):
        return
    original_auth = backend_class._auth
    original_auth_post = backend_class.auth_post
    auth_path = getattr(pyaarlo_backend, "AUTH_PATH", "/api/auth")

    def auth_reusing_token(self):  # type: ignore[no-untyped-def]
        token = getattr(self, "_token", None)
        user_id = getattr(self, "_user_id", None)
        if token and user_id:
            try:
                expires = float(getattr(self, "_expires_in", 0) or 0)
            except (TypeError, ValueError):
                expires = 0.0
            if expires > 1e12:
                expires /= 1000.0
            if not expires or expires > time.time() + 300:
                self._token64 = to_b64(token)
                try:
                    valid = bool(self._validate())
                except Exception:
                    valid = False
                if valid:
                    self._needs_pairing = False
                    LOGGER.info("Arlo: sesión guardada reutilizada (sin nuevo inicio de sesión).")
                    return pyaarlo_backend.AuthResult.SUCCESS
                LOGGER.info("Arlo: la sesión guardada venció; se inicia sesión de nuevo.")
        self._camaras_auth_rejected = None
        return original_auth(self)

    def auth_post_once(self, path, params=None, headers=None, raw=False, timeout=None, cookies=None):  # type: ignore[no-untyped-def]
        if path == auth_path:
            rejected = getattr(self, "_camaras_auth_rejected", None)
            if rejected is not None:
                # No repetir el POST bloqueado: devolver el mismo resultado.
                return rejected, None
            code, body = original_auth_post(self, path, params, headers, raw, timeout, cookies)
            if code in (403, 429, 503) or (body is None and code != 200):
                self._camaras_auth_rejected = code
            return code, body
        return original_auth_post(self, path, params, headers, raw, timeout, cookies)

    backend_class._auth = auth_reusing_token
    backend_class.auth_post = auth_post_once
    backend_class._camaras_toapanta_patch = True


_install_pyaarlo_session_reuse()


class _ArloLoginCapture(logging.Handler):
    """Conserva únicamente mensajes de autenticación para explicar el fallo."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.messages.append(record.getMessage())
        except Exception:
            pass


def _archive_stale_arlo_auth(storage: Path) -> bool:
    """Aparta solo las cookies de confianza vencidas.

    session.pickle se conserva porque guarda el identificador estable de esta
    PC (device_id). Si se borrara, Arlo vería un dispositivo nuevo y pediría
    el código en cada renovación.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    moved = False
    for filename in ("cookies.txt",):
        source = storage / filename
        if not source.exists():
            continue
        candidate = storage / f"{filename}.vencido-{stamp}"
        counter = 1
        while candidate.exists():
            candidate = storage / f"{filename}.vencido-{stamp}-{counter}"
            counter += 1
        try:
            source.replace(candidate)
            moved = True
        except OSError:
            LOGGER.warning("No se pudo apartar la sesión Arlo local vencida.")
    return moved


_QUICK_START_REJECTED = re.compile(r"quick start failed:\s*401\b")


def _should_renew_arlo_auth(messages: List[str]) -> bool:
    """Renueva la confianza solo si Arlo la rechazó explícitamente (401).

    Antes también se renovaba ante "token validation failed" o "pairing:
    failed", que suelen ser cortes de red. Eso borraba las cookies de
    confianza y obligaba a escribir el código en cada reconexión.
    """
    details = " ".join(messages).casefold()
    return bool(_QUICK_START_REJECTED.search(details)) and not any(
        code in details for code in ("429", "403")
    )


_TRANSIENT_MARKERS = (
    "429",
    "dnserror",
    "name resolution",
    "connecttimeout",
    "connectionerror",
    "timed out",
    "sslerror",
    "tlserror",
    "cloudflare",
    " 403",
    " 500",
    " 502",
    " 503",
    " 504",
    "error de conexión",
)


# Métodos de conexión. El 0 es exactamente el de la versión 1.5.5, que sí
# conectaba en todos los equipos (incluido Windows 7). Los demás solo se usan
# si Arlo bloquea el anterior, y nunca varios en el mismo intento: probar
# muchos métodos seguidos parece un ataque y alarga el bloqueo de Arlo.
CONNECTION_STRATEGIES: Tuple[Tuple[str, str, str], ...] = (
    ("curl_cffi", "chrome", "linux"),
    ("curl_cffi", "safari17_2_ios", "arlo"),
    ("cloudscraper", "", "arlo"),
)
STRATEGY_NAMES = ("estandar", "iphone", "alterna")
# Espera tras un bloqueo de la protección web de Arlo (403/429).
BLOCK_WAIT_SECONDS = 30 * 60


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


def _ordered_strategies(preferred: int) -> List[Tuple[int, Tuple[str, str, str]]]:
    """Un solo método por intento: el preferido (o el siguiente disponible)."""
    count = len(CONNECTION_STRATEGIES)
    for offset in range(count):
        index = (preferred + offset) % count
        strategy = CONNECTION_STRATEGIES[index]
        if strategy[0] != "curl_cffi" or _curl_cffi_available():
            return [(index, strategy)]
    return []


PROBE_URL = "https://ocapi-app.arlo.com/api/getFactors?data={}"


def probe_strategy(strategy: Tuple[str, str, str], timeout: float = 30) -> str:
    """Comprueba si la protección web de Arlo deja pasar este método.

    Una sola consulta sin credenciales (no es un inicio de sesión, no cuenta
    como intento ni envía códigos), ejecutada en un proceso aparte: si la
    biblioteca de red falla de forma nativa, el visor no se cierra.
    """
    import subprocess
    import sys

    backend, impersonate, agent = strategy
    executable = sys.executable
    if os.name == "nt" and executable.lower().endswith("pythonw.exe"):
        console = executable[: -len("pythonw.exe")] + "python.exe"
        if os.path.exists(console):
            executable = console
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [executable, "-m", "visor_camaras.sondeo_arlo", backend, impersonate or "-", agent],
            cwd=str(Path(__file__).resolve().parent.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return "sin respuesta"
    except OSError as exc:
        return f"error {exc.__class__.__name__}"
    output = result.stdout.decode("utf-8", "replace").strip().splitlines()
    if result.returncode != 0 or not output:
        errors = result.stderr.decode("utf-8", "replace").strip().splitlines()
        detail = errors[-1][:60] if errors else f"código {result.returncode}"
        return f"falla ({detail})"
    return output[-1][:60]


def _probe_blocked(result: str) -> bool:
    """Solo cuenta como bloqueo una respuesta real de la protección web."""
    return result.strip() in ("403", "429", "503", "1015", "1020")


def next_strategy(index: int) -> int:
    return (index + 1) % len(CONNECTION_STRATEGIES)


def _blocked_by_web_protection(messages: List[str]) -> bool:
    details = " ".join(messages).casefold()
    return any(
        marker in details
        for marker in ("403", "cloudflare", "1020", "error de conexión")
    )


def _attempt_summary(messages: List[str]) -> str:
    """Resumen corto de un intento: códigos HTTP y errores locales."""
    text = " ".join(messages)
    codes = sorted(set(re.findall(r"failed: (\d{3})", text)))
    errors = sorted(set(re.findall(r"(?:request|body)-error=(\w+)", text)))
    errors += sorted(set(re.findall(r"error de conexión: (\w+)", text)))
    parts = codes + errors
    return "/".join(parts) if parts else "sin respuesta"


_SENSITIVE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|[A-Za-z0-9_\-+/=]{28,}")


def arlo_detail(messages: List[str], limit: int = 4) -> str:
    """Últimos mensajes de PyAarlo, sin correos ni tokens, para el diagnóstico."""
    cleaned: List[str] = []
    for message in messages:
        text = _SENSITIVE.sub("…", str(message)).strip()
        if text and text not in cleaned:
            cleaned.append(text[:140])
    return " | ".join(cleaned[-limit:])


def _http_codes(messages: List[str]) -> str:
    codes = sorted(set(re.findall(r"failed: (\d{3})", " ".join(messages))))
    return ", ".join(codes)


def _is_transient_arlo_failure(messages: List[str]) -> bool:
    details = " ".join(messages).casefold()
    return any(marker in details for marker in _TRANSIENT_MARKERS)


def _arlo_failure_message(
    messages: list[str], second_factor_requested: bool, session_renewed: bool
) -> str:
    details = " ".join(messages).casefold()
    if "429" in details:
        return (
            "Arlo limitó temporalmente los intentos de inicio de sesión. "
            "Respete la pausa indicada en el visor antes de volver a intentar."
        )
    if "dnserror" in details or "name resolution" in details:
        return "La PC no pudo resolver el servidor de Arlo. Revise DNS e Internet."
    if any(
        marker in details
        for marker in ("connecttimeout", "connectionerror", "sslerror", "tlserror")
    ):
        return (
            "La conexión segura con Arlo fue bloqueada o agotó el tiempo. "
            "Revise Internet, fecha y hora de Windows."
        )
    if "no secondary choices" in details:
        return (
            "Arlo no ofreció el método de segundo factor seleccionado. "
            "Abra Configurar y elija email o SMS según su cuenta."
        )
    if second_factor_requested:
        return (
            "Arlo rechazó el código de verificación. Use solamente el código más "
            "reciente enviado para este intento."
        )
    if ("request-error" in details or "error de conexión" in details) and "403" not in details:
        return (
            "Esta PC no pudo completar la conexión segura con Arlo (el error "
            "ocurre en el equipo antes de recibir respuesta). Se reintentará."
        )
    if "403" in details or "cloudflare" in details:
        return (
            "Arlo limitó temporalmente los inicios de sesión de esta PC por "
            "demasiados intentos. El visor esperará sin insistir y volverá a "
            "intentarlo solo una vez."
        )
    if "401" in details:
        return (
            "Arlo rechazó la autenticación de esta PC. Abra Configurar, vuelva a "
            "guardar la contraseña y use el código más reciente si se solicita."
        )
    if session_renewed:
        return (
            "Arlo no aceptó la nueva sesión local. Espere unos minutos y vuelva a "
            "intentarlo; las sesiones de sus otros dispositivos siguen abiertas."
        )
    return (
        "Arlo rechazó la sesión de esta PC. Las sesiones de los demás dispositivos "
        "no se cerraron."
    )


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


class ArloTransientError(ConnectionError):
    """Fallo de red o límite temporal de Arlo: se reintenta sin pedir código."""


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
        self._ask_second_factor: Optional[Callable[[str], str]] = None
        self._second_factor_requested = False
        self._original_input = builtins.input
        self.device_id = ""
        self.connection_strategy = 0
        self.last_diagnostic = ""
        self.last_probe = ""

    @property
    def connected(self) -> bool:
        return bool(self._arlo and self._arlo.is_connected and self._cameras)

    def connected_as(self, user: str) -> bool:
        """True si ya existe una sesión activa para esa cuenta (sin re-login)."""
        return self.connected and self._user.casefold() == user.strip().casefold()

    def _gui_input(self, prompt: str = "") -> str:
        # PyAarlo pide el código con input(). El gancho queda instalado mientras
        # la sesión existe: si PyAarlo vuelve a iniciar sesión en segundo plano
        # (por un corte de red) el código se pide en la ventana, en vez de
        # fallar en silencio con pythonw y reintentar sin fin.
        repeated = self._second_factor_requested
        self._second_factor_requested = True
        ask = self._ask_second_factor
        if ask is None:
            return ""
        if repeated:
            return ask(
                "Arlo envió un código NUEVO. El anterior ya no sirve: espere el "
                "correo nuevo."
            )
        return ask("Arlo pide confirmar esta PC una sola vez.")

    def _install_input_hook(self, ask_second_factor: Callable[[str], str]) -> None:
        self._ask_second_factor = ask_second_factor
        if builtins.input is not self._gui_input:
            self._original_input = builtins.input
            builtins.input = self._gui_input

    def _remove_input_hook(self) -> None:
        if builtins.input is self._gui_input:
            builtins.input = self._original_input
        self._ask_second_factor = None

    def connect(
        self,
        config: ArloConfig,
        password: str,
        ask_second_factor: Callable[[str], str],
        status: Callable[[str], None],
        device_id: str = "",
        preferred_strategy: int = 0,
    ) -> list[ArloCameraInfo]:
        if not config.usuario:
            return []
        if not password:
            raise ValueError("Falta la contraseña de Arlo.")

        self.stop()
        self.last_diagnostic = ""
        self.last_probe = ""
        status("Comprobando la conexión con Arlo…")

        self._second_factor_requested = False
        self._install_input_hook(ask_second_factor)
        capture = _ArloLoginCapture()
        pyaarlo_logger = logging.getLogger("pyaarlo")
        pyaarlo_logger.addHandler(capture)
        session_renewed = False
        try:
            storage = _persistent_arlo_storage()
            ensure_device_id(storage, config.usuario, device_id)
            had_saved_auth = (storage / "cookies.txt").exists()

            # PyAarlo 0.8 ignora storage_dir en Windows y usa TEMP\.aarlo.
            # Durante la creación se evita esa rama para que token, cookies e ID
            # del dispositivo permanezcan en AppData entre reinicios.
            original_system = pyaarlo_cfg.platform.system
            pyaarlo_cfg.platform.system = lambda: "CamarasToapanta"
            # Con la conexión alternativa (cloudscraper) PyAarlo repite todo el
            # inicio de sesión con otra curva ECDH si algo falla. Si ya se pidió
            # el código, esa repetición hace que Arlo envíe otro y el que el
            # usuario escribió deja de valer. Se usa una sola curva: la misma
            # con la que el sondeo pasó la protección web.
            original_curves = list(pyaarlo_cfg.ECDH_CURVES)
            pyaarlo_cfg.ECDH_CURVES[:] = ["prime256v1"]

            def create_arlo(strategy: Tuple[str, str, str]) -> Optional[PyArlo]:
                backend, impersonate, agent = strategy
                options = dict(
                    username=config.usuario,
                    password=password,
                    tfa_source="console",
                    tfa_type=config.segundo_factor,
                    tfa_nickname=config.usuario,
                    storage_dir=str(storage),
                    save_session=True,
                    save_state=True,
                    http_backend=backend,
                    user_agent=agent,
                    wait_for_initial_setup=True,
                    library_days=0,
                    no_media_upload=True,
                    refresh_devices_every=0,
                    synchronous_mode=True,
                    request_timeout=20,
                )
                if impersonate:
                    options["curl_cffi_impersonate"] = impersonate
                try:
                    return PyArlo(**options)
                except Exception as exc:
                    capture.messages.append(f"error de conexión: {exc.__class__.__name__}")
                    LOGGER.warning(
                        "Arlo: el método %s/%s falló: %s",
                        backend,
                        impersonate or "-",
                        exc.__class__.__name__,
                    )
                    return None

            strategies: List[Tuple[int, Tuple[str, str, str]]] = []
            fallback: Optional[Tuple[int, Tuple[str, str, str]]] = None
            probes: List[str] = []
            count = len(CONNECTION_STRATEGIES)
            for offset in range(count):
                index = (preferred_strategy + offset) % count
                strategy = CONNECTION_STRATEGIES[index]
                if strategy[0] == "curl_cffi" and not _curl_cffi_available():
                    probes.append(f"{STRATEGY_NAMES[index]}:no compatible con este Windows")
                    continue
                result = probe_strategy(strategy)
                probes.append(f"{STRATEGY_NAMES[index]}:{result}")
                LOGGER.info("Arlo: sondeo %s -> %s", STRATEGY_NAMES[index], result)
                if result == "ok":
                    strategies = [(index, strategy)]
                    break
                if not _probe_blocked(result) and fallback is None:
                    fallback = (index, strategy)
            self.last_probe = " · ".join(probes)
            if not strategies and fallback is not None:
                # La comprobación no pudo concluir (no fue un 403 de Arlo):
                # se intenta iniciar sesión igualmente con ese método.
                strategies = [fallback]
            if not strategies:
                self.last_diagnostic = "sondeo " + self.last_probe
                LOGGER.warning("Arlo: ningún método pasa la protección web: %s", self.last_probe)
                error = ArloTransientError(
                    "La protección web de Arlo está bloqueando las conexiones de "
                    "esta PC con todos los métodos; no se intentó iniciar sesión "
                    f"para no alargar el bloqueo. [Diagnóstico: sondeo {self.last_probe}]"
                )
                error.retry_after = BLOCK_WAIT_SECONDS
                error.blocked = True
                pyaarlo_cfg.platform.system = original_system
                pyaarlo_cfg.ECDH_CURVES[:] = original_curves
                raise error
            status(f"Arlo acepta el método {STRATEGY_NAMES[strategies[0][0]]}; iniciando sesión…")
            attempts: List[str] = [f"sondeo {self.last_probe}"]
            all_messages: List[str] = []
            try:
                for position, (index, strategy) in enumerate(strategies):
                    if position:
                        name = STRATEGY_NAMES[strategies[position - 1][0]]
                        attempts.append(f"{name}:{_attempt_summary(capture.messages)}")
                        all_messages.extend(capture.messages)
                        status("Arlo bloqueó la conexión; probando otro método seguro…")
                        time.sleep(4)
                        capture.messages.clear()
                    LOGGER.info(
                        "Arlo: inicio de sesión con %s/%s, agente %s.",
                        strategy[0],
                        strategy[1] or "-",
                        strategy[2],
                    )
                    self._arlo = create_arlo(strategy)
                    if self._arlo is not None and self._arlo.is_connected:
                        self.connection_strategy = index
                        break
                    if (
                        had_saved_auth
                        and not self._second_factor_requested
                        and _should_renew_arlo_auth(capture.messages)
                    ):
                        self.stop()
                        self._install_input_hook(ask_second_factor)
                        if _archive_stale_arlo_auth(storage):
                            session_renewed = True
                            capture.messages.clear()
                            status("Arlo pidió confirmar esta PC una vez; renovando…")
                            self._arlo = create_arlo(strategy)
                            if self._arlo is not None and self._arlo.is_connected:
                                self.connection_strategy = index
                        break
                    # Solo se cambia de método cuando la protección web de
                    # Arlo (Cloudflare) rechazó la conexión. Con un código,
                    # una contraseña incorrecta o un límite 429 se detiene.
                    if self._second_factor_requested or not _blocked_by_web_protection(
                        capture.messages
                    ):
                        break
                    self.stop()
                    self._install_input_hook(ask_second_factor)
            finally:
                pyaarlo_cfg.platform.system = original_system
                pyaarlo_cfg.ECDH_CURVES[:] = original_curves
            if strategies and not (self._arlo and self._arlo.is_connected):
                last_name = STRATEGY_NAMES[strategies[min(position, len(strategies) - 1)][0]]
                attempts.append(f"{last_name}:{_attempt_summary(capture.messages)}")
                all_messages.extend(capture.messages)
                capture.messages[:] = all_messages
                self.last_diagnostic = " · ".join(attempts)
                LOGGER.warning("Arlo: diagnóstico de conexión: %s", self.last_diagnostic)
        finally:
            pyaarlo_logger.removeHandler(capture)
        second_factor_requested = self._second_factor_requested

        if not self._arlo or not self._arlo.is_connected:
            self.stop()
            message = _arlo_failure_message(
                capture.messages, second_factor_requested, session_renewed
            )
            if self.last_diagnostic:
                message += f" [Diagnóstico: {self.last_diagnostic}]"
            detail = arlo_detail(capture.messages)
            if detail:
                message += f" [Arlo: {detail}]"
            if not second_factor_requested and _is_transient_arlo_failure(
                capture.messages
            ):
                error = ArloTransientError(message)
                if _blocked_by_web_protection(capture.messages) or "429" in " ".join(
                    capture.messages
                ):
                    # Reintentar enseguida mantiene el bloqueo: se espera
                    # y el próximo intento usará otro método.
                    error.retry_after = BLOCK_WAIT_SECONDS
                    error.blocked = True
                raise error
            raise ConnectionError(message)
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
        """Cierre definitivo al salir: retira el gancho de input()."""
        self.stop()
        self._remove_input_hook()

    def stop(self) -> None:
        with self._stop_lock:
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
    logging.getLogger("pyaarlo").setLevel(logging.WARNING)
    return log_path
