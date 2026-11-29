"""Desktop integration for the watcher: start with Windows, single instance, tray icon.

Start with Windows uses the per-user Run key (no admin rights, shows up in
Task Manager > Startup apps, where users can also turn it off):
    HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run  "AHOracleWatcher" = "<exe>" --minimized
"""
from __future__ import annotations

import socket
import sys
import threading
from pathlib import Path
from typing import Callable

APP_NAME = "AHOracleWatcher"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
INSTANCE_PORT = 47231   # localhost only; a second launch asks the first to show itself


# ─── Start with Windows ──────────────────────────────────────────────────

def startup_supported() -> bool:
    return sys.platform == "win32"


def launch_command(script: Path | None = None) -> str:
    """Command line that starts the watcher hidden in the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")   # no console window
    return f'"{pyw if pyw.exists() else exe}" "{script or Path(__file__).resolve().parent.parent / "watcher_gui.py"}" --minimized'


def startup_enabled(name: str = APP_NAME) -> bool:
    if not startup_supported():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, name)
            return True
    except FileNotFoundError:
        return False


def set_startup(enabled: bool, name: str = APP_NAME, command: str | None = None) -> None:
    if not startup_supported():
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command or launch_command())
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


# ─── Single instance ─────────────────────────────────────────────────────

class InstanceLock:
    """Holds the single-instance port; close() releases it."""

    def __init__(self, srv: socket.socket):
        self._srv = srv

    def close(self) -> None:
        # On Linux a plain close() doesn't wake a thread blocked in accept(),
        # which keeps the port busy; shutdown() does. Windows raises here
        # (not connected) but its close() already wakes accept().
        try:
            self._srv.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._srv.close()


def claim_single_instance(on_show: Callable[[], None], port: int = INSTANCE_PORT) -> InstanceLock | None:
    """Become the only running watcher. Returns the lock (keep it open until
    exit), or None if another watcher is running; that one is asked to show
    its window."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        # Lets a new watcher bind while the last one's connections sit in
        # TIME_WAIT; on POSIX this still refuses a second active listener.
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", port))
    except OSError:
        srv.close()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return None
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                try:
                    if conn.recv(16).startswith(b"show"):
                        on_show()
                except OSError:
                    pass

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return InstanceLock(srv)


# ─── Tray icon image ─────────────────────────────────────────────────────

def icon_image(size: int = 64):
    """A gold coin with an 'A' (drawn, so no image file to ship)."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size // 16
    d.ellipse((pad, pad, size - pad, size - pad), fill=(251, 179, 21, 255),
              outline=(122, 84, 6, 255), width=max(2, size // 20))
    try:
        font = ImageFont.load_default(size=int(size * 0.55))
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    d.text((size / 2, size / 2), "A", fill=(40, 26, 0, 255), font=font, anchor="mm")
    return img
