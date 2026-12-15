"""Una operación de acceso de Arlo por conexión, también en Windows 7."""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable

import pyaarlo
from pyaarlo.backend import ArloBackEnd, AuthResult
from pyaarlo.cfg import ArloCfg
from pyaarlo.constant import (
    AUTH_FINISH_PATH, AUTH_GET_FACTORID, AUTH_GET_FACTORS, AUTH_PATH,
    AUTH_START_PAIRING, AUTH_START_PATH, AUTH_VALIDATE_PATH, SESSION_PATH,
)
from pyaarlo.util import to_b64

LOGGER = logging.getLogger(__name__)
_CREATE_LOCK = threading.Lock()
FACTOR_LABELS = {
    "email": "Código por correo",
    "sms": "Código por SMS",
    "push": "Aprobar en el celular (Arlo Secure)",
}
_STAGES = {
    AUTH_PATH: "iniciar sesión",
    AUTH_GET_FACTORID: "reconocer esta PC",
    AUTH_GET_FACTORS: "consultar los métodos de verificación",
    AUTH_START_PATH: "iniciar la verificación",
    AUTH_FINISH_PATH: "confirmar la verificación",
    AUTH_VALIDATE_PATH: "validar la sesión",
    AUTH_START_PAIRING: "recordar esta PC",
    SESSION_PATH: "abrir la sesión de video",
}


class ArloTransientError(ConnectionError):
    """Una pausa local protege la cuenta ante nuevos intentos."""

    def __init__(self, message: str, blocked: bool = False) -> None:
        super().__init__(message)
        self.blocked = blocked
        self.retry_after = 1800 if blocked else 30


class VerificationCancelled(ConnectionError):
    pass


def normalize_code(value: str) -> str:
    digits = re.sub(r"[\s-]", "", value)
    return digits if re.fullmatch(r"[0-9]{6}", digits) else ""


class Verification:
    """Fuente de segundo factor de PyArlo. No intercepta la consola del proceso."""

    def __init__(
        self, factor: str, ask: Callable[[str], str], status: Callable[[str], None],
        on_disconnect: Callable[[Exception], None] | None = None,
        allow_login: bool = True,
        renew_trusted: bool = False,
    ) -> None:
        self.factor = factor if factor in FACTOR_LABELS else "email"
        self.ask = ask
        self.status = status
        self.on_disconnect = on_disconnect
        self.allow_login = allow_login
        self.renew_trusted = renew_trusted
        self.error: Exception | None = None
        self.started = False
        self.sent = False
        self.confirmed = False

    def start(self) -> bool:
        return True

    def get(self) -> str:
        if self.sent:
            raise ConnectionError("La verificación anterior ya se envió. Pulse Reconectar.")
        channel = "SMS" if self.factor == "sms" else "correo"
        prompt = f"Introduzca los seis dígitos del último {channel} de Arlo."
        while True:
            value = self.ask(prompt)
            if not value:
                raise VerificationCancelled("Verificación cancelada. Pulse Reconectar para continuar.")
            code = normalize_code(value)
            if code:
                self.sent = True
                self.status("Confirmando el código con Arlo…")
                return code
            prompt = "Escriba los seis dígitos del mismo mensaje. Aún no se envió el código."

    def stop(self) -> None:
        pass


class ViewerConfig(ArloCfg):
    def __init__(self, arlo, **kwargs):
        super().__init__(arlo, **kwargs)
        # PyArlo 0.8.0.27 ignora storage_dir en Windows y lo cambia por TEMP.
        self._storage_dir = kwargs["storage_dir"]
        self.verification = kwargs["verification"]

    @property
    def ecdh_curves(self):
        # Un solo intento incluso si el usuario cancela la verificación.
        return ("prime256v1",)


