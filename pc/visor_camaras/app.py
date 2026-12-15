from __future__ import annotations

import argparse
import ctypes
import logging
import os
import queue
import re
import threading
import time
import tkinter as tk
from dataclasses import dataclass, replace
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable
from urllib.parse import urlsplit

import numpy as np
from PIL import Image, ImageGrab, ImageTk

from .autenticacion import FACTOR_LABELS, ArloTransientError, VerificationCancelled, normalize_code
from .configuracion import (
    AppConfig,
    ArloConfig,
    GENERIC_LIGHT_URL,
    GENERIC_MAIN_URLS,
    GenericaConfig,
    SecretStore,
    load_config,
    save_config,
)
from .servicios import (
    ArloCameraInfo,
    ArloSession,
    OnvifPtzController,
    StreamSpec,
    add_url_credentials,
    configure_logging,
    strip_url_credentials,
)
from . import __version__
from . import actualizaciones
from .presentacion import (
    MODE_FIT, MODE_LABELS, compose, next_mode, normalize_mode, stack_arlo_pair,
)
from .puente_android import AndroidBridge
from .enlace_pc import new_key
from .video import AudioStatus, AudioWorker, DemoWorker, VideoStatus, VideoWorker


BG = "#0A0F16"
SURFACE = "#121A24"
SURFACE_2 = "#182330"
BORDER = "#263445"
TEXT = "#F4F7FA"
MUTED = "#93A4B7"
ACCENT = "#36D399"
WARNING = "#FBBF5A"
DANGER = "#FB7185"
BLUE = "#6EA8FE"
APP_NAME = "Cámaras Toapanta"
AUTHOR = "Jimmy Toapanta"
LOGGER = logging.getLogger(__name__)
CAMERA_KEYS = ("arlo1", "arlo2", "generica")
VIEW_LABELS = {
    "single": "1 cámara",
    "dual": "2 cámaras",
    "three": "3 cámaras",
}


class SingleInstance:
    """Impide dos sesiones Arlo simultáneas del mismo visor en Windows."""

    def __init__(self) -> None:
        self._handle: int | None = None
        self._kernel32: Any = None
        self.already_running = False
        if os.name != "nt":
            return

        from ctypes import wintypes

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_mutex = self._kernel32.CreateMutexW
        create_mutex.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        create_mutex.restype = wintypes.HANDLE
        handle = create_mutex(
            None,
            False,
            "Local\\CamarasToapanta_JimmyToapanta",
        )
        if not handle:
            return
        self._handle = handle
        self.already_running = ctypes.get_last_error() == 183

    def close(self) -> None:
        if self._handle and self._kernel32 is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


@dataclass
class LoginValues:
    config: AppConfig
    arlo_password: str
    generic_password: str


@dataclass
class SecondFactorRequest:
    prompt: str
    event: threading.Event
    result: str = ""


class VerificationDialog(simpledialog.Dialog):
    """Confirma el código localmente antes de enviarlo una sola vez."""

    def __init__(self, parent: tk.Misc, prompt: str) -> None:
        self.prompt = prompt
        super().__init__(parent, "Verificación de Arlo")

    def body(self, parent: tk.Frame) -> tk.Entry:
        self.configure(bg=SURFACE)
        parent.configure(bg=SURFACE, padx=16, pady=10)
        tk.Label(parent, text="Código de Arlo", bg=SURFACE, fg=TEXT,
                 font=("Segoe UI Semibold", 15)).pack(anchor="w")
        tk.Label(parent, text=self.prompt, bg=SURFACE, fg=TEXT, wraplength=340,
                 justify="left", font=("Segoe UI", 10)).pack(anchor="w", pady=(6, 12))
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x")
        self._value = tk.StringVar(master=self)
        self._entry = tk.Entry(row, textvariable=self._value, width=13, show="*",
                               bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat",
                               highlightthickness=1, highlightbackground=BORDER,
                               highlightcolor=ACCENT, justify="center", font=("Consolas", 17))
        self._entry.pack(side="left", ipady=6)
        self._visible = tk.BooleanVar(master=self)
        tk.Checkbutton(row, variable=self._visible, text="Ver código",
                       command=lambda: self._entry.configure(show="" if self._visible.get() else "*"),
                       selectcolor=BG, bg=SURFACE, fg=TEXT, activebackground=SURFACE,
                       activeforeground=TEXT, font=("Segoe UI", 10)).pack(side="left", padx=12)
        self._hint = tk.Label(parent, bg=SURFACE, fg=MUTED, justify="left",
                              font=("Segoe UI", 9), wraplength=340, height=2, anchor="w")
        self._hint.pack(fill="x", pady=(5, 0))
        return self._entry

    def buttonbox(self) -> None:
        row = tk.Frame(self, bg=SURFACE)
        row.pack(fill="x", padx=21, pady=(0, 18))
        self._confirm = tk.Button(row, text="Confirmar código", command=self.ok,
                                  bg=ACCENT, fg=BG, padx=12, pady=6, relief="flat",
                                  disabledforeground=MUTED, font=("Segoe UI Semibold", 10))
        self._confirm.pack(side="right")
        tk.Button(row, text="Cancelar", command=self.cancel, bg=SURFACE_2, fg=TEXT,
                  padx=12, pady=6, relief="flat", font=("Segoe UI", 10)).pack(side="right", padx=8)
        self.bind("<Return>", self.ok)
        self.bind("<KP_Enter>", self.ok)
        self.bind("<Escape>", self.cancel)
        self._value.trace_add("write", self._check)
        self._check()

    def _check(self, *_args: object) -> None:
        raw = self._value.get()
        valid = bool(normalize_code(raw))
        self._confirm.configure(state="normal" if valid else "disabled", bg=ACCENT if valid else SURFACE_2)
        if valid:
            self._hint.configure(text="Seis dígitos listos para confirmar.", fg=ACCENT)
        elif raw:
            self._hint.configure(text="Complete los seis dígitos del mismo mensaje. Aún no se envió.", fg=WARNING)
        else:
            self._hint.configure(text="Puede pegar el código con espacios o guiones.", fg=MUTED)

    def validate(self) -> bool:
        return bool(normalize_code(self._value.get()))

    def apply(self) -> None:
        self.result = normalize_code(self._value.get())
        self._value.set("")


class SetupDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        config: AppConfig,
        secrets: SecretStore,
    ) -> None:
        super().__init__(parent)
        self.title(f"Configuración · {APP_NAME}")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.result: LoginValues | None = None

        self._previous_config = config
        self._secrets = secrets
        self._vars: dict[str, tk.Variable] = {
            "arlo_user": tk.StringVar(value=config.arlo.usuario),
            "arlo_password": tk.StringVar(
                value=secrets.get("arlo", config.arlo.usuario)
            ),
            "tfa": tk.StringVar(value=FACTOR_LABELS.get(config.arlo.segundo_factor, FACTOR_LABELS["email"])),
            "generic_name": tk.StringVar(value=config.generica.nombre),
            "generic_url": tk.StringVar(
                value=config.generica.url
            ),
            "generic_user": tk.StringVar(value=config.generica.usuario),
            "generic_password": tk.StringVar(
                value=secrets.get("generica", config.generica.url)
            ),
            "save_passwords": tk.BooleanVar(value=config.guardar_claves),
            "fullscreen": tk.BooleanVar(value=config.pantalla_completa),
        }
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())
        self.bind("<Return>", lambda _event: self._save())

        self.update_idletasks()
        x = parent.winfo_rootx() + max(20, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(20, (parent.winfo_height() - self.winfo_height()) // 2)
        x = max(0, min(x, self.winfo_screenwidth() - self.winfo_width() - 14))
        y = max(0, min(y, self.winfo_screenheight() - self.winfo_height() - 70))
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        self._entries["arlo_user"].focus_set()

    def _label(
        self,
        parent: tk.Misc,
        text: str,
        row: int,
        column: int = 0,
        columnspan: int = 1,
        color: str = MUTED,
        font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 9),
    ) -> tk.Label:
        label = tk.Label(parent, text=text, bg=SURFACE, fg=color, font=font, anchor="w")
        label.grid(
            row=row,
            column=column,
            columnspan=columnspan,
            sticky="ew",
            padx=18,
            pady=(7, 2),
        )
        return label

    def _entry(
        self,
        parent: tk.Misc,
        name: str,
        row: int,
        show: str | None = None,
    ) -> tk.Entry:
        entry = tk.Entry(
            parent,
            textvariable=self._vars[name],
            show=show or "",
            bg="#0E1620",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=("Segoe UI", 10),
        )
        entry.grid(row=row, column=0, columnspan=2, sticky="ew", padx=18, ipady=8)
        return entry

    def _section_title(self, parent: tk.Misc, text: str, row: int) -> None:
        tk.Label(
            parent,
            text=text,
            bg=SURFACE,
            fg=TEXT,
            font=("Segoe UI Semibold", 13),
            anchor="w",
        ).grid(row=row, column=0, columnspan=2, sticky="ew", padx=18, pady=(16, 4))

    def _build(self) -> None:
        compact = self.winfo_screenwidth() < 900 or self.winfo_screenheight() < 680
        card = tk.Frame(
            self,
            bg=SURFACE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        card.pack(padx=10 if compact else 18, pady=8 if compact else 18, fill="both", expand=True)
        card.grid_columnconfigure(0, weight=1)

        tk.Label(
            card,
            text=f"Configurar {APP_NAME}",
            bg=SURFACE,
            fg=TEXT,
            font=("Segoe UI Semibold", 18),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 0))
        tk.Label(
            card,
            text=(
                "Arlo se detecta mediante su cuenta; la genérica necesita una dirección "
                "RTSP, RTSPS, HTTP o HTTPS."
            ),
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=670 if compact else 790,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(3, 8))

        columns = tk.Frame(card, bg=SURFACE)
        columns.grid(row=2, column=0, sticky="nsew", padx=9)
        columns.grid_columnconfigure(0, weight=1, uniform="setup", minsize=345 if compact else 390)
        columns.grid_columnconfigure(1, weight=1, uniform="setup", minsize=345 if compact else 390)
        left = tk.Frame(columns, bg=SURFACE)
        right = tk.Frame(columns, bg=SURFACE)
        left.grid(row=0, column=0, sticky="nsew", padx=9)
        right.grid(row=0, column=1, sticky="nsew", padx=9)
        left.grid_columnconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)

        def heading(parent: tk.Misc, text: str, row: int) -> None:
            tk.Label(
                parent,
                text=text,
                bg=SURFACE,
                fg=TEXT,
                font=("Segoe UI Semibold", 13),
                anchor="w",
            ).grid(row=row, column=0, sticky="ew", pady=(6, 8))

        def label(parent: tk.Misc, text: str, row: int) -> None:
            tk.Label(
                parent,
                text=text,
                bg=SURFACE,
                fg=MUTED,
                font=("Segoe UI", 9),
                anchor="w",
            ).grid(row=row, column=0, sticky="ew", pady=(5, 2))

        def entry(
            parent: tk.Misc,
            name: str,
            row: int,
            show: str = "",
        ) -> tk.Entry:
            widget = tk.Entry(
                parent,
                textvariable=self._vars[name],
                show=show,
                bg="#0E1620",
                fg=TEXT,
                insertbackground=TEXT,
                relief="flat",
                highlightthickness=1,
                highlightbackground=BORDER,
                highlightcolor=ACCENT,
                font=("Segoe UI", 10),
            )
            widget.grid(row=row, column=0, sticky="ew", ipady=3 if compact else 7)
            return widget

        self._entries = {}
        heading(left, "Dos cámaras Arlo Pro (H8)", 0)
        label(left, "Correo de la cuenta Arlo", 1)
        self._entries["arlo_user"] = entry(left, "arlo_user", 2)
        label(left, "Contraseña de Arlo", 3)
        self._entries["arlo_password"] = entry(left, "arlo_password", 4, show="●")
        label(left, "Verificar esta PC con Arlo", 5)
        tfa = ttk.Combobox(
            left,
            textvariable=self._vars["tfa"],
            values=tuple(FACTOR_LABELS.values()),
            state="readonly",
            width=15,
            font=("Segoe UI", 10),
        )
        tfa.grid(row=6, column=0, sticky="ew", ipady=4)
        tk.Label(
            left,
            text="Elija un método activo en su cuenta Arlo.",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=360,
        ).grid(row=7, column=0, sticky="ew", pady=(4, 0))

        heading(right, "Cámara genérica", 0)
        label(right, "Nombre visible", 1)
        self._entries["generic_name"] = entry(right, "generic_name", 2)
        label(right, "Dirección de video local", 3)
        self._entries["generic_url"] = entry(right, "generic_url", 4)
        tk.Label(
            right,
            text="Escriba la URL RTSP con la dirección IP real de su cámara.",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=5, column=0, sticky="ew", pady=(2, 0))
        label(right, "Usuario de la cámara (opcional)", 6)
        self._entries["generic_user"] = entry(right, "generic_user", 7)
        label(right, "Contraseña de la cámara (opcional)", 8)
        self._entries["generic_password"] = entry(
            right, "generic_password", 9, show="●"
        )

        options = tk.Frame(card, bg=SURFACE)
        options.grid(row=3, column=0, sticky="ew", padx=14, pady=(12, 4))
        tk.Checkbutton(
            options,
            text="Guardar contraseñas en Windows",
            variable=self._vars["save_passwords"],
            bg=SURFACE,
            fg=TEXT,
            activebackground=SURFACE,
            activeforeground=TEXT,
            selectcolor="#0E1620",
            font=("Segoe UI", 9),
        ).pack(side="left")
        tk.Checkbutton(
            options,
            text="Abrir en pantalla completa",
            variable=self._vars["fullscreen"],
            bg=SURFACE,
            fg=TEXT,
            activebackground=SURFACE,
            activeforeground=TEXT,
            selectcolor="#0E1620",
            font=("Segoe UI", 9),
        ).pack(side="right")

        buttons = tk.Frame(card, bg=SURFACE)
        buttons.grid(row=4, column=0, sticky="e", padx=18, pady=(8, 18))
        tk.Button(
            buttons,
            text="Cancelar",
            command=self._cancel,
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 10),
            padx=18,
            pady=8,
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            buttons,
            text="Guardar y conectar",
            command=self._save,
            bg=ACCENT,
            fg="#052319",
            activebackground="#59E0AD",
            activeforeground="#052319",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 10),
            padx=18,
            pady=8,
        ).pack(side="left")

    def _save(self) -> None:
        arlo_user = str(self._vars["arlo_user"].get()).strip()
        arlo_password = str(self._vars["arlo_password"].get())
        generic_url_raw = str(self._vars["generic_url"].get()).strip()
        generic_user = str(self._vars["generic_user"].get()).strip()
        generic_password = str(self._vars["generic_password"].get())

        clean_url, pasted_user, pasted_password = strip_url_credentials(generic_url_raw)
        if clean_url in GENERIC_MAIN_URLS:
            clean_url = GENERIC_LIGHT_URL
        generic_user = generic_user or pasted_user
        generic_password = generic_password or pasted_password

        if clean_url:
            parsed = urlsplit(clean_url)
            if parsed.scheme.lower() not in {"rtsp", "rtsps", "http", "https"}:
                messagebox.showerror(
                    "Dirección no válida",
                    "La cámara genérica debe usar RTSP, RTSPS, HTTP o HTTPS.",
                    parent=self,
                )
                return
            if parsed.hostname == "192.0.2.10":
                messagebox.showerror(
                    "Dirección de ejemplo",
                    "Sustituya 192.0.2.10 por la dirección IP real de su cámara.",
                    parent=self,
                )
                return
            if not parsed.hostname:
                messagebox.showerror(
                    "Dirección incompleta",
                    "Escriba una dirección con IP o nombre de red.",
                    parent=self,
                )
                return

        if not arlo_user and not clean_url:
            messagebox.showerror(
                "Falta configuración",
                "Configure la cuenta Arlo, la cámara genérica o ambas.",
                parent=self,
            )
            return
        if arlo_user and not arlo_password:
            messagebox.showerror(
                "Falta contraseña",
                "Escriba la contraseña de la cuenta Arlo.",
                parent=self,
            )
            return

        save_passwords = bool(self._vars["save_passwords"].get())
        # replace() conserva ajustes que este formulario no muestra
        # (vista, ajuste de video, código del puente, actualizaciones…).
        config = replace(
            self._previous_config,
            arlo=ArloConfig(
                usuario=arlo_user,
                segundo_factor=next(
                    key for key, label in FACTOR_LABELS.items() if label == self._vars["tfa"].get()
                ),
                nombres_camaras=self._previous_config.arlo.nombres_camaras,
            ),
            generica=GenericaConfig(
                nombre=str(self._vars["generic_name"].get()).strip()
                or "Cámara genérica",
                url=clean_url,
                usuario=generic_user,
            ),
            guardar_claves=save_passwords,
            pantalla_completa=bool(self._vars["fullscreen"].get()),
        )

        old = self._previous_config
        if old.arlo.usuario != arlo_user:
            config.compartir_arlo_pc = False
            config.arlo_device_id = ""
            config.arlo.nombres_camaras = []
        if save_passwords:
            failed = []
            if arlo_user and arlo_password and not self._secrets.set("arlo", arlo_user, arlo_password):
                failed.append("Arlo")
            if clean_url and generic_password and not self._secrets.set("generica", clean_url, generic_password):
                failed.append("la cámara genérica")
            if failed:
                messagebox.showwarning(
                    "Guardar contraseñas",
                    "Windows no pudo recordar la contraseña de " + " y ".join(failed)
                    + ". Se usará durante esta sesión.",
                    parent=self,
                )
        else:
            self._secrets.delete("arlo", old.arlo.usuario)
            self._secrets.delete("arlo", arlo_user)
            self._secrets.delete("generica", old.generica.url)
            self._secrets.delete("generica", clean_url)

        save_config(config)
        self.result = LoginValues(config, arlo_password, generic_password)
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


