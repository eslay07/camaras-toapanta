"""Cliente de solo lectura para una segunda PC. No inicia sesión en Arlo."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import requests
from urllib3.exceptions import HTTPError

from .app import ACCENT, BG, BLUE, MUTED, SURFACE, TEXT, WARNING, CameraPanel
from .configuracion import SecretStore
from .enlace_pc import KEYS, LinkClient, cipher, parse_address
from .presentacion import stack_arlo_pair

NOTICES = {
    "offline": "Esperando la PC principal. Verifique que esté encendida y el visor esté abierto.",
    "waiting": "La PC principal está esperando video de esta cámara.",
    "unavailable": "Arlo indica que esta cámara está desconectada. La PC principal reintentará el video.",
    "privacy": "La PC principal activó la privacidad.",
    "denied": "Revise la clave local, los relojes y que el enlace siga activo en la PC principal.",
}


class SecondaryViewer:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.store = SecretStore()
        self.stop = threading.Event()
        self.queues = {}
        self.panels = {}
        self.states = {}
        self.focus = ""
        self.full = False
        self.current = ""
        self.remember = False
        self.dialog = None
        root.title("Cámaras Toapanta · Segunda PC")
        root.configure(bg=BG)
        width = min(1180, root.winfo_screenwidth() - 40)
        height = min(680, root.winfo_screenheight() - 110)
        x = max(0, (root.winfo_screenwidth() - width) // 2)
        y = max(0, (root.winfo_screenheight() - height - 60) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(630, 400)
        bar = self.bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=18, pady=12)
        tk.Label(bar, text="Arlo", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 18)).pack(side="left")
        tk.Label(bar, text="SEGUNDA PC   /   SOLO VIDEO", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 9)).pack(side="left", padx=12)
        for title, command in (("Vincular", self.setup), ("Pantalla completa", self.fullscreen)):
            tk.Button(bar, text=title, command=command, relief="flat", bg=SURFACE,
                      activebackground=BLUE, fg=TEXT, padx=10, pady=6,
                      cursor="hand2", font=("Segoe UI", 10)).pack(side="right", padx=4)
        self.status = tk.Label(root, text="Vincule la PC principal para ver las dos cámaras.",
                               anchor="w", bg=BG, fg=MUTED, font=("Segoe UI", 10))
        self.status.pack(side="bottom", fill="x", padx=18, pady=10)
        self.content = tk.Frame(root, bg=BG)
        self.content.pack(fill="both", expand=True, padx=12)
        # La cuadrícula debe conservar el tamaño de la ventana al ampliar una
        # sola cámara y volver a las dos, incluso si el video aún no ha llegado.
        self.content.grid_propagate(False)
        self.content.rowconfigure(0, weight=1)
        for i, key in enumerate(KEYS):
            self.panels[key] = CameraPanel(
                self.content, f"Arlo {i+1}", lambda k=key: self.toggle(k)
            )
            self.content.columnconfigure(i, weight=1, uniform="view")
        self.layout()
        root.bind("<F11>", lambda _: self.fullscreen())
        root.bind("<Escape>", lambda _: self.restore())
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(80, self.poll)
        saved = self.store.get("enlace-pc", "secundaria")
        if saved:
            address, _, key = saved.partition("/")
            try:
                self.link(address, key, True)
                return
            except ValueError:
                pass
        root.after(150, self.setup)

    def layout(self):
        stacked = self.full and not self.focus and stack_arlo_pair(
            self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        )
        self.content.rowconfigure(1, weight=1 if stacked else 0)
        for i, (name, panel) in enumerate(self.panels.items()):
            panel.grid_forget()
            panel._fullscreen_button.configure(text="↙" if self.focus else "↗")
            if stacked:
                panel.grid(row=i, column=0, columnspan=2, sticky="nsew", pady=1)
            elif not self.focus or name == self.focus:
                panel.grid(row=0, column=0 if self.focus else i, columnspan=2 if self.focus else 1,
                           sticky="nsew", padx=1 if self.full else 5)

    def toggle(self, key):
        self.focus = "" if self.focus else key
        self.layout()

    def fullscreen(self):
        self.set_fullscreen(not self.full)

    def set_fullscreen(self, enabled):
        self.full = enabled
        if enabled:
            self.bar.pack_forget()
            self.status.pack_forget()
            self.content.pack_configure(padx=0)
        else:
            self.bar.pack(fill="x", padx=18, pady=12, before=self.content)
            self.status.pack(side="bottom", fill="x", padx=18, pady=10, before=self.content)
            self.content.pack_configure(padx=12)
        for panel in self.panels.values():
            panel.set_focus_mode(enabled)
        self.root.attributes("-fullscreen", enabled)
        self.layout()

    def restore(self):
        self.focus = ""
        self.set_fullscreen(False)

    def setup(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        dlg = self.dialog = tk.Toplevel(self.root)
        dlg.title("Vincular PC principal")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.configure(bg=BG, padx=20, pady=18)
        dlg.grab_set()
        old_address, _, old_key = self.current.partition("/")
        address = tk.StringVar(value=old_address)
        code = tk.StringVar(value=old_key)
        keep = tk.BooleanVar(value=True)
        tk.Label(dlg, text="Vincular las dos PC", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 16)).pack(anchor="w")
        tk.Label(dlg, text="En la PC con Arlo abierto, pulse Otra PC y luego Activar enlace. "
                 "Copie aquí los dos datos que aparecen. Esta clave se usa solo en su red local.",
                 bg=BG, fg=MUTED, justify="left", wraplength=410).pack(anchor="w", pady=8)
        for label, variable in (("Dirección de la PC principal", address), ("Clave local de ocho grupos", code)):
            tk.Label(dlg, text=label, fg=TEXT, bg=BG).pack(anchor="w", pady=(8, 3))
            field = ttk.Entry(dlg, width=43, font=("Consolas", 12), textvariable=variable,
                              show="*" if variable is code else "")
            field.pack(fill="x", ipady=4)
            if variable is address:
                field.focus_set()
        tk.Checkbutton(dlg, text="Recordar la conexión en Windows", variable=keep,
                       bg=BG, fg=TEXT, selectcolor=SURFACE, activebackground=BG,
                       activeforeground=TEXT).pack(anchor="w", pady=12)
        buttons = tk.Frame(dlg, bg=BG)
        buttons.pack(fill="x")
        def accept():
            try:
                self.link(address.get(), code.get(), keep.get())
            except ValueError as exc:
                messagebox.showerror("Vincular", str(exc), parent=dlg)
                return
            dlg.destroy()
        def forget():
            self.stop.set()
            self.queues.clear()
            self.current = ""
            self.store.delete("enlace-pc", "secundaria")
            for panel in self.panels.values():
                panel.set_status("off", "Sin vínculo")
                panel.clear("PC desvinculada")
            self.status.configure(text="Vínculo eliminado de esta PC.", fg=MUTED)
            dlg.destroy()
        if self.current:
            ttk.Button(buttons, text="Olvidar vínculo", command=forget).pack(side="left")
        ttk.Button(buttons, text="Conectar", command=accept).pack(side="right")
        dlg.bind("<Return>", lambda _: accept())

    def link(self, address, key, remember):
        address = parse_address(address)
        cipher(key)
        self.stop.set()
        self.stop = threading.Event()
        self.states.clear()
        self.current = address + "/" + key
        self.remember = remember
        if not remember:
            self.store.delete("enlace-pc", "secundaria")
        self.status.configure(text=f"Conectando con {address}…", fg=WARNING)
        for name in KEYS:
            self.panels[name].clear("Conectando…")
            output = self.queues[name] = queue.Queue(maxsize=1)
            threading.Thread(target=self.receive, args=(address, key, name, output, self.stop),
                             daemon=True, name=f"Enlace-{name}").start()

    @staticmethod
    def receive(address, code, name, output, stop):
        client = LinkClient(address, code)
        try:
            while not stop.is_set():
                try:
                    status, frame = client.read(name)
                except (requests.RequestException, HTTPError, OSError, ValueError):
                    status, frame = "offline", None
                try:
                    output.get_nowait()
                except queue.Empty:
                    pass
                output.put_nowait((status, frame))
                delay = {"online": 0.22, "waiting": 1, "unavailable": 3, "privacy": 2, "denied": 180}.get(status, 4)
                stop.wait(delay)
        finally:
            client.close()

    def poll(self):
        for name, output in self.queues.items():
            try:
                status, frame = output.get_nowait()
            except queue.Empty:
                continue
            panel = self.panels[name]
            if self.states.get(name) != status:
                self.states[name] = status
                if status == "online":
                    panel.set_status("online", "En vivo")
                else:
                    panel.set_status("waiting", "En espera")
                    panel.clear(NOTICES[status])
                if status in ("online", "privacy", "waiting", "unavailable"):
                    text = "Conexión local cifrada · " + self.current.partition("/")[0]
                    if self.remember:
                        self.remember = False
                        if not self.store.set("enlace-pc", "secundaria", self.current):
                            text += " · Windows no pudo guardar el vínculo"
                    self.status.configure(text=text, fg=ACCENT)
                else:
                    self.status.configure(text=NOTICES[status], fg=WARNING)
            if frame is not None:
                panel.set_frame(frame)
        self.root.after(80, self.poll)

    def close(self):
        self.stop.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    SecondaryViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