class ViewerBackend(ArloBackEnd):
    """PyArlo controla el protocolo. El visor controla cuándo puede pedir acceso."""

    def __init__(self, arlo):
        self.verification = arlo.cfg.verification
        self._restoring = False
        self._validated = False
        self._active_once = False
        self._next_restore = 0.0
        self._restore_delay = 30
        self._trusted_start = False
        self._trusted_only = False
        self._last_renewal = None
        super().__init__(arlo)

    def _login(self):
        # El monitor de eventos vuelve aquí cada cinco segundos si se corta la red.
        with self._login_lock:
            check = self.verification
            if self._stop_thread or check.error or time.monotonic() < self._next_restore:
                return False
            self._validated = False
            self._trusted_only = False
            try:
                if super()._login():
                    if self._next_restore:
                        check.status("Sesión de Arlo recuperada.")
                    self._active_once = True
                    self._next_restore = 0.0
                    self._restore_delay = 30
                    return True
                if check.started and check.factor == "push" and not check.confirmed:
                    raise ConnectionError("Arlo no confirmó el acceso desde el celular a tiempo. Revise Arlo Secure.")
                raise ConnectionError("Arlo no completó la conexión. Revise el método de verificación.")
            except ArloTransientError as exc:
                if self._active_once and not exc.blocked and not self._trusted_only:
                    self._next_restore = time.monotonic() + self._restore_delay
                    check.status(f"Arlo sin conexión. Se comprobará la sesión en {self._restore_delay} s.")
                    self._restore_delay = min(600, self._restore_delay * 2)
                    return False
                check.error = exc
            except ConnectionError as exc:
                check.error = exc
            except Exception as exc:
                LOGGER.warning("No se completó la sesión de Arlo (%s).", type(exc).__name__)
                check.error = ConnectionError("No se pudo abrir la sesión de Arlo. Revise la instalación y la red.")
            self._logged_in = False
            if self._active_once and check.on_disconnect and not self._stop_thread:
                check.on_disconnect(check.error)
            return False

    def _auth_headers(self):
        headers = super()._auth_headers()
        if self._arlo.cfg.http_backend == "cloudscraper":
            # El cliente de Python 3.8 del visor no incluye Brotli ni Zstandard.
            headers["Accept-Encoding"] = "gzip, deflate"
        return headers

    def _headers(self):
        headers = super()._headers()
        if self._arlo.cfg.http_backend == "cloudscraper":
            headers["Accept-Encoding"] = "gzip, deflate"
        return headers

    def _auth(self):
        if self._token and self._user_id:
            self._token64 = to_b64(self._token)
            self._restoring = True
            try:
                if super()._validate():
                    self._validated = True
                    self._needs_pairing = False
                    return AuthResult.SUCCESS
            finally:
                self._restoring = False
        check = self.verification
        self._trusted_only = self._active_once or not check.allow_login
        self._trusted_start = False
        if self._trusted_only:
            # Tras suspensión o reinicio solo se renueva con una identidad ya
            # guardada. No se inicia un segundo factor en segundo plano.
            recent = self._last_renewal is not None and time.monotonic() - self._last_renewal < 1800
            trusted = self._token and self._user_id and any(not c.is_expired() for c in self._cookies)
            if not check.renew_trusted or not trusted or recent or not self._arlo.cfg.password:
                raise VerificationCancelled("Arlo necesita autorización. Pulse Reconectar para iniciar sesión.")
            self._last_renewal = time.monotonic()
            check.status("Renovando la sesión de esta PC de confianza…")
        else:
            check.status("Iniciando sesión en Arlo…")
        # Un fallo después del envío de la contraseña no debe habilitar un
        # segundo intento con un token parcial en la misma instancia.
        self._browser_auth_code = None
        check.started = check.confirmed = False
        return super()._auth()

    def _validate(self):
        # La validación de una sesión restaurada ya llegó del servidor en este intento.
        return self._validated or super()._validate()

    def _pair_auth_code(self):
        if self._validated:
            return True
        # Si falla el paso opcional de recordar la PC, el token ya está validado.
        self._save_session()
        return super()._pair_auth_code()

    def _request_tuple(self, path, method="GET", *args, **kwargs):
        endpoint = path.split("?", 1)[0]
        check = self.verification
        if check.error or self._stop_thread:
            return 503, None
        if self._trusted_only and endpoint in (AUTH_GET_FACTORS, AUTH_FINISH_PATH):
            raise VerificationCancelled("Arlo pide verificar esta PC. Pulse Reconectar para autorizarla.")
        if self._trusted_only and endpoint == AUTH_START_PATH and not self._trusted_start:
            raise VerificationCancelled("Arlo pide verificar esta PC. Pulse Reconectar para autorizarla.")
        code, body = super()._request_tuple(path, method, *args, **kwargs)
        if not self._is_logging_in or endpoint not in _STAGES or method == "OPTIONS":
            return code, body

        stage = _STAGES[endpoint]
        LOGGER.info("Arlo al %s: respuesta %s.", stage, code)
        if code in (403, 429):
            reason = "denegó el acceso" if code == 403 else "limitó los intentos"
            raise ArloTransientError(
                f"Arlo {reason} al {stage} ({code}). El visor hará una pausa.", blocked=True
            )
        if code >= 500 or code in (0, 408):
            message = f"Fallo de red o del servicio al {stage} ({code})."
            if check.started and not self._active_once and not check.confirmed:
                raise ConnectionError(message + " Pulse Reconectar para volver a verificar.")
            raise ArloTransientError(message)
        if endpoint == AUTH_VALIDATE_PATH:
            invalid = body is False or isinstance(body, dict) and body.get("valid") is False
            if self._restoring and (code in (400, 401) or invalid):
                # El servicio también devuelve 400 al validar sesiones antiguas.
                # Solo se permite iniciar otra si el usuario está presente.
                return 401, None
            if invalid:
                raise ConnectionError("Arlo no validó la sesión nueva. Revise la hora de la PC.")
        if endpoint == AUTH_GET_FACTORID:
            self._trusted_start = code == 200
            if code in (400, 401, 404):
                if self._trusted_only:
                    raise VerificationCancelled("Arlo pide verificar esta PC. Pulse Reconectar para autorizarla.")
                return code, body  # PC aún no recordada, consultar los factores disponibles.
        if endpoint == AUTH_PATH and code == 401:
            raise ConnectionError("Arlo rechazó el acceso (401). Revise el correo y la contraseña.")
        if endpoint == AUTH_START_PATH and self._trusted_start and code == 401:
            # La confianza venció. Conservar el identificador, sin repetir la contraseña.
            self._cookies.clear()
            self._save_cookies(self._cookies)
            raise ConnectionError("Arlo dejó de reconocer esta PC. Pulse Reconectar para verificarla.")
        if endpoint == AUTH_FINISH_PATH:
            if code == 200:
                check.confirmed = True
                check.status("Verificación aceptada. Abriendo la sesión…")
            elif check.factor == "push":
                if code in (400, 401, 409):
                    return code, body  # PyArlo consulta la misma aprobación, con un límite.
                raise ConnectionError(f"Arlo no confirmó la aprobación en el celular ({code}).")
            elif code in (400, 401, 422):
                raise ConnectionError(
                    f"Arlo no aceptó el código ({code}). Puede haber caducado. "
                    "Pulse Reconectar una vez y use el mensaje nuevo."
                )
        if code != 200 or body is None:
            raise ConnectionError(f"Arlo no pudo {stage} ({code}).")
        if endpoint == AUTH_GET_FACTORS:
            items = body.get("items", []) if isinstance(body, dict) else []
            supported = {str(item.get("factorType", "")).lower() for item in items}
            if check.factor not in supported:
                options = ", ".join(name for key, name in FACTOR_LABELS.items() if key in supported)
                hint = f"En Configuración elija {options}." if options else "Revise Arlo Secure."
                raise ConnectionError(f"Arlo no ofrece el método elegido. {hint}")
        if endpoint == AUTH_START_PATH and not self._trusted_start:
            check.started = True
            if check.factor == "push":
                check.status("Abra Arlo Secure en su celular y apruebe este inicio de sesión.")
        return code, body


def create_client(check: Verification, **options) -> pyaarlo.PyArlo:
    """Limita la adaptación a las dos fábricas de la versión fijada de PyArlo."""
    with _CREATE_LOCK:
        cfg, backend = pyaarlo.ArloCfg, pyaarlo.ArloBackEnd
        try:
            pyaarlo.ArloCfg, pyaarlo.ArloBackEnd = ViewerConfig, ViewerBackend
            return pyaarlo.PyArlo(
                verification=check,
                tfa_source="push" if check.factor == "push" else check,
                tfa_type=check.factor, tfa_delay=5, tfa_retries=24,
                **options,
            )
        finally:
            pyaarlo.ArloCfg, pyaarlo.ArloBackEnd = cfg, backend
