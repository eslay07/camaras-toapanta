from __future__ import annotations

import math
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    (
        "rtsp_transport;tcp|stimeout;10000000|rw_timeout;10000000|"
        "threads;1|skip_frame;nonref"
    ),
)

import cv2
import imageio_ffmpeg
import numpy as np


DISPLAY_FPS = 6
MAX_FRAME_EDGE = 960
cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


@dataclass(frozen=True)
class VideoStatus:
    key: str
    level: str
    message: str


@dataclass(frozen=True)
class AudioStatus:
    key: str
    level: str
    message: str


class LatestFrame:
    def __init__(self) -> None:
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=1)

    def put(self, frame: np.ndarray) -> None:
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            pass

    def get(self) -> np.ndarray | None:
        try:
            return self._queue.get_nowait()
        except queue.Empty:
            return None


class SecureVideoCapture:
    """Lee RTSPS con el FFmpeg del visor, sin bloquear las aperturas de OpenCV."""

    def __init__(self, source: str, stop: threading.Event) -> None:
        self._stop = stop
        self._closed = threading.Event()
        self._expired = False
        self._deadline = time.monotonic() + 25
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin", "-hide_banner", "-loglevel", "error",
            "-threads", "1",
        ]
        if source.lower().startswith(("rtsps://", "rtsp://")):
            command.extend(["-rtsp_transport", "tcp"])
        # PPM delimita cada imagen, incluso si la cámara cambia de resolución.
        command.extend([
            "-i", source, "-an", "-sn", "-dn", "-threads", "1",
            "-vf", f"fps={DISPLAY_FPS},scale='min({MAX_FRAME_EDGE},iw)':-2:flags=fast_bilinear",
            "-c:v", "ppm", "-f", "image2pipe", "pipe:1",
        ])
        self._process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self._watch, name="Espera-RTSPS", daemon=True).start()

    def _watch(self) -> None:
        # En versiones antiguas de FFmpeg un read() de la tubería puede no volver.
        while not self._closed.wait(0.25):
            if self._stop.is_set() or time.monotonic() > self._deadline:
                self._expired = not self._stop.is_set()
                self.interrupt()
                break

    def interrupt(self) -> None:
        if self._process.poll() is None:
            try:
                self._process.terminate()
            except OSError:
                pass

    def isOpened(self) -> bool:
        return self._process.stdout is not None and self._process.poll() is None

    def failure_message(self, started: bool) -> str:
        # No mostrar stderr de FFmpeg. Puede incluir la dirección temporal de Arlo.
        if self._expired:
            return "Video sin imágenes durante 15 s." if started else "Sin primera imagen después de 25 s."
        if self._process.poll() is not None:
            return "Se cerró la transmisión de video." if started else "Se cerró la transmisión sin entregar video."
        return "No se pudo leer la imagen de video."

    def read(self) -> tuple[bool, np.ndarray | None]:
        stream = self._process.stdout
        if stream is None or stream.readline(4) != b"P6\n":
            return False, None
        size = stream.readline(32).split()
        if len(size) != 2 or stream.readline(5) != b"255\n":
            return False, None
        width, height = map(int, size)
        if not (0 < width <= MAX_FRAME_EDGE and 0 < height <= 4096):
            return False, None
        data = stream.read(width * height * 3)
        if len(data) != width * height * 3:
            return False, None
        self._deadline = time.monotonic() + 15
        rgb = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)
        return True, cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    def release(self) -> None:
        self._closed.set()
        self.interrupt()
        if self._process.stdout:
            self._process.stdout.close()
        try:
            self._process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()


