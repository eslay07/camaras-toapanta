"""Vista Arlo entre dos PC de la red local, sin compartir la sesión de Arlo."""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import re
import secrets
import threading
import time

import cv2
import numpy as np
import requests
from cryptography.fernet import Fernet, InvalidToken

PATH = "/api/v1/pc/frame"
KEYS = ("arlo1", "arlo2")
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
))
MAX_RESPONSE = 2_000_000


def local_address(value: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return any(ip in network for network in PRIVATE_NETWORKS)


def parse_address(value: str) -> str:
    host, sep, port = value.strip().partition(":")
    port = port if sep else "8765"
    if not local_address(host) or not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65535:
        raise ValueError("Escriba la IP local y el puerto de la PC principal.")
    return f"{host}:{int(port)}"


def new_key() -> str:
    code = secrets.token_hex(16).upper()
    return "-".join(code[i:i+4] for i in range(0, 32, 4))


def cipher(key: str) -> Fernet:
    raw = re.sub(r"[\s-]", "", key)
    if not re.fullmatch(r"[a-fA-F0-9]{32}", raw):
        raise ValueError("Copie los ocho grupos de la clave que muestra la PC principal.")
    digest = hashlib.sha256(b"Camaras Toapanta PC v1\0" + bytes.fromhex(raw)).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class SharedView:
    """Sirve solo imágenes recientes. La clave está separada del puente Android."""

    def __init__(self, key: str = ""):
        self._lock = threading.Lock()
        self._cipher = cipher(key) if key else None
        self._demand: dict[str, float] = {}
        self._frames: dict[str, tuple[float, np.ndarray]] = {}
        self._unavailable: set[str] = set()

    @property
    def enabled(self) -> bool:
        return self._cipher is not None

    def configure(self, key: str) -> None:
        with self._lock:
            self._cipher = cipher(key) if key else None
            self._frames.clear()
            self._demand.clear()
            self._unavailable.clear()

    def clear(self, key: str = "", unavailable: bool = False) -> None:
        with self._lock:
            if key:
                self._frames.pop(key, None)
                if unavailable and key in KEYS:
                    self._unavailable.add(key)
                else:
                    self._unavailable.discard(key)
            else:
                self._frames.clear()
                self._unavailable.clear()
                self._demand.clear()

    def requested(self) -> set[str]:
        now = time.monotonic()
        with self._lock:
            for key, last in tuple(self._demand.items()):
                if now - last > 8:
                    self._demand.pop(key, None)
                    self._frames.pop(key, None)
            return set(self._demand)

    def publish(self, key: str, frame: np.ndarray) -> None:
        with self._lock:
            self._unavailable.discard(key)
            if key in self._demand and self.enabled:
                self._frames[key] = (time.monotonic(), frame)

    def response(self, request: str, privacy: bool) -> bytes | None:
        session = self._cipher
        if session is None or not request or len(request) > 256:
            return None
        try:
            message = session.decrypt(request.encode("ascii"), ttl=180)
            key = message[:5].decode("ascii")
        except (InvalidToken, UnicodeError):
            return None
        if len(message) != 21 or key not in KEYS:
            return None
        with self._lock:
            if self._cipher is not session:
                return None
            if privacy:
                return session.encrypt(message + b"P")
            self._demand[key] = time.monotonic()
            if key in self._unavailable:
                return session.encrypt(message + b"U")
            item = self._frames.get(key)
        if not item or time.monotonic() - item[0] > 5:
            return session.encrypt(message + b"W")
        ok, jpeg = cv2.imencode(".jpg", item[1], [cv2.IMWRITE_JPEG_QUALITY, 78])
        with self._lock:
            if not ok or self._cipher is not session or key not in self._frames:
                return session.encrypt(message + b"W")
        return session.encrypt(message + b"V" + jpeg.tobytes())


class LinkClient:
    """Una lectura por cámara. No recibe URLs, cookies, contraseñas ni audio."""

    def __init__(self, address: str, key: str):
        self._address = parse_address(address)
        self._cipher = cipher(key)
        self._http = requests.Session()
        self._http.trust_env = False

    def read(self, key: str) -> tuple[str, np.ndarray | None]:
        if key not in KEYS:
            raise ValueError("Cámara no válida.")
        # El identificador aleatorio vincula la respuesta a esta petición.
        message = key.encode("ascii") + secrets.token_bytes(16)
        token = self._cipher.encrypt(message).decode("ascii")
        with self._http.get(
            f"http://{self._address}{PATH}", headers={"X-Visor-PC": token},
            timeout=(3, 5), allow_redirects=False, stream=True,
        ) as reply:
            if reply.status_code == 403:
                return "denied", None
            if reply.status_code != 200 or not 0 < int(reply.headers.get("Content-Length", 0)) <= MAX_RESPONSE:
                return "offline", None
            raw = reply.raw.read(MAX_RESPONSE + 1)
        try:
            content = self._cipher.decrypt(raw, ttl=180)
        except InvalidToken:
            return "denied", None
        if not content.startswith(message):
            return "denied", None
        status, payload = content[len(message):len(message)+1], content[len(message)+1:]
        if status == b"P":
            return "privacy", None
        if status == b"U":
            return "unavailable", None
        if status == b"V" and payload:
            frame = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is not None:
                return "online", frame
        return "waiting", None

    def close(self) -> None:
        self._http.close()