class CameraPanel(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        fullscreen_action: Callable[[], None] | None = None,
        dual_lens: bool = False,
        mode_provider: Callable[[], str] | None = None,
        cycle_mode_action: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            parent,
            bg=SURFACE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self._photo: ImageTk.PhotoImage | None = None
        self._last_frame: np.ndarray | None = None
        self._dual_lens = dual_lens
        self._mode_provider = mode_provider or (lambda: MODE_FIT)
        # El tamaño lo decide la cuadrícula. El último fotograma no debe
        # agrandar la celda al cambiar de vista o salir de pantalla completa.
        self.pack_propagate(False)
        self._render_pending = False

        self._header = tk.Frame(self, bg=SURFACE_2, height=48)
        self._header.pack(fill="x")
        self._header.pack_propagate(False)
        self._dot = tk.Label(
            self._header,
            text="●",
            bg=SURFACE_2,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self._dot.pack(side="left", padx=(14, 7))
        self._title = tk.Label(
            self._header,
            text=title,
            bg=SURFACE_2,
            fg=TEXT,
            font=("Segoe UI Semibold", 11),
            anchor="w",
        )
        self._title.pack(side="left")
        self._detail = tk.Label(
            self._header,
            text="",
            bg=SURFACE_2,
            fg=MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self._fullscreen_button = tk.Button(
            self._header,
            text="↗",
            command=fullscreen_action,
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 13),
            width=3,
        )
        self._fullscreen_button.pack(side="right", padx=(2, 6), pady=5)
        self._status = tk.Label(
            self._header,
            text="SIN CONECTAR",
            bg=SURFACE_2,
            fg=MUTED,
            font=("Segoe UI Semibold", 8),
            anchor="e",
        )
        self._status.pack(side="right", padx=(8, 4))
        self._detail.pack(side="left", padx=(10, 0))

        self._display = tk.Label(
            self,
            text="Esperando configuración",
            bg="#05080D",
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            fg=MUTED,
            font=("Segoe UI", 12),
            anchor="center",
        )
        self._display.pack(fill="both", expand=True)
        self._display.bind("<Configure>", self._on_resize)
        if fullscreen_action is not None:
            self._display.bind("<Double-Button-1>", lambda _event: fullscreen_action())
        if cycle_mode_action is not None:
            # Clic derecho: cambia el ajuste (Llenar / Completa / Estirar).
            self._display.bind("<Button-3>", lambda _event: cycle_mode_action())

    def set_focus_mode(self, enabled: bool) -> None:
        # Reservar toda la celda al video, sin tapar sus bordes.
        if enabled:
            self._header.pack_forget()
            self.configure(highlightthickness=0)
        else:
            self.configure(highlightthickness=1)
            if not self._header.winfo_manager():
                self._header.pack(fill="x", before=self._display)
        self.refresh()

    def refresh(self) -> None:
        if self._last_frame is not None and not self._render_pending:
            self._render_pending = True
            self.after_idle(self._render_last)

    def _render_last(self) -> None:
        self._render_pending = False
        if self._last_frame is not None:
            self._render(self._last_frame)

    def configure_camera(self, title: str, detail: str = "") -> None:
        self._title.configure(text=title)
        self._detail.configure(text=detail)

    def set_status(self, level: str, message: str) -> None:
        color = {
            "online": ACCENT,
            "waiting": WARNING,
            "error": DANGER,
            "off": MUTED,
        }.get(level, MUTED)
        self._dot.configure(fg=color)
        self._status.configure(text=message.upper(), fg=color)
        if self._last_frame is None:
            self._display.configure(text=message)

    def set_frame(self, frame: np.ndarray) -> None:
        self._last_frame = frame
        self._render(frame)

    def clear(self, text: str = "Esperando conexión") -> None:
        self._last_frame = None
        self._photo = None
        # Los mensajes largos (diagnóstico de Arlo) se ajustan al panel.
        wrap = max(240, self._display.winfo_width() - 60)
        self._display.configure(image="", text=text, wraplength=wrap, justify="center")

    def _on_resize(self, _event: tk.Event[Any]) -> None:
        self.refresh()

    def _render(self, frame: np.ndarray) -> None:
        width = self._display.winfo_width()
        height = self._display.winfo_height()
        if width < 60 or height < 60:
            return
        canvas = compose(
            frame,
            width,
            height,
            self._mode_provider(),
            dual=self._dual_lens,
        )
        self._photo = ImageTk.PhotoImage(canvas)
        self._display.configure(image=self._photo, text="")


class SecurityApp:
    def __init__(
        self,
        root: tk.Tk,
        demo: bool = False,
        close_after: float = 0,
        screenshot_path: str = "",
    ) -> None:
        self.root = root
        self.demo = demo
        self.close_after = close_after
        self.config = load_config()
        self.secrets = SecretStore()
        if self.config.generica.url == GENERIC_LIGHT_URL:
            current_secret = self.secrets.get("generica", GENERIC_LIGHT_URL)
            if not current_secret:
                for legacy_url in GENERIC_MAIN_URLS:
                    legacy_secret = self.secrets.get("generica", legacy_url)
                    if legacy_secret:
                        self.secrets.set(
                            "generica",
                            GENERIC_LIGHT_URL,
                            legacy_secret,
                        )
                        break
            save_config(self.config)
        self.arlo = ArloSession()
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.workers: dict[str, VideoWorker | DemoWorker] = {}
        self.stream_specs: dict[str, StreamSpec] = {}
        self.demo_titles: dict[str, str] = {}
        self.audio_worker: AudioWorker | None = None
        self.ptz: OnvifPtzController | None = None
        self._privacy_active = bool(self.config.privacidad)
        self._reactivate_arlo_pending = False
        self._camera_fullscreen_key: str | None = None
        self._global_fullscreen = False
        self._multi_fit_mode = MODE_FIT
        self.android_bridge = AndroidBridge(
            lambda: self.stream_specs,
            self.config.android_codigo,
            self.config.android_puerto,
            privacy=self._privacy_active,
            privacy_callback=lambda enabled: self.events.put(
                ("privacy_request", bool(enabled))
            ),
        )
        self._shared_keys: set[str] = set()
        self._bridge_address = ""
        if self.config.compartir_arlo_pc and not self.demo:
            try:
                self.android_bridge.shared.configure(self.secrets.get("enlace-pc", "principal"))
            except ValueError:
                LOGGER.warning("Se requiere una clave de enlace local nueva.")
        self._ptz_queue: queue.Queue[tuple[str, tuple[float, ...]] | None] = queue.Queue()
        self._last_video_status: dict[str, tuple[str, str]] = {}
        self._closing = threading.Event()
        self._connecting = False
        self._force_arlo_login = False
        self._update_busy = False
        self._connect_after_update_check = False
        self._arlo_retry_job: str | None = None
        self._arlo_retry_delay = 15
        self._arlo_password = ""
        self._generic_password = ""
        self.camera_labels = {
            "arlo1": (
                f"Arlo · {self.config.arlo.nombres_camaras[0]}"
                if len(self.config.arlo.nombres_camaras) > 0
                else "Arlo 1"
            ),
            "arlo2": (
                f"Arlo · {self.config.arlo.nombres_camaras[1]}"
                if len(self.config.arlo.nombres_camaras) > 1
                else "Arlo 2"
            ),
            "generica": f"Genérica · {self.config.generica.nombre}",
        }
        self._view_var = tk.StringVar(
            value=VIEW_LABELS.get(self.config.vista, VIEW_LABELS["three"])
        )
        self._primary_var = tk.StringVar(
            value=self.camera_labels[self.config.camara_principal]
        )
        self._secondary_var = tk.StringVar(
            value=self.camera_labels[self.config.camara_secundaria]
        )
        self._audio_var = tk.BooleanVar(value=self.config.audio_habilitado)

        self.root.title(f"{APP_NAME} {__version__} · Hecho por {AUTHOR}")
        self.root.configure(bg=BG)
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(1360, screen_width - 24, max(960, int(screen_width * 0.92)))
        height = min(850, screen_height - 85, max(600, int(screen_height * 0.86)))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height - 60) // 2)
        self.root.minsize(min(width, 900), min(height, 580))
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<F11>", lambda _event: self.toggle_fullscreen())
        self.root.bind("<Escape>", self._handle_escape)
        self.root.bind("<KeyPress-a>", self._cycle_from_key)
        self.root.bind("<KeyPress-A>", self._cycle_from_key)

        self._build_ui()
        bridge_address = self._bridge_address = self.android_bridge.start()
        self._android_status_label.configure(
            text=(
                f"ANDROID {bridge_address} · CÓDIGO {self.config.android_codigo}"
                if bridge_address
                else "ANDROID: PUENTE NO DISPONIBLE"
            ),
            fg=ACCENT if bridge_address else DANGER,
        )
        self._apply_privacy_ui()
        if self._privacy_active:
            self._set_global(
                "PRIVACIDAD ACTIVA · TODAS LAS VISTAS DETENIDAS",
                DANGER,
            )
        threading.Thread(
            target=self._ptz_loop,
            name="Control-PTZ",
            daemon=True,
        ).start()
        self.root.after(100, self._poll)
        self.root.after(100, self._clock)

        check_first = not self.demo and self.config.buscar_actualizaciones
        if self.demo:
            self.root.after(200, self.start_demo)
        elif self.config.completa:
            if check_first:
                # Primero se busca actualización y luego se inicia sesión en
                # Arlo: así una actualización no provoca dos inicios de sesión
                # seguidos (Arlo bloquea los intentos repetidos).
                self._connect_after_update_check = True
                self.root.after(15000, self._startup_connect)
            else:
                self.root.after(250, self._connect_at_open)
        else:
            self.root.after(350, self.open_settings)

        if self.config.pantalla_completa:
            self.root.after(500, lambda: self.set_fullscreen(True))
        if check_first:
            # Producción: cada vez que se abre el visor se consulta GitHub y,
            # si hay una versión nueva, se instala sola y el visor se reabre.
            self.root.after(300, lambda: self.check_updates(manual=False))
        if self.config.version_instalada != __version__:
            previous = self.config.version_instalada
            self.config.version_instalada = __version__
            save_config(self.config)
            if previous:
                self.root.after(
                    1500,
                    lambda: self._set_global(
                        f"Actualizado de {previous} a {__version__}", ACCENT
                    ),
                )
        if close_after > 0:
            self.root.after(int(close_after * 1000), self.close)
        if screenshot_path:
            self.root.after(1800, lambda: self._capture(screenshot_path))

    def _build_ui(self) -> None:
        narrow = self.root.winfo_screenwidth() < 940
        self._top = tk.Frame(self.root, bg=BG, height=72)
        self._top.pack(fill="x", padx=18, pady=(14, 10))
        self._top.pack_propagate(False)

        mark = tk.Canvas(self._top, width=42, height=42, bg=BG, highlightthickness=0)
        if not narrow:
            mark.pack(side="left", padx=(2, 10), pady=12)
        mark.create_oval(3, 3, 39, 39, fill=ACCENT, outline="")
        mark.create_oval(13, 13, 29, 29, fill=BG, outline="")
        mark.create_oval(18, 18, 24, 24, fill=ACCENT, outline="")

        title_box = tk.Frame(self._top, bg=BG)
        tk.Label(
            title_box,
            text="CÁMARAS TOAPANTA",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12 if narrow else 16),
            anchor="w",
        ).pack(anchor="w")
        self._global_status = tk.Label(
            title_box,
            text=f"Hecho por {AUTHOR} · Modo ligero listo",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self._global_status.pack(anchor="w", fill="x")
        self._global_status.configure(justify="left")
        title_box.bind("<Configure>", lambda ev: self._global_status.configure(wraplength=max(120, ev.width - 6)))

        self._clock_label = tk.Label(
            self._top,
            text="",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 13),
        )
        self._clock_label.pack(side="right", padx=(18, 4))
        tk.Button(
            self._top,
            text="F11" if narrow else "Pantalla completa",
            command=self.toggle_fullscreen,
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=13,
            pady=7,
        ).pack(side="right", padx=5)
        tk.Button(
            self._top,
            text="Configurar",
            command=self.open_settings,
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=13,
            pady=7,
        ).pack(side="right", padx=5)
        self._privacy_button = tk.Button(
            self._top,
            text="Detener todo",
            command=self._toggle_privacy,
            bg=DANGER,
            fg="#2A0710",
            activebackground="#FDA4AF",
            activeforeground="#2A0710",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=13,
            pady=7,
        )
        self._privacy_button.pack(side="right", padx=5)
        tk.Button(
            self._top,
            text="Reconectar",
            command=self.connect,
            bg=ACCENT,
            fg="#052319",
            activebackground="#59E0AD",
            activeforeground="#052319",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=13,
            pady=7,
        ).pack(side="right", padx=5)

        # Reservar espacio para Reconectar incluso en pantallas de 1024 × 768.
        title_box.pack(side="left", fill="both", expand=True, pady=2)
        self._toolbar = tk.Frame(
            self.root,
            bg=SURFACE,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self._toolbar.pack(fill="x", padx=18, pady=(0, 10))
        view_controls = tk.Frame(self._toolbar, bg=SURFACE)
        view_controls.pack(fill="x")

        tk.Label(
            view_controls,
            text="Vista",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(12, 5), pady=9)
        self._view_combo = ttk.Combobox(
            view_controls,
            textvariable=self._view_var,
            values=tuple(VIEW_LABELS.values()),
            state="readonly",
            width=10,
            font=("Segoe UI", 9),
        )
        self._view_combo.pack(side="left", pady=9)
        self._view_combo.bind("<<ComboboxSelected>>", self._on_view_change)

        tk.Label(
            view_controls,
            text="Principal",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(12, 5))
        self._primary_combo = ttk.Combobox(
            view_controls,
            textvariable=self._primary_var,
            values=tuple(self.camera_labels.values()),
            state="readonly",
            width=17 if narrow else 20,
            font=("Segoe UI", 9),
        )
        self._primary_combo.pack(side="left", pady=9)
        self._primary_combo.bind("<<ComboboxSelected>>", self._on_camera_selection)

        tk.Label(
            view_controls,
            text="Segunda",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(12, 5))
        self._secondary_combo = ttk.Combobox(
            view_controls,
            textvariable=self._secondary_var,
            values=tuple(self.camera_labels.values()),
            state="readonly",
            width=17 if narrow else 20,
            font=("Segoe UI", 9),
        )
        self._secondary_combo.pack(side="left", pady=9)
        self._secondary_combo.bind("<<ComboboxSelected>>", self._on_camera_selection)

        extra_controls = view_controls
        if self.root.winfo_screenwidth() < 1300:
            extra_controls = tk.Frame(self._toolbar, bg=SURFACE)
            extra_controls.pack(fill="x", pady=(0, 4))
        self._audio_check = tk.Checkbutton(
            extra_controls,
            text="Audio principal",
            variable=self._audio_var,
            command=self._on_audio_toggle,
            bg=SURFACE,
            fg=TEXT,
            activebackground=SURFACE,
            activeforeground=TEXT,
            selectcolor="#0E1620",
            font=("Segoe UI", 9),
        )
        self._audio_check.pack(side="left", padx=(12, 4))
        self._audio_status_label = tk.Label(
            extra_controls,
            text="APAGADO",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI Semibold", 8),
        )
        self._audio_status_label.pack(side="left", padx=(0, 10))

        self._fit_button = tk.Button(
            extra_controls,
            text="",
            command=self.cycle_fit_mode,
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=10,
            pady=3,
        )
        self._fit_button.pack(side="left", padx=(4, 6))
        self._update_fit_button()

        self._update_button = tk.Button(
            extra_controls,
            text="Buscar actualización",
            command=lambda: self.check_updates(manual=True),
            bg=SURFACE_2,
            fg=TEXT,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            padx=10,
            pady=3,
        )
        self._update_button.pack(side="right", padx=(4, 10))

        ptz = tk.Frame(self._toolbar, bg=SURFACE)
        ptz.pack(fill="x", padx=10, pady=(0, 7))
        tk.Label(
            ptz,
            text="Mover" if narrow else "Mover genérica",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 5))

        self._ptz_buttons: list[tk.Button] = []

        def ptz_button(text: str) -> tk.Button:
            button = tk.Button(
                ptz,
                text=text,
                bg=SURFACE_2,
                fg=TEXT,
                activebackground=BORDER,
                activeforeground=TEXT,
                disabledforeground="#536170",
                relief="flat",
                cursor="hand2",
                font=("Segoe UI Semibold", 10),
                width=2 if narrow else 3,
                pady=2,
                state="disabled",
            )
            button.pack(side="left", padx=2)
            self._ptz_buttons.append(button)
            return button

        directions = (
            ("←", -0.35, 0.0),
            ("↑", 0.0, 0.35),
            ("↓", 0.0, -0.35),
            ("→", 0.35, 0.0),
        )
        for text, x_speed, y_speed in directions:
            button = ptz_button(text)
            button.bind(
                "<ButtonPress-1>",
                lambda _event, x=x_speed, y=y_speed: self._ptz_move(x, y),
            )
            button.bind("<ButtonRelease-1>", lambda _event: self._ptz_stop())
        home_button = ptz_button("⌂")
        home_button.configure(command=self._ptz_home)
        stop_button = ptz_button("■")
        stop_button.configure(command=self._ptz_stop)
        self._ptz_status_label = tk.Label(
            ptz,
            text="NO DISPONIBLE",
            bg=SURFACE,
            fg=MUTED,
            font=("Segoe UI Semibold", 8),
        )
        self._ptz_status_label.pack(side="left", padx=(6, 0))
        self._android_status_label = tk.Label(
            ptz,
            text="ANDROID: INICIANDO…",
            bg=SURFACE,
            fg=WARNING,
            font=("Segoe UI Semibold", 8),
        )
        if not self.demo:
            self._share_button = tk.Button(
                ptz, text="Otra PC", command=self._share_pc, relief="flat",
                bg=SURFACE_2, activebackground=BORDER, cursor="hand2",
                fg=ACCENT if self.android_bridge.shared.enabled else TEXT,
                font=("Segoe UI Semibold", 9), padx=8,
            )
            self._share_button.pack(side="right", padx=4)
        self._android_status_label.pack(side="right", padx=(8, 2))

        self._content = tk.Frame(self.root, bg=BG)
        self._content.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        self._content.grid_propagate(False)
        self._content.grid_columnconfigure(0, weight=1, uniform="camera")
        self._content.grid_columnconfigure(1, weight=1, uniform="camera")
        self._content.grid_rowconfigure(0, weight=1, uniform="camera")
        self._content.grid_rowconfigure(1, weight=1, uniform="camera")

        self.panels: dict[str, CameraPanel] = {
            key: CameraPanel(
                self._content,
                title,
                (lambda key=key: self.set_camera_fullscreen(key)),
                dual_lens=(key == "generica"),
                mode_provider=self._current_fit_mode,
                cycle_mode_action=self.cycle_fit_mode,
            )
            for key, title in (
                ("arlo1", "Arlo 1"),
                ("arlo2", "Arlo 2"),
                ("generica", "Cámara genérica"),
            )
        }
        self._apply_layout()

    def _is_fullscreen(self) -> bool:
        return self._global_fullscreen or self._camera_fullscreen_key is not None

    def _multi_fullscreen(self) -> bool:
        return self._is_fullscreen() and self.config.vista in ("dual", "three")

    def _current_fit_mode(self) -> str:
        """Al ampliar una vista múltiple, mostrar todo aunque antes se usara Llenar."""
        if self._multi_fullscreen():
            return self._multi_fit_mode
        if self._is_fullscreen():
            return normalize_mode(self.config.ajuste_video)
        return normalize_mode(self.config.ajuste_ventana)

    def _update_fit_button(self) -> None:
        mode = normalize_mode(self.config.ajuste_ventana)
        self._fit_button.configure(text=f"Ajuste: {MODE_LABELS[mode]}")

    def cycle_fit_mode(self) -> None:
        """Llenar (sin franjas) → Completa → Estirar. Atajo: tecla A o clic derecho."""
        if self._multi_fullscreen():
            # El cambio manual vale hasta salir de esta vista. No modificar
            # la preferencia de la ventana ni la de una cámara individual.
            self._multi_fit_mode = next_mode(self._multi_fit_mode)
            label = MODE_LABELS[self._multi_fit_mode] + " (vista múltiple)"
        elif self._is_fullscreen():
            self.config.ajuste_video = next_mode(self.config.ajuste_video)
            label = MODE_LABELS[self.config.ajuste_video] + " (pantalla completa)"
        else:
            self.config.ajuste_ventana = next_mode(self.config.ajuste_ventana)
            label = MODE_LABELS[self.config.ajuste_ventana] + " (ventana)"
        if not self._multi_fullscreen():
            save_config(self.config)
        self._update_fit_button()
        for panel in self.panels.values():
            panel.refresh()
        self._set_global(f"Ajuste de video: {label}", BLUE)

    def _key_from_label(self, label: str, fallback: str) -> str:
        for key, current_label in self.camera_labels.items():
            if current_label == label:
                return key
        return fallback

    def _refresh_camera_choices(self) -> None:
        values = tuple(self.camera_labels[key] for key in CAMERA_KEYS)
        self._primary_combo.configure(values=values)
        self._secondary_combo.configure(values=values)
        self._primary_var.set(self.camera_labels[self.config.camara_principal])
        self._secondary_var.set(self.camera_labels[self.config.camara_secundaria])

    def _normalize_selections(self) -> None:
        if (
            self.config.vista == "dual"
            and self.config.camara_principal == self.config.camara_secundaria
        ):
            self.config.camara_secundaria = next(
                key for key in CAMERA_KEYS if key != self.config.camara_principal
            )
            self._secondary_var.set(
                self.camera_labels[self.config.camara_secundaria]
            )

    def _on_view_change(self, _event: tk.Event[Any] | None = None) -> None:
        reverse = {label: key for key, label in VIEW_LABELS.items()}
        self.config.vista = reverse.get(self._view_var.get(), "three")
        self._normalize_selections()
        save_config(self.config)
        self._apply_layout()
        self._sync_visible_workers()
        self._sync_audio()

    def _on_camera_selection(self, _event: tk.Event[Any] | None = None) -> None:
        self.config.camara_principal = self._key_from_label(
            self._primary_var.get(), self.config.camara_principal
        )
        self.config.camara_secundaria = self._key_from_label(
            self._secondary_var.get(), self.config.camara_secundaria
        )
        self._normalize_selections()
        save_config(self.config)
        self._apply_layout()
        self._sync_visible_workers()
        self._sync_audio()

    def _toggle_privacy(self) -> None:
        enabled = not self._privacy_active
        if enabled:
            confirmed = messagebox.askyesno(
                "Detener todas las cámaras",
                (
                    "Se cerrará el video en PC, Android y los enlaces VLC.\n\n"
                    "Las dos cámaras Arlo también se apagarán y dejarán de verse "
                    "desde la aplicación oficial hasta que pulse Reactivar.\n\n"
                    "La cámara genérica quedará bloqueada en Cámaras Toapanta. "
                    "Su aplicación de fabricante solo puede bloquearse si ese "
                    "modelo ofrece apagado remoto.\n\n¿Continuar?"
                ),
                parent=self.root,
            )
            if not confirmed:
                return
        self._set_privacy(enabled)

    def _set_privacy(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._privacy_active = enabled
        self.config.privacidad = enabled
        self.android_bridge.set_privacy(enabled)
        if not self.demo:
            save_config(self.config)

        if enabled:
            self._reactivate_arlo_pending = False
            self._stop_audio(wait=False)
            self._stop_workers(wait=False)
            for panel in self.panels.values():
                panel.clear("Privacidad activada")
                panel.set_status("off", "DETENIDA")
            self._set_ptz_available(False)
            self._set_global("PRIVACIDAD ACTIVA · TODAS LAS VISTAS DETENIDAS", DANGER)
            if self.arlo.connected:
                self._start_arlo_privacy_change(True)
        else:
            self._set_ptz_available(self.ptz is not None)
            self._set_global("Reactivando cámaras…", WARNING)
            if self.arlo.connected:
                self._reactivate_arlo_pending = False
                self._start_arlo_privacy_change(False)
            else:
                self._reactivate_arlo_pending = True
            if self.stream_specs:
                self._sync_visible_workers()
                self._sync_audio()
            elif self.config.completa and not self._connecting:
                self.connect()
        self._apply_privacy_ui()

    def _apply_privacy_ui(self) -> None:
        if not hasattr(self, "_privacy_button"):
            return
        if self._privacy_active:
            self._privacy_button.configure(
                text="Reactivar cámaras",
                bg=ACCENT,
                fg="#052319",
                activebackground="#59E0AD",
                activeforeground="#052319",
            )
        else:
            self._privacy_button.configure(
                text="Detener todo",
                bg=DANGER,
                fg="#2A0710",
                activebackground="#FDA4AF",
                activeforeground="#2A0710",
            )

    def _start_arlo_privacy_change(self, enabled: bool) -> None:
        def change() -> None:
            changed, errors = self.arlo.set_privacy(enabled)
            self.events.put(
                ("arlo_privacy_result", (enabled, changed, errors))
            )

        threading.Thread(
            target=change,
            name="Privacidad-Arlo",
            daemon=True,
        ).start()

    def _visible_keys(self) -> tuple[str, ...]:
        if self._camera_fullscreen_key is not None:
            return (self._camera_fullscreen_key,)
        if self.config.vista == "single":
            return (self.config.camara_principal,)
        if self.config.vista == "dual":
            self._normalize_selections()
            return (
                self.config.camara_principal,
                self.config.camara_secundaria,
            )
        return CAMERA_KEYS

    def _apply_layout(self) -> None:
        for panel in self.panels.values():
            panel.grid_forget()
        fullscreen = self._is_fullscreen()
        gap = 1 if fullscreen else 6
        self._content.configure(bg="#000000" if fullscreen else BG)

        visible = self._visible_keys()
        if self._camera_fullscreen_key is not None:
            self._content.grid_rowconfigure(0, weight=1)
            self._content.grid_rowconfigure(1, weight=0)
            self.panels[visible[0]].grid(
                row=0,
                column=0,
                columnspan=2,
                rowspan=2,
                sticky="nsew",
            )
            self._secondary_combo.configure(state="disabled")
            return
        if self.config.vista == "single":
            self._content.grid_rowconfigure(0, weight=1)
            self._content.grid_rowconfigure(1, weight=0)
            self.panels[visible[0]].grid(
                row=0,
                column=0,
                columnspan=2,
                rowspan=2,
                sticky="nsew",
            )
            self._secondary_combo.configure(state="disabled")
        elif self.config.vista == "dual":
            stacked = fullscreen and "generica" not in visible and stack_arlo_pair(
                self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            )
            self._content.grid_rowconfigure(0, weight=1)
            self._content.grid_rowconfigure(1, weight=1 if stacked else 0)
            for index, key in enumerate(visible):
                margin = (gap, 0) if index else (0, gap)
                if stacked:
                    self.panels[key].grid(
                        row=index, column=0, columnspan=2, sticky="nsew", pady=margin
                    )
                else:
                    self.panels[key].grid(
                        row=0, column=index, rowspan=2, sticky="nsew", padx=margin
                    )
            self._secondary_combo.configure(state="readonly")
        else:
            self._content.grid_rowconfigure(0, weight=1)
            self._content.grid_rowconfigure(1, weight=1)
            self.panels["arlo1"].grid(
                row=0, column=0, sticky="nsew", padx=(0, gap), pady=(0, gap)
            )
            self.panels["arlo2"].grid(
                row=0, column=1, sticky="nsew", padx=(gap, 0), pady=(0, gap)
            )
            self.panels["generica"].grid(
                row=1, column=0, columnspan=2, sticky="nsew", pady=(gap, 0)
            )
            self._secondary_combo.configure(state="readonly")

    def _share_pc(self) -> None:
        if not self._bridge_address:
            messagebox.showerror("Otra PC", "El puerto local del visor no está disponible.", parent=self.root)
            return
        if not self.config.arlo.usuario:
            messagebox.showinfo("Otra PC", "Configure Arlo en esta PC primero.", parent=self.root)
            return
        share = self.android_bridge.shared
        window = tk.Toplevel(self.root)
        window.title("Ver Arlo en otra PC")
        window.transient(self.root)
        window.configure(bg=BG, padx=22, pady=18)
        window.resizable(False, False)
        window.grab_set()
        tk.Label(window, text="Compartir solo video de Arlo", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 14)).pack(anchor="w")
        tk.Label(window, bg=BG, fg=MUTED, justify="left", wraplength=440,
                 text="Deje abierto este visor. En otra PC de la misma red abra SEGUNDA_PC.bat "
                      "e ingrese la dirección y la clave local. Quien tenga la clave podrá ver "
                      "ambas cámaras mientras esté activo el enlace.").pack(anchor="w", pady=10)
        code = tk.StringVar(value=self.secrets.get("enlace-pc", "principal") if share.enabled else "")
        tk.Label(window, text=f"Dirección   {self._bridge_address}", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        ttk.Entry(window, textvariable=code, state="readonly", width=44,
                  font=("Consolas", 12)).pack(anchor="w", pady=10)
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x")
        def toggle() -> None:
            if share.enabled:
                share.configure("")
                self.secrets.delete("enlace-pc", "principal")
                code.set("")
            else:
                key = new_key()
                if not self.secrets.set("enlace-pc", "principal", key):
                    messagebox.showerror("Otra PC", "Windows no pudo guardar la clave local.", parent=window)
                    return
                share.configure(key)
                code.set(key)
            self.config.compartir_arlo_pc = share.enabled
            save_config(self.config)
            self._share_button.configure(fg=ACCENT if share.enabled else TEXT)
            switch.configure(text="Desactivar y revocar" if share.enabled else "Activar enlace")
        switch = ttk.Button(actions, command=toggle,
                            text="Desactivar y revocar" if share.enabled else "Activar enlace")
        switch.pack(side="left")
        ttk.Button(actions, text="Cerrar", command=window.destroy).pack(side="right")

    def open_settings(self) -> None:
        if self.demo:
            messagebox.showinfo(
                "Modo demostración",
                "Cierre la demostración y abra CAMARAS_TOAPANTA.bat para configurar cámaras.",
                parent=self.root,
            )
            return
        if self._connecting:
            self._set_global("Espere a que se complete la conexión en curso.", WARNING)
            return
        dialog = SetupDialog(self.root, self.config, self.secrets)
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        arlo_changed = (
            self.config.arlo.usuario != dialog.result.config.arlo.usuario
            or self._arlo_password != dialog.result.arlo_password
            or self.config.arlo.segundo_factor != dialog.result.config.arlo.segundo_factor
        )
        if self.config.arlo.usuario != dialog.result.config.arlo.usuario:
            # La autorización de la otra PC corresponde solo a la cuenta anterior.
            self.android_bridge.shared.configure("")
            self.secrets.delete("enlace-pc", "principal")
            dialog.result.config.compartir_arlo_pc = False
            self._share_button.configure(fg=TEXT)
            save_config(dialog.result.config)
        self.config = dialog.result.config
        self._arlo_password = dialog.result.arlo_password
        self._generic_password = dialog.result.generic_password
        self.connect(force_login=arlo_changed)

    def _passwords_for_session(self) -> bool:
        if self.config.arlo.usuario and not self._arlo_password:
            self._arlo_password = self.secrets.get("arlo", self.config.arlo.usuario)
            if not self._arlo_password:
                value = simpledialog.askstring(
                    "Contraseña de Arlo",
                    f"Contraseña para {self.config.arlo.usuario}:",
                    parent=self.root,
                    show="●",
                )
                if value is None:
                    return False
                self._arlo_password = value

        if (
            self.config.generica.url
            and self.config.generica.usuario
            and not self._generic_password
        ):
            self._generic_password = self.secrets.get(
                "generica", self.config.generica.url
            )
            if not self._generic_password:
                value = simpledialog.askstring(
                    "Contraseña de la cámara",
                    f"Contraseña para {self.config.generica.usuario}:",
                    parent=self.root,
                    show="●",
                )
                if value is None:
                    return False
                self._generic_password = value
        return True

    def _connect_at_open(self) -> None:
        self.connect(automatic=bool(self.config.arlo_device_id))

    def connect(self, force_login: bool = False, automatic: bool = False) -> None:
        if self.demo:
            self.start_demo()
            return
        if self._connecting:
            return
        self._cancel_arlo_retry()
        self._force_arlo_login = bool(force_login)
        if not self.config.completa:
            self.open_settings()
            return
        if not self._passwords_for_session():
            return

        self._connecting = True
        self._stop_audio()
        self._stop_workers(wait=False)
        self.stream_specs.clear()
        for panel in self.panels.values():
            panel.clear("Preparando conexión…")
            panel.set_status("waiting", "Preparando")
        self._set_global("Conectando cámaras…", WARNING)

        if self.config.generica.url:
            generic_host = urlsplit(self.config.generica.url).hostname or ""
            source = lambda: add_url_credentials(
                self.config.generica.url,
                self.config.generica.usuario,
                self._generic_password,
            )
            spec = StreamSpec(
                key="generica",
                title=self.config.generica.nombre,
                source_factory=source,
                detail=f"{generic_host} · RTSP ligero · PTZ",
            )
            self.stream_specs[spec.key] = spec
            self.camera_labels["generica"] = f"Genérica · {spec.title}"
            self.panels["generica"].configure_camera(spec.title, spec.detail)
            try:
                self.ptz = OnvifPtzController(generic_host)
                self._set_ptz_available(not self._privacy_active)
            except ValueError:
                self.ptz = None
                self._set_ptz_available(False)
        else:
            self.ptz = None
            self._set_ptz_available(False)
            self.panels["generica"].clear("Falta configurar RTSP/ONVIF")
            self.panels["generica"].set_status("off", "Sin configurar")
        self._refresh_camera_choices()
        self._sync_visible_workers()
        self._sync_audio()

        self._begin_arlo(automatic=automatic)

    def _begin_arlo(self, automatic: bool = False) -> None:
        pause = self.config.arlo_bloqueo_hasta - time.time()
        if self.config.arlo.usuario and pause > 0:
            until = datetime.fromtimestamp(self.config.arlo_bloqueo_hasta).strftime("%H:%M:%S")
            for key in ("arlo1", "arlo2"):
                self.panels[key].set_status("waiting", "En pausa")
                self.panels[key].clear(
                    f"Arlo en pausa hasta las {until}\n\n{self.config.arlo_ultimo_error}"
                )
            self._connecting = False
            self._set_global(f"Arlo en pausa hasta las {until}", WARNING)
            self._schedule_arlo_retry(int(pause) + 5)
            self._sync_audio()
        elif self.config.arlo.usuario:
            thread = threading.Thread(
                target=self._connect_arlo,
                args=(automatic,),
                name="Conexion-Arlo",
                daemon=True,
            )
            thread.start()
        else:
            if self.arlo.connected:
                threading.Thread(target=self.arlo.stop, name="Cerrar-Arlo", daemon=True).start()
            self.panels["arlo1"].clear("Falta configurar Arlo")
            self.panels["arlo2"].clear("Falta configurar Arlo")
            self.panels["arlo1"].set_status("off", "Sin configurar")
            self.panels["arlo2"].set_status("off", "Sin configurar")
            self._connecting = False
            self._set_global("Cámara genérica iniciada", ACCENT)
            self._sync_audio()

    def _connect_arlo(self, automatic: bool = False) -> None:
        try:
            if not self._force_arlo_login and self.arlo.connected_as(
                self.config.arlo.usuario
            ):
                # Reconectar vuelve a abrir los videos usando la sesión activa.
                infos = self.arlo.camera_infos()
            else:
                infos = self.arlo.connect(
                    self.config.arlo,
                    self._arlo_password,
                    self._ask_second_factor_from_worker,
                    lambda message: self.events.put(("global", (message, WARNING))),
                    device_id=self.config.arlo_device_id,
                    preferred_strategy=self.config.arlo_metodo,
                    on_disconnect=self._report_arlo_error,
                    allow_login=not automatic,
                    renew_trusted=self.config.guardar_claves,
                )
            specs = self.arlo.build_streams(self.config.arlo.nombres_camaras)
            self.events.put(("arlo_ready", (infos, specs)))
        except Exception as exc:
            self._report_arlo_error(exc)

    def _report_arlo_error(self, exc: Exception) -> None:
        if self._closing.is_set():
            return
        message = self._safe_error(exc)
        transient = isinstance(exc, ArloTransientError)
        retry_after = int(getattr(exc, "retry_after", 0) or 0)
        if getattr(exc, "blocked", False):
            self.events.put(("arlo_blocked", (retry_after, message)))
        self.events.put(("arlo_error", (message, transient, retry_after, isinstance(exc, VerificationCancelled))))

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        text = str(exc).strip() or exc.__class__.__name__
        text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1", text)
        return text[:900]

    def _ask_second_factor_from_worker(self, prompt: str) -> str:
        request = SecondFactorRequest(prompt, threading.Event())
        self.events.put(("second_factor", request))
        while not self._closing.is_set():
            if request.event.wait(0.2):
                return request.result
        return ""

    def _start_stream_spec(self, spec: StreamSpec) -> None:
        if spec.key in self.workers:
            return
        panel = self.panels[spec.key]
        panel.configure_camera(spec.title, spec.detail)
        worker = VideoWorker(spec.key, spec.source_factory, self._video_status)
        self.workers[spec.key] = worker
        worker.start()

    def _video_status(self, status: VideoStatus) -> None:
        current = (status.level, status.message)
        if self._last_video_status.get(status.key) != current:
            LOGGER.info("Cámara %s: %s - %s", status.key, status.level, status.message)
            self._last_video_status[status.key] = current
        self.events.put(("video_status", status))

    def _sync_visible_workers(self) -> None:
        if self._closing.is_set():
            return
        if self._privacy_active:
            self._stop_workers(wait=False)
            for panel in self.panels.values():
                panel.clear("Privacidad activada")
                panel.set_status("off", "DETENIDA")
            return
        visible = set(self._visible_keys()) | self._shared_keys
        for key in tuple(self.workers):
            if key not in visible:
                worker = self.workers.pop(key)
                worker.request_stop()
                self.panels[key].clear("Vista pausada para ahorrar recursos")
                self.panels[key].set_status("off", "En pausa")

        for key in visible:
            if key in self.workers:
                continue
            if self.demo and key in self.demo_titles:
                worker = DemoWorker(key, self.demo_titles[key], self._video_status)
                self.workers[key] = worker
                worker.start()
            elif key in self.stream_specs:
                self._start_stream_spec(self.stream_specs[key])

    def _handle_arlo_ready(
        self,
        infos: list[ArloCameraInfo],
        specs: list[StreamSpec],
    ) -> None:
        if (
            self.arlo.connection_strategy != self.config.arlo_metodo
            or self.config.arlo_bloqueo_hasta
        ):
            # Se recuerda el método que Arlo aceptó y se levanta la pausa.
            self.config.arlo_metodo = self.arlo.connection_strategy
            self.config.arlo_bloqueo_hasta = 0.0
            self.config.arlo_ultimo_error = ""
            self.config.arlo_bloqueos_seguidos = 0
            save_config(self.config)
        if self.arlo.device_id and self.arlo.device_id != self.config.arlo_device_id:
            # Copia de seguridad del identificador de esta PC ante Arlo.
            self.config.arlo_device_id = self.arlo.device_id
            save_config(self.config)
        if specs:
            self.config.arlo.nombres_camaras = [spec.title for spec in specs]
            save_config(self.config)
        for spec in specs:
            self.stream_specs[spec.key] = spec
            self.camera_labels[spec.key] = f"Arlo · {spec.title}"
            self.panels[spec.key].configure_camera(spec.title, spec.detail)
        for index in range(len(specs), 2):
            key = f"arlo{index + 1}"
            self.panels[key].clear("No se encontró otra cámara Arlo")
            self.panels[key].set_status("error", "No encontrada")

        self._refresh_camera_choices()
        self._sync_visible_workers()
        self._sync_audio()
        details = ", ".join(
            f"{info.name} ({' / '.join(x for x in (info.model, info.hardware, info.battery) if x)})"
            for info in infos[:2]
        )
        self._set_global(
            f"Arlo conectado · {details}" if details else "Arlo conectado",
            ACCENT,
        )
        self._connecting = False
        self._arlo_retry_delay = 15
        if self._privacy_active:
            self._start_arlo_privacy_change(True)
        elif self._reactivate_arlo_pending:
            self._reactivate_arlo_pending = False
            self._start_arlo_privacy_change(False)

    def _on_audio_toggle(self) -> None:
        self.config.audio_habilitado = bool(self._audio_var.get())
        if not self.demo:
            save_config(self.config)
        self._sync_audio()

    def _audio_status(self, status: AudioStatus) -> None:
        self.events.put(("audio_status", status))

    def _stop_audio(self, wait: bool = False) -> None:
        worker, self.audio_worker = self.audio_worker, None
        if worker is None:
            return
        worker.request_stop()
        if wait:
            worker.stop()

    def _sync_audio(self) -> None:
        self._stop_audio(wait=False)
        if self._privacy_active:
            self._audio_status_label.configure(text="PRIVACIDAD", fg=DANGER)
            return
        if not self._audio_var.get():
            self._audio_status_label.configure(text="APAGADO", fg=MUTED)
            return
        if self.demo:
            self._audio_status_label.configure(text="NO DISP. EN DEMO", fg=WARNING)
            return
        key = self.config.camara_principal
        spec = self.stream_specs.get(key)
        if spec is None:
            self._audio_status_label.configure(text="ESPERANDO CÁMARA", fg=WARNING)
            return
        self._audio_status_label.configure(text="CONECTANDO", fg=WARNING)
        self.audio_worker = AudioWorker(key, spec.source_factory, self._audio_status)
        self.audio_worker.start()

    def _set_ptz_available(self, available: bool) -> None:
        state = "normal" if available else "disabled"
        for button in self._ptz_buttons:
            button.configure(state=state)
        self._ptz_status_label.configure(
            text="LISTO" if available else "NO DISPONIBLE",
            fg=ACCENT if available else MUTED,
        )

    def _ptz_move(self, x_speed: float, y_speed: float) -> None:
        if self.ptz is not None:
            self._ptz_status_label.configure(text="MOVIENDO", fg=WARNING)
            self._ptz_queue.put(("move", (x_speed, y_speed)))

    def _ptz_stop(self) -> None:
        if self.ptz is not None:
            self._ptz_queue.put(("stop", ()))

    def _ptz_home(self) -> None:
        if self.ptz is not None:
            self._ptz_status_label.configure(text="YENDO AL INICIO", fg=WARNING)
            self._ptz_queue.put(("home", ()))

    def _ptz_loop(self) -> None:
        while not self._closing.is_set():
            item = self._ptz_queue.get()
            if item is None:
                return
            action, args = item
            controller = self.ptz
            if controller is None:
                continue
            try:
                if action == "move":
                    controller.move(*args)
                    message = "MOVIENDO"
                elif action == "home":
                    controller.home()
                    message = "EN POSICIÓN INICIAL"
                else:
                    controller.stop()
                    message = "LISTO"
                self.events.put(("ptz_status", ("online", message)))
            except Exception as exc:
                LOGGER.warning("PTZ: %s", self._safe_error(exc))
                self.events.put(
                    ("ptz_status", ("error", f"PTZ: {self._safe_error(exc)}"))
                )

    def _handle_event(self, event_type: str, payload: Any) -> None:
        if event_type == "video_status":
            status: VideoStatus = payload
            panel = self.panels.get(status.key)
            if panel and status.key in self.workers and status.level != "off":
                if status.level == "error":
                    spec = self.stream_specs.get(status.key)
                    unavailable = bool(spec and getattr(spec.source_factory, "unavailable", False))
                    self.android_bridge.shared.clear(status.key, unavailable=unavailable)
                    panel.set_status("error", "Sin video")
                    panel.clear(status.message)
                else:
                    panel.set_status(status.level, status.message)
        elif event_type == "audio_status":
            status: AudioStatus = payload
            current = self.audio_worker
            if current is not None and current.key == status.key:
                color = {
                    "online": ACCENT,
                    "waiting": WARNING,
                    "error": DANGER,
                    "off": MUTED,
                }.get(status.level, MUTED)
                self._audio_status_label.configure(
                    text=status.message.upper(),
                    fg=color,
                )
        elif event_type == "ptz_status":
            level, message = payload
            self._ptz_status_label.configure(
                text=message,
                fg=ACCENT if level == "online" else DANGER,
            )
        elif event_type == "global":
            message, color = payload
            self._set_global(message, color)
        elif event_type == "privacy_request":
            self._set_privacy(bool(payload))
        elif event_type == "arlo_privacy_result":
            enabled, changed, errors = payload
            if enabled != self._privacy_active:
                return
            if errors:
                self._set_global(
                    "Privacidad Arlo incompleta: " + ", ".join(errors),
                    DANGER,
                )
            elif enabled:
                self._set_global(
                    f"PRIVACIDAD ACTIVA · {changed} ARLO APAGADAS",
                    DANGER,
                )
            else:
                self._set_global(
                    f"Cámaras reactivadas · {changed} Arlo encendidas",
                    ACCENT,
                )
                self._sync_visible_workers()
                self._sync_audio()
        elif event_type == "second_factor":
            request: SecondFactorRequest = payload
            try:
                request.result = VerificationDialog(self.root, request.prompt).result or ""
            finally:
                request.event.set()
        elif event_type == "update_result":
            manual, info, error = payload
            self._handle_update_result(manual, info, error)
        elif event_type == "update_ready":
            try:
                actualizaciones.launch_update_script(payload)
            except Exception as exc:
                self._update_busy = False
                self._update_button.configure(state="normal")
                messagebox.showerror(
                    "Actualización", f"No se pudo iniciar la actualización: {exc}",
                    parent=self.root,
                )
                return
            self._set_global("Actualizando… el visor volverá a abrirse", BLUE)
            self.root.after(300, self.close)
        elif event_type == "update_failed":
            self.root.after(100, self._startup_connect)
            self._update_busy = False
            self._update_button.configure(state="normal")
            # El visor sigue funcionando con la versión actual.
            self._set_global(f"No se pudo actualizar: {payload}", WARNING)
        elif event_type == "arlo_ready":
            infos, specs = payload
            self._handle_arlo_ready(infos, specs)
        elif event_type == "arlo_blocked":
            # La pausa se guarda incluso si se cierra y vuelve a abrir el visor.
            wait_seconds, blocked_message = payload
            # Pausas locales de 30 min, 2 h y 6 h. El servidor decide cuándo permite acceder.
            self.config.arlo_bloqueos_seguidos = min(
                self.config.arlo_bloqueos_seguidos + 1, 9
            )
            steps = (int(wait_seconds), 2 * 3600, 6 * 3600)
            wait_seconds = steps[min(self.config.arlo_bloqueos_seguidos, len(steps)) - 1]
            self.config.arlo_bloqueo_hasta = time.time() + int(wait_seconds)
            self.config.arlo_ultimo_error = str(blocked_message)[:400]
            save_config(self.config)
        elif event_type == "arlo_error":
            message, transient, retry_after, cancelled = payload
            self._connecting = False
            pause = int(self.config.arlo_bloqueo_hasta - time.time())
            if pause > 0:
                until = datetime.fromtimestamp(self.config.arlo_bloqueo_hasta).strftime("%H:%M:%S")
                message = f"Pausa local hasta las {until}. {message}"
                if "403" in message:
                    message += "\n\nSi otra PC ya muestra Arlo, use SEGUNDA_PC.bat en esta red."
            if self.audio_worker and self.audio_worker.key.startswith("arlo"):
                self._stop_audio()
            self.android_bridge.shared.clear()
            for key in ("arlo1", "arlo2"):
                worker = self.workers.pop(key, None)
                if worker:
                    worker.request_stop()
                self.stream_specs.pop(key, None)
                state = "En pausa" if transient or cancelled else "Error de Arlo"
                self.panels[key].set_status("waiting" if transient or cancelled else "error", state)
                self.panels[key].clear(message)
            if cancelled:
                self._set_global(message, WARNING)
                return
            if transient:
                # Corte de red o límite temporal: se reintenta solo, sin
                # ventanas emergentes y sin pedir un código nuevo.
                delay = self._schedule_arlo_retry(max(retry_after, pause + 5))
                self._set_global(
                    f"Arlo: {message} · reintento automático en "
                    + (f"{delay // 60} min" if delay >= 120 else f"{delay} s"),
                    WARNING,
                )
                return
            self._set_global(f"Arlo: {message}", DANGER)
            messagebox.showerror(
                "No se pudo conectar con Arlo",
                f"{message}\n\nLa cámara genérica y las sesiones abiertas en otros "
                "dispositivos no fueron modificadas.",
                parent=self.root,
            )

    def check_updates(self, manual: bool = False) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        if manual:
            self._set_global("Buscando actualizaciones en GitHub…", BLUE)

        def worker() -> None:
            try:
                info = actualizaciones.check_latest()
                self.events.put(("update_result", (manual, info, "")))
            except Exception as exc:
                LOGGER.info("No se pudo consultar actualizaciones: %s", exc)
                self.events.put(("update_result", (manual, None, self._safe_error(exc))))

        threading.Thread(target=worker, name="Buscar-Actualizacion", daemon=True).start()

    def _startup_connect(self) -> None:
        """Conecta tras la revisión de actualizaciones (o a los 15 s como máximo)."""
        if not self._connect_after_update_check or self._closing.is_set():
            return
        self._connect_after_update_check = False
        self._connect_at_open()

    def _handle_update_result(
        self,
        manual: bool,
        info: "actualizaciones.UpdateInfo | None",
        error: str,
    ) -> None:
        installing = (
            not manual
            and info is not None
            and not error
            and bool(actualizaciones.update_mode())
        )
        if not installing:
            self.root.after(100, self._startup_connect)
        self._update_busy = False
        self.config.ultima_revision_actualizacion = time.time()
        save_config(self.config)
        if error:
            if manual:
                messagebox.showwarning(
                    "Actualizaciones",
                    "No se pudo consultar GitHub. Revise la conexión a Internet.\n\n"
                    + error,
                    parent=self.root,
                )
                self._set_global("No se pudo consultar actualizaciones", WARNING)
            return
        if info is None:
            if manual:
                self._set_global(f"Ya tiene la versión más reciente ({__version__})", ACCENT)
                messagebox.showinfo(
                    "Actualizaciones",
                    f"Cámaras Toapanta {__version__} está al día.",
                    parent=self.root,
                )
            return
        mode = actualizaciones.update_mode()
        if not manual:
            if not mode:
                self._set_global(
                    f"Versión {info.version} disponible en GitHub (actualice manualmente)",
                    BLUE,
                )
                return
            # Evita reintentar sin fin la misma versión si algo falla.
            if (
                self.config.ultimo_intento_actualizacion == info.version
                and time.time() - self.config.hora_intento_actualizacion < 6 * 3600
            ):
                self.root.after(100, self._startup_connect)
                return
            self._install_update(info, mode)
            return

        notes = info.notes[:900] + ("…" if len(info.notes) > 900 else "")
        if not mode:
            if messagebox.askyesno(
                "Actualización disponible",
                f"Versión instalada: {__version__}\nNueva versión: {info.version}\n\n"
                f"{notes}\n\n¿Abrir la página de descarga?",
                parent=self.root,
            ):
                import webbrowser

                webbrowser.open(info.page_url)
            return
        if messagebox.askyesno(
            "Actualización disponible",
            f"Versión instalada: {__version__}\nNueva versión: {info.version}\n\n"
            f"{notes}\n\n¿Instalar ahora? El visor se cerrará, se actualizará y "
            "volverá a abrirse. La configuración y la sesión Arlo se conservan.",
            parent=self.root,
        ):
            self._install_update(info, mode)

    def _install_update(self, info: "actualizaciones.UpdateInfo", mode: str) -> None:
        self._update_busy = True
        self._update_button.configure(state="disabled")
        self.config.ultimo_intento_actualizacion = info.version
        self.config.hora_intento_actualizacion = time.time()
        save_config(self.config)
        self._set_global(f"Actualizando a la versión {info.version}…", BLUE)
        LOGGER.info("Actualizando de %s a %s (%s).", __version__, info.version, mode)

        def installer() -> None:
            try:
                progress = lambda message: self.events.put(("global", (message, BLUE)))
                if mode == "git":
                    actualizaciones.git_update(info, progress)
                    script = actualizaciones.write_update_script(None)
                else:
                    staged = actualizaciones.download_update(info, progress)
                    script = actualizaciones.write_update_script(staged)
                self.events.put(("update_ready", script))
            except Exception as exc:
                LOGGER.warning("Fallo al preparar la actualización.", exc_info=True)
                self.events.put(("update_failed", self._safe_error(exc)))

        threading.Thread(target=installer, name="Descargar-Actualizacion", daemon=True).start()

    def _schedule_arlo_retry(self, minimum: int = 0) -> int:
        self._cancel_arlo_retry()
        self._arlo_retry_delay = min(max(30, self._arlo_retry_delay * 2), 600)
        if minimum:
            self._arlo_retry_delay = max(self._arlo_retry_delay, minimum)
        self._arlo_retry_job = self.root.after(
            self._arlo_retry_delay * 1000, self._retry_arlo
        )
        return self._arlo_retry_delay

    def _cancel_arlo_retry(self) -> None:
        if self._arlo_retry_job is not None:
            try:
                self.root.after_cancel(self._arlo_retry_job)
            except tk.TclError:
                pass
            self._arlo_retry_job = None

    def _retry_arlo(self) -> None:
        self._arlo_retry_job = None
        if not self._closing.is_set() and not self._privacy_active and not self._connecting:
            self._connecting = True
            self._force_arlo_login = False
            self._begin_arlo(automatic=True)

    def _poll(self) -> None:
        if self._closing.is_set():
            return
        try:
            while True:
                event_type, payload = self.events.get_nowait()
                self._handle_event(event_type, payload)
        except queue.Empty:
            pass

        shared = self.android_bridge.shared
        requested = shared.requested()
        if self._shared_keys != requested:
            self._shared_keys = requested
            self._sync_visible_workers()
        visible = self._visible_keys()
        for key, worker in list(self.workers.items()):
            frame = worker.frames.get()
            if frame is not None and not self._privacy_active:
                if shared.enabled and key.startswith("arlo"):
                    shared.publish(key, frame)
                if key in visible and key in self.panels:
                    self.panels[key].set_frame(frame)
        self.root.after(100, self._poll)

    def _clock(self) -> None:
        if self._closing.is_set():
            return
        self._clock_label.configure(
            text=datetime.now().strftime("%H:%M:%S" if self.root.winfo_width() < 1160 else "%H:%M:%S  ·  %d %b %Y").upper()
        )
        self.root.after(1000, self._clock)

    def _set_global(self, message: str, color: str = MUTED) -> None:
        self._global_status.configure(
            text=message,
            fg=color,
        )

    def _capture(self, path: str) -> None:
        self.root.update_idletasks()
        x = self.root.winfo_rootx()
        y = self.root.winfo_rooty()
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + width, y + height)).save(path)

    def start_demo(self) -> None:
        self._stop_audio()
        self._stop_workers(wait=False)
        self.stream_specs.clear()
        self._set_global("Modo demostración · no usa cámaras reales", BLUE)
        definitions = (
            ("arlo1", "Arlo · Entrada", "VMC4030 · H8"),
            ("arlo2", "Arlo · Patio", "VMC4030 · H8"),
            ("generica", "Genérica · Garaje", "RTSP local"),
        )
        for key, title, detail in definitions:
            self.panels[key].configure_camera(title, detail)
            self.demo_titles[key] = title
            self.camera_labels[key] = title
        self.ptz = None
        self._set_ptz_available(False)
        self._refresh_camera_choices()
        self._sync_visible_workers()
        self._sync_audio()

    def _stop_workers(self, wait: bool = False) -> None:
        self.android_bridge.shared.clear()
        workers = list(self.workers.values())
        self.workers.clear()
        for worker in workers:
            worker.request_stop()
        if wait:
            for worker in workers:
                worker.stop()

    def set_camera_fullscreen(self, key: str) -> None:
        if key not in self.panels or self._privacy_active:
            return
        if self._camera_fullscreen_key == key and not self._global_fullscreen:
            self.set_fullscreen(False)
            return
        self._global_fullscreen = False
        self._camera_fullscreen_key = key
        self._multi_fit_mode = MODE_FIT
        self._top.pack_forget()
        self._toolbar.pack_forget()
        self._content.pack_configure(padx=0, pady=0)
        for panel_key, panel in self.panels.items():
            panel.set_focus_mode(panel_key == key)
        self.root.attributes("-fullscreen", True)
        self._apply_layout()
        self._sync_visible_workers()
        self._sync_audio()

    def set_fullscreen(self, value: bool) -> None:
        if value:
            if self._privacy_active:
                return
            self._camera_fullscreen_key = None
            self._global_fullscreen = True
            self._multi_fit_mode = MODE_FIT
            self._top.pack_forget()
            self._toolbar.pack_forget()
            self._content.pack_configure(padx=0, pady=0)
            visible = set(self._visible_keys())
            for key, panel in self.panels.items():
                panel.set_focus_mode(key in visible)
            self.root.attributes("-fullscreen", True)
            self._apply_layout()
            self._sync_visible_workers()
            self._sync_audio()
            return
        if self._camera_fullscreen_key is None and not self._global_fullscreen:
            self.root.attributes("-fullscreen", False)
            return
        self._camera_fullscreen_key = None
        self._global_fullscreen = False
        self.root.attributes("-fullscreen", False)
        self._top.pack(fill="x", padx=18, pady=(14, 10), before=self._content)
        self._toolbar.pack(fill="x", padx=18, pady=(0, 10), before=self._content)
        self._content.pack_configure(padx=18, pady=(0, 18))
        for panel in self.panels.values():
            panel.set_focus_mode(False)
        self._apply_layout()
        self._sync_visible_workers()
        self._sync_audio()

    def toggle_fullscreen(self) -> None:
        active = self._camera_fullscreen_key is not None or self._global_fullscreen
        self.set_fullscreen(not active)

    def _cycle_from_key(self, event: tk.Event[Any]) -> None:
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self.cycle_fit_mode()

    def _handle_escape(self, _event: tk.Event[Any] | None = None) -> None:
        self.set_fullscreen(False)

    def close(self) -> None:
        if self._closing.is_set():
            return
        self._closing.set()
        self._stop_audio(wait=False)
        self._stop_workers(wait=False)
        self._ptz_queue.put(None)
        self.android_bridge.stop()
        for event_type, payload in list(self._drain_events()):
            if event_type == "second_factor":
                payload.event.set()
        self._cancel_arlo_retry()
        threading.Thread(
            target=self.arlo.close,
            name="Cerrar-Arlo",
            daemon=True,
        ).start()
        self.root.destroy()

    def _drain_events(self) -> list[tuple[str, Any]]:
        drained: list[tuple[str, Any]] = []
        try:
            while True:
                drained.append(self.events.get_nowait())
        except queue.Empty:
            return drained


