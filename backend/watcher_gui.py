import tkinter as tk
from tkinter import filedialog, simpledialog
import threading
import queue
import time
import webbrowser
from pathlib import Path
from datetime import datetime

from ahoracle import desktop
from ahoracle.addon_data import client_dir_of, realms_from_results, update_installed_addons
from ahoracle.config import (PUBLIC_API_URL, PUBLIC_SITE_URL, describe_target, find_addon_files,
                              load as load_config, save as save_config)
from ahoracle.sources import source_for
from ahoracle.uploader import format_result, process_files

VERSION = "0.7.0"
BG        = "#1e1e2e"
BG_PANEL  = "#282a36"
BG_LOG    = "#11111b"
FG        = "#f8f8f2"
FG_DIM    = "#6272a4"
ACCENT    = "#8be9fd"
OK_GREEN  = "#50fa7b"
WARN_YEL  = "#f1fa8c"
ERR_RED   = "#ff5555"


def _target(cfg: dict) -> str:
    return describe_target(cfg)

class WatcherApp:
    def __init__(self, root: tk.Tk, minimized: bool = False):
        self.root = root
        self.root.title(f"AHOracle Watcher · v{VERSION}")
        self.root.geometry("900x600")
        self.root.configure(bg=BG)
        
        self.queue = queue.Queue()
        self.is_ingesting = False
        self.watch_thread = None
        
        self.cfg = load_config()
        self.cfg["region"] = self.cfg.get("region") or "US"
        self.files = self._resolve_files()
        self.realms_by_client: dict = {}
        self._build_ui()

        # Closing the window keeps the watcher running in the tray.
        self.tray = None
        self._tray_hint_shown = False
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self._start_tray()
        if minimized and self.tray:
            self.root.withdraw()

        self.root.after(100, self._poll_queue)

        if self.files:
            self._start_watcher()
        else:
            self.queue.put(("log_err", "No AH addon data found. Use 'Add file...' to pick one."))

    def _resolve_files(self) -> list[Path]:
        """Configured files, or every supported addon file on this machine."""
        if self.cfg.get("sv_files"):
            return [Path(p) for p in self.cfg["sv_files"] if Path(p).exists()]
        return find_addon_files()

    def _files_label(self) -> str:
        names = sorted({source_for(f).label for f in self.files if source_for(f)})
        return f"{len(self.files)} file(s): {', '.join(names)}" if self.files else "None found"

    def _build_ui(self):
        # 1. Header
        header = tk.Frame(self.root, bg=BG, padx=15, pady=10)
        header.pack(side="top", fill="x")
        tk.Label(header, text="AHOracle Watcher", font=("Segoe UI", 16, "bold"), bg=BG, fg=FG).pack(side="left")
        self.status_lbl = tk.Label(header, text="Idle", font=("Segoe UI", 10), bg=BG, fg=FG_DIM)
        self.status_lbl.pack(side="right")

        # 2. Info Panel
        panel = tk.Frame(self.root, bg=BG_PANEL, padx=15, pady=10)
        panel.pack(side="top", fill="x", padx=10)
        
        row1 = tk.Frame(panel, bg=BG_PANEL)
        row1.pack(fill="x", pady=5)
        tk.Label(row1, text="Addon data", width=10, anchor="w", bg=BG_PANEL, fg=FG_DIM).pack(side="left")
        self.lbl_sv = tk.Label(row1, text=self._files_label(), bg=BG_PANEL, fg=FG)
        self.lbl_sv.pack(side="left", padx=10)
        tk.Button(row1, text="Add file...", command=self._on_browse_sv, bg=BG_PANEL, fg=ACCENT, relief="flat").pack(side="right")

        row2 = tk.Frame(panel, bg=BG_PANEL)
        row2.pack(fill="x", pady=5)
        tk.Label(row2, text="Sending to", width=10, anchor="w", bg=BG_PANEL, fg=FG_DIM).pack(side="left")
        self.lbl_db = tk.Label(row2, text=_target(self.cfg), bg=BG_PANEL, fg=FG)
        self.lbl_db.pack(side="left", padx=10)
        tk.Button(row2, text="Change...", command=self._on_change_db, bg=BG_PANEL, fg=ACCENT, relief="flat").pack(side="right")
        tk.Button(row2, text="Upload key...", command=self._on_upload_key, bg=BG_PANEL, fg=ACCENT, relief="flat").pack(side="right", padx=5)

        if desktop.startup_supported():
            row3 = tk.Frame(panel, bg=BG_PANEL)
            row3.pack(fill="x", pady=5)
            self.var_startup = tk.BooleanVar(value=desktop.startup_enabled())
            tk.Checkbutton(row3, text="Start with Windows (hidden in the tray)", variable=self.var_startup,
                           command=self._on_toggle_startup, bg=BG_PANEL, fg=FG, selectcolor=BG_LOG,
                           activebackground=BG_PANEL, activeforeground=FG).pack(side="left")
            tk.Label(row3, text="Closing this window keeps the watcher running in the tray.",
                     bg=BG_PANEL, fg=FG_DIM).pack(side="right")

        # 3. Buttons (Pack at BOTTOM before the log area!)
        btn_frame = tk.Frame(self.root, bg=BG, padx=15, pady=15)
        btn_frame.pack(side="bottom", fill="x")
        
        self.btn_ingest = tk.Button(btn_frame, text="Ingest now", command=self._on_ingest_now, bg=BG_PANEL, fg=FG, relief="flat", width=15)
        self.btn_ingest.pack(side="left")
        tk.Button(btn_frame, text="Clear log", command=self._on_clear_log, bg=BG_PANEL, fg=FG, relief="flat", width=15).pack(side="left", padx=10)
        tk.Button(btn_frame, text="Quit", command=self.quit_app, bg=BG_PANEL, fg=ERR_RED, relief="flat", width=15).pack(side="right")
        tk.Button(btn_frame, text="Hide to tray", command=self.hide_to_tray, bg=BG_PANEL, fg=FG, relief="flat", width=15).pack(side="right", padx=10)

        # 4. Log Area (Pack last, it will fill the middle space)
        log_frame = tk.Frame(self.root, bg=BG_PANEL, padx=15, pady=10)
        log_frame.pack(side="top", fill="both", expand=True, padx=10, pady=(0, 10))
        
        tk.Label(log_frame, text="ACTIVITY LOG", bg=BG_PANEL, fg=FG_DIM, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        
        self.log_text = tk.Text(log_frame, bg=BG_LOG, fg=FG, font=("Consolas", 10), relief="flat", wrap="word")
        self.log_text.pack(fill="both", expand=True, pady=5)
        self.log_text.tag_config("error", foreground=ERR_RED)
        self.log_text.tag_config("success", foreground=OK_GREEN)
        self.log_text.tag_config("info", foreground=ACCENT)

    def _append_log(self, msg: str, tag: str = "info"):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert("end", f"{ts}  {msg}\n", tag)
        self.log_text.see("end")

    def _set_status(self, text: str, color: str):
        self.status_lbl.config(text=text, fg=color)
        if self.tray:
            self.tray.title = f"AHOracle Watcher: {text}"

    def _poll_queue(self):
        try:
            while True:
                msg_type, data = self.queue.get_nowait()
                if msg_type == "log": self._append_log(data)
                elif msg_type == "log_err": self._append_log(data, "error")
                elif msg_type == "log_ok": self._append_log(data, "success")
                elif msg_type == "status": self._set_status(data[0], data[1])
                elif msg_type == "call": data()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _on_browse_sv(self):
        path = filedialog.askopenfilename(title="Select SavedVariables file", filetypes=[("Lua files", "*.lua")])
        if not path:
            return
        if source_for(path) is None:
            self.queue.put(("log_err", f"{Path(path).name} is not from a supported AH addon."))
            return
        if Path(path) not in self.files:
            self.files.append(Path(path))
        self.cfg["sv_files"] = [str(f) for f in self.files]
        save_config(self.cfg)
        self.lbl_sv.config(text=self._files_label())
        self._start_watcher()

    def _on_change_db(self):
        current = self.cfg.get("db_url") or self.cfg.get("api_url") or PUBLIC_API_URL
        url = simpledialog.askstring(
            "Send data to",
            "AHOracle server (https://...) or a database URL (postgresql://..., sqlite:///...).\n"
            "Leave empty for the public AHOracle server.",
            initialvalue=current)
        if url is None:
            return
        url = url.strip()
        self.cfg["db_url"] = self.cfg["api_url"] = None
        if url.startswith(("http://", "https://")):
            self.cfg["api_url"] = url
        elif url:
            self.cfg["db_url"] = url
        save_config(self.cfg)
        self.lbl_db.config(text=_target(self.cfg))

    def _on_upload_key(self):
        """Paste the key from the site (Upload page: sign in, Create watcher key)."""
        page = f"{PUBLIC_SITE_URL}/upload"
        if not self.cfg.get("api_key"):
            webbrowser.open(page)
        key = simpledialog.askstring(
            "Upload key",
            f"Sign in on {page}, click 'Create watcher key', and paste the key here.\n"
            "Leave empty to upload without a key (if the server allows it).",
            initialvalue=self.cfg.get("api_key") or "", parent=self.root)
        if key is None:
            return
        key = key.strip()
        if key and not key.startswith("aho_"):
            self.queue.put(("log_err", "That isn't an upload key (they start with aho_)."))
            return
        self.cfg["api_key"] = key or None
        save_config(self.cfg)
        self.lbl_db.config(text=_target(self.cfg))
        self.queue.put(("log_ok" if key else "log", "Upload key saved." if key else "Upload key removed."))

    def _on_ingest_now(self):
        if self.is_ingesting:
            self.queue.put(("log_err", "Ingest already in progress."))
            return
        if not self.files:
            self.queue.put(("log_err", "No addon data files."))
            return

        self.is_ingesting = True
        self.btn_ingest.config(state="disabled")
        self.queue.put(("log", "Manual ingest requested."))
        threading.Thread(target=self._ingest_once, args=(list(self.files),), daemon=True).start()

    def _start_watcher(self):
        if self.watch_thread and self.watch_thread.is_alive(): return
        self.watch_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.watch_thread.start()

    def _watch_loop(self):
        self.queue.put(("status", ("Watching", OK_GREEN)))
        self.queue.put(("log", f"Watching {self._files_label()}"))
        mtimes: dict[Path, float] = {}
        pending: dict[Path, float] = {}
        first = True
        while True:
            try:
                for f in list(self.files):
                    m = f.stat().st_mtime if f.exists() else None
                    if mtimes.get(f) != m:
                        mtimes[f] = m
                        if not first and m is not None:
                            pending[f] = time.time()
                first = False
                ready = [f for f, t in pending.items() if time.time() - t > 3]
                if ready and not self.is_ingesting:
                    for f in ready:
                        pending.pop(f)
                    self.queue.put(("log", f"{len(ready)} file(s) changed. Importing..."))
                    self.is_ingesting = True
                    self._ingest_once(ready)
            except Exception as e:
                self.queue.put(("log_err", f"Watch error: {e}"))
            time.sleep(2)

    def _ingest_once(self, files: list[Path]):
        self.queue.put(("status", ("Importing...", WARN_YEL)))
        touched = set()
        try:
            for f in files:
                src = source_for(f)
                self.queue.put(("log", f"{src.label if src else '?'}: {f} -> {_target(self.cfg)}"))
                try:
                    mode, results = process_files([f], self.cfg)
                except Exception as e:
                    self.queue.put(("log_err", f"  failed: {e}"))
                    if "HTTP 401" in str(e):
                        self.queue.put(("log_err", "  The server needs an upload key: click 'Upload key...' above."))
                    continue
                if not results:
                    self.queue.put(("log", "  (nothing to import)"))
                for r in results:
                    kind = "log_ok" if r.get("status") == "accepted" else "log"
                    self.queue.put((kind, f"  [{mode}] {format_result(r)}"))
                client = client_dir_of(f)
                self.realms_by_client.setdefault(client, set()).update(realms_from_results(results))
                touched.add(client)
            update_installed_addons({c: self.realms_by_client.get(c, set()) for c in touched},
                                    self.cfg, log=lambda m: self.queue.put(("log_ok", m.strip())))
            self.queue.put(("status", ("Watching", OK_GREEN)))
            self.queue.put(("log_ok", "Import complete."))
        finally:
            self.is_ingesting = False
            self.root.after(0, lambda: self.btn_ingest.config(state="normal"))

    # ── Tray / startup ────────────────────────────────────────────────
    def _start_tray(self):
        try:
            import pystray
        except ImportError:
            self.queue.put(("log", "Tray icon unavailable (pystray not installed); closing the window quits."))
            return
        call = lambda fn: (lambda icon=None, item=None: self.queue.put(("call", fn)))  # run on the Tk thread
        menu = pystray.Menu(
            pystray.MenuItem("Open", call(self.show_window), default=True),
            pystray.MenuItem("Import now", call(self._on_ingest_now)),
            pystray.MenuItem("Start with Windows", call(self._toggle_startup_from_tray),
                             checked=lambda item: desktop.startup_enabled(),
                             visible=desktop.startup_supported()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", call(self.quit_app)),
        )
        self.tray = pystray.Icon(desktop.APP_NAME, desktop.icon_image(), "AHOracle Watcher", menu)
        self.tray.run_detached()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide_to_tray(self):
        if not self.tray:
            self.quit_app()
            return
        self.root.withdraw()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            try:
                self.tray.notify("Still watching for new scans. Right-click the tray icon to open or quit.",
                                 "AHOracle Watcher")
            except Exception:
                pass

    def quit_app(self):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def _set_startup(self, enabled: bool):
        try:
            desktop.set_startup(enabled)
            self.queue.put(("log_ok", "Will start with Windows." if enabled else "Won't start with Windows."))
        except OSError as e:
            self.queue.put(("log_err", f"Couldn't change startup setting: {e}"))
        if hasattr(self, "var_startup"):
            self.var_startup.set(desktop.startup_enabled())
        if self.tray:
            self.tray.update_menu()

    def _on_toggle_startup(self):
        self._set_startup(self.var_startup.get())

    def _toggle_startup_from_tray(self):
        self._set_startup(not desktop.startup_enabled())

    def _on_clear_log(self):
        self.log_text.delete("1.0", "end")

def _selftest(report: Path) -> int:
    """Check a packaged build works without sending anything: find and parse the
    addon files, resolve the target, build an addon data file. Writes `report`."""
    import sys
    import traceback
    from ahoracle.config import APP_DIR
    from ahoracle.export import addon_data_lua
    from ahoracle.uploader import context_from, load_records
    lines = [f"AHOracle Watcher {VERSION} selftest", f"frozen: {getattr(sys, 'frozen', False)}"]
    ok = True
    try:
        cfg = load_config()
        cfg["region"] = cfg.get("region") or "US"
        lines.append(f"config: {APP_DIR}")
        lines.append(f"target: {describe_target(cfg)}")
        files = find_addon_files()
        lines.append(f"addon files found: {len(files)}")
        for f in files:
            try:
                recs = load_records([f], context_from(cfg))
                kinds = {}
                for r in recs:
                    kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
                lines.append(f"  ok   {source_for(f).label:<16} {f.name:<16} {kinds}")
            except Exception as e:
                ok = False
                lines.append(f"  FAIL {f}: {type(e).__name__}: {e}")
        lua = addon_data_lua([], "selftest", 0)
        lines.append(f"addon data file builds: {len(lua)} bytes, vendor prices included: {'[\"vendor\"]' in lua}")
    except Exception:
        ok = False
        lines.append(traceback.format_exc())
    lines.append("RESULT: " + ("OK" if ok else "FAILED"))
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        sys.exit(_selftest(Path(sys.argv[2])))
    minimized = "--minimized" in sys.argv
    app = None
    # Only one watcher at a time; launching again just shows the running one.
    lock = desktop.claim_single_instance(lambda: app and app.queue.put(("call", app.show_window)))
    if lock is None:
        sys.exit(0)
    root = tk.Tk()
    app = WatcherApp(root, minimized=minimized)
    root.mainloop()