class VideoWorker:
    """Lee un stream en segundo plano y conserva solamente el cuadro más nuevo."""

    def __init__(
        self,
        key: str,
        source_factory: Callable[[], str],
        status_callback: Callable[[VideoStatus], None],
    ) -> None:
        self.key = key
        self.frames = LatestFrame()
        self._secure_capture: SecureVideoCapture | None = None
        self._source_factory = source_factory
        self._status_callback = status_callback
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"Video-{key}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()
        capture = self._secure_capture
        if capture:
            capture.interrupt()

    def stop(self) -> None:
        self.request_stop()
        if self._thread.is_alive():
            self._thread.join(timeout=3)

    def _status(self, level: str, message: str) -> None:
        self._status_callback(VideoStatus(self.key, level, message))

    def _wait(self, seconds: float) -> bool:
        return self._stop.wait(seconds)

    def _open(self, source: str) -> cv2.VideoCapture | SecureVideoCapture:
        if source.lower().startswith("rtsps://"):
            self._secure_capture = SecureVideoCapture(source, self._stop)
            return self._secure_capture
        try:
            base_params = [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 15_000,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, 12_000,
            ]
            return cv2.VideoCapture(source, cv2.CAP_FFMPEG, base_params)
        except (AttributeError, TypeError):
            fallback = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
            fallback.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return fallback

    def _run(self) -> None:
        retry = 0
        while not self._stop.is_set():
            capture: cv2.VideoCapture | SecureVideoCapture | None = None
            first_frame = None
            frame_count = 0
            last_publish = 0.0
            try:
                self._status("waiting", "Solicitando video…")
                source = self._source_factory()
                if not source:
                    raise ValueError("No hay una dirección de video configurada.")

                if self._stop.is_set():
                    break
                capture = self._open(source)
                if not capture.isOpened():
                    raise ConnectionError("No se pudo abrir el stream.")

                failures = 0
                while not self._stop.is_set():
                    ok, frame = capture.read()
                    if not ok or frame is None:
                        if isinstance(capture, SecureVideoCapture):
                            # EOF o una imagen PPM incompleta: la tubería no se puede reutilizar.
                            raise ConnectionError(capture.failure_message(first_frame is not None))
                        failures += 1
                        if failures >= 4:
                            raise ConnectionError("El stream dejó de responder.")
                        if self._wait(0.15):
                            break
                        continue

                    failures = 0
                    now = time.monotonic()
                    if isinstance(capture, SecureVideoCapture) or now - last_publish >= 1 / DISPLAY_FPS:
                        height, width = frame.shape[:2]
                        longest = max(width, height)
                        if longest > MAX_FRAME_EDGE:
                            scale = MAX_FRAME_EDGE / longest
                            frame = cv2.resize(
                                frame,
                                (max(1, int(width * scale)), max(1, int(height * scale))),
                                interpolation=cv2.INTER_AREA,
                            )
                        self.frames.put(frame)
                        frame_count += 1
                        if first_frame is None:
                            first_frame = now
                            self._status("online", "EN VIVO")
                        elif now - first_frame >= 30:
                            retry = 0
                        last_publish = now
            except Exception as exc:
                if capture is not None:
                    capture.release()
                    capture = None
                if self._stop.is_set():
                    break
                retry += 1
                # Las URL de video pueden caducar con la sesión de Arlo todavía válida.
                # Un corte breve no debe acumular la espera de una cámara sin señal.
                delay = min(4 + retry * 2, 20)
                if self.key.startswith("arlo") and first_frame is not None:
                    if last_publish - first_frame >= 30:
                        delay = 1
                    elif frame_count >= 8:
                        retry = 0
                        delay = 4
                delay = int(getattr(exc, "retry_after", delay))
                message = str(exc).strip() or "Conexión interrumpida."
                if getattr(self._source_factory, "unavailable", False):
                    message = "Arlo indica que la cámara está desconectada."
                    delay = max(delay, 60)
                self._status("error", f"{message} Reintento en {delay} s.")
                invalidate = getattr(self._source_factory, "invalidate", None)
                if callable(invalidate):
                    try:
                        invalidate()
                    except Exception:
                        pass
                if self._wait(delay):
                    break
            finally:
                self._secure_capture = None
                if capture is not None:
                    capture.release()

        self._status("off", "Detenida")