def self_test() -> int:
    clean, user, password = strip_url_credentials(
        "rtsp://usuario:secreto@192.0.2.10:554/stream1"
    )
    assert clean == "rtsp://192.0.2.10:554/stream1"
    assert user == "usuario"
    assert password == "secreto"
    rebuilt = add_url_credentials(clean, user, password)
    assert rebuilt == "rtsp://usuario:secreto@192.0.2.10:554/stream1"
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    image = Image.fromarray(frame[:, :, ::-1])
    assert image.size == (640, 360)
    print("Autoprueba correcta.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Visor flexible de cámaras de seguridad")
    parser.add_argument("--demo", action="store_true", help="muestra video sintético")
    parser.add_argument(
        "--cerrar-en",
        type=float,
        default=0,
        metavar="SEGUNDOS",
        help="cierra la interfaz automáticamente (pruebas)",
    )
    parser.add_argument("--autoprueba", action="store_true")
    parser.add_argument("--captura", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    configure_logging()
    if args.autoprueba:
        return self_test()

    instance = SingleInstance()
    if instance.already_running:
        instance.close()
        notice = tk.Tk()
        notice.withdraw()
        messagebox.showinfo(
            APP_NAME,
            (
                "Cámaras Toapanta ya está abierto.\n\n"
                "Use la ventana existente para evitar dos sesiones Arlo simultáneas."
            ),
            parent=notice,
        )
        notice.destroy()
        return 0

    try:
        root = tk.Tk()
        SecurityApp(
            root,
            demo=args.demo,
            close_after=args.cerrar_en,
            screenshot_path=args.captura,
        )
        root.mainloop()
    finally:
        instance.close()
    return 0