class AudioWorker:
    """Reproduce únicamente el audio de la cámara principal."""

    SAMPLE_RATE = 16_000
    CHUNK_BYTES = 3_200

    def __init__(
        self,
        key: str,
        source_factory: Callable[[], str],
        status_callback: Callable[[AudioStatus], None],
    ) -> None:
        self.key = key
        self._source_factory = source_factory
        self._status_callback = status_callback
        self._stop = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._thread = threading.Thread(
            target=self._run,
            name=f"Audio-{key}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def stop(self) -> None:
        self.request_stop()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def _status(self, level: str, message: str) -> None:
        self._status_callback(AudioStatus(self.key, level, message))

    @staticmethod
    def _hidden_startup() -> subprocess.STARTUPINFO | None:
        if os.name != "nt":
            return None
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return startup

    def _command(self, source: str) -> list[str]:
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
        ]
        if source.lower().startswith(("rtsp://", "rtsps://")):
            command.extend(["-rtsp_transport", "tcp"])
        command.extend(
            [
                "-i",
                source,
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ac",
                "1",
                "-ar",
                str(self.SAMPLE_RATE),
                "-f",
                "s16le",
                "pipe:1",
            ]
        )
        return command

    def _run(self) -> None:
        retry = 0
        while not self._stop.is_set():
            process: subprocess.Popen[bytes] | None = None
            try:
                self._status("waiting", "Conectando audio…")
                source = self._source_factory()
                if not source:
                    raise ValueError("La cámara no entregó audio.")
                creationflags = (
                    subprocess.CREATE_NO_WINDOW
                    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW")
                    else 0
                )
                process = subprocess.Popen(
                    self._command(source),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    startupinfo=self._hidden_startup(),
                    creationflags=creationflags,
                )
                self._process = process
                if process.stdout is None:
                    raise RuntimeError("No se pudo abrir la salida de audio.")

                # Importación diferida: si el equipo no tiene salida de audio
                # (PortAudio), el video sigue funcionando.
                import sounddevice as sd

                with sd.RawOutputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=self.CHUNK_BYTES // 2,
                    latency="low",
                ) as output:
                    retry = 0
                    self._status("online", "Audio activo")
                    while not self._stop.is_set():
                        chunk = process.stdout.read(self.CHUNK_BYTES)
                        if not chunk:
                            raise ConnectionError(
                                "La cámara no tiene audio disponible."
                            )
                        output.write(chunk)
            except Exception as exc:
                if self._stop.is_set():
                    break
                if "portaudio" in str(exc).lower():
                    # Sin la biblioteca de sonido no sirve reintentar.
                    self._status("off", "Audio no disponible en este equipo")
                    return
                retry += 1
                delay = int(getattr(exc, "retry_after", min(5 + retry * 3, 30)))
                message = str(exc).strip() or "Audio interrumpido."
                self._status("error", f"{message} Reintento en {delay} s.")
                if self._stop.wait(delay):
                    break
            finally:
                self._process = None
                if process is not None and process.poll() is None:
                    try:
                        process.terminate()
                        process.wait(timeout=1)
                    except (OSError, subprocess.TimeoutExpired):
                        try:
                            process.kill()
                        except OSError:
                            pass

        self._status("off", "Audio apagado")


class DemoWorker:
    """Genera video sintético para comprobar la interfaz sin usar cámaras."""

    COLORS = {
        "arlo1": (50, 117, 92),
        "arlo2": (94, 86, 45),
        "generica": (80, 62, 119),
    }

    def __init__(
        self,
        key: str,
        title: str,
        status_callback: Callable[[VideoStatus], None],
    ) -> None:
        self.key = key
        self.title = title
        self.frames = LatestFrame()
        self._status_callback = status_callback
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"Demo-{key}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self) -> None:
        self.request_stop()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def _scene(self, width: int, height: int, tick: int, label: str, base: np.ndarray) -> np.ndarray:
        y = np.linspace(0, 1, height, dtype=np.float32)[:, None, None]
        shade = 0.55 + 0.45 * y
        frame = np.broadcast_to(base, (height, width, 3)).copy()
        frame = np.clip(frame.astype(np.float32) * shade, 0, 255).astype(np.uint8)
        size = max(40, height // 5)
        x = int((math.sin(tick / 22) + 1) * (width - size) / 2)
        top = height // 2
        cv2.rectangle(frame, (x, top), (x + size, top + size), (219, 225, 230), -1)
        cv2.circle(frame, (x + size // 2, top - size // 3), size // 3, (219, 225, 230), -1)
        scale = max(0.5, width / 960 * 1.2)
        cv2.putText(frame, label, (int(24 * scale), int(52 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX, scale, (245, 247, 250), 2, cv2.LINE_AA)
        cv2.putText(frame, datetime.now().strftime("%d/%m/%Y  %H:%M:%S"),
                    (int(24 * scale), height - int(22 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX, scale * 0.6, (245, 247, 250), 2, cv2.LINE_AA)
        return frame

    def _run(self) -> None:
        self._status_callback(VideoStatus(self.key, "online", "DEMO EN VIVO"))
        tick = 0
        base = np.array(self.COLORS.get(self.key, (65, 65, 65)), dtype=np.uint8)
        safe_title = self.title.replace(" · ", " - ")
        while not self._stop.wait(1 / DISPLAY_FPS):
            if self.key == "generica":
                # Igual que la cámara real: dos lentes apiladas en 640 × 720.
                upper = self._scene(640, 360, tick, safe_title + " - lente 1", base)
                lower = self._scene(640, 360, tick + 40, safe_title + " - lente 2", base[::-1].copy())
                frame = np.vstack((upper, lower))
            else:
                frame = self._scene(960, 540, tick, safe_title, base)
            self.frames.put(frame)
            tick += 1

        self._status_callback(VideoStatus(self.key, "off", "Detenida"))
