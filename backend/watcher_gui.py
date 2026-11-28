import tkinter as tk
from tkinter import filedialog, simpledialog
import threading
import queue
import time
from pathlib import Path
from datetime import datetime

from ahoracle.addon_data import client_dir_of, realms_from_results, update_installed_addons
from ahoracle.config import find_addon_files, load as load_config, save as save_config
from ahoracle.db import default_db_url
from ahoracle.sources import source_for
from ahoracle.uploader import format_result, process_files

VERSION = "0.4.0"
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
    """Where scans go: the API in upload mode, else the local database."""
    if cfg.get("api_url") and cfg.get("api_key"):
        return cfg["api_url"]
    return cfg.get("db_url") or default_db_url()

class WatcherApp:
    def __init__(self, root: tk.Tk):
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
        tk.Label(row2, text="Database", width=10, anchor="w", bg=BG_PANEL, fg=FG_DIM).pack(side="left")
        self.lbl_db = tk.Label(row2, text=_target(self.cfg), bg=BG_PANEL, fg=FG)
        self.lbl_db.pack(side="left", padx=10)
        tk.Button(row2, text="Change...", command=self._on_change_db, bg=BG_PANEL, fg=ACCENT, relief="flat").pack(side="right")

        # 3. Buttons (Pack at BOTTOM before the log area!)
        btn_frame = tk.Frame(self.root, bg=BG, padx=15, pady=15)
        btn_frame.pack(side="bottom", fill="x")
        
        self.btn_ingest = tk.Button(btn_frame, text="Ingest now", command=self._on_ingest_now, bg=BG_PANEL, fg=FG, relief="flat", width=15)
        self.btn_ingest.pack(side="left")
        tk.Button(btn_frame, text="Clear log", command=self._on_clear_log, bg=BG_PANEL, fg=FG, relief="flat", width=15).pack(side="left", padx=10)
        tk.Button(btn_frame, text="Quit", command=self.root.quit, bg=BG_PANEL, fg=ERR_RED, relief="flat", width=15).pack(side="right")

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

    def _poll_queue(self):
        try:
            while True:
                msg_type, data = self.queue.get_nowait()
                if msg_type == "log": self._append_log(data)
                elif msg_type == "log_err": self._append_log(data, "error")
                elif msg_type == "log_ok": self._append_log(data, "success")
                elif msg_type == "status": self._set_status(data[0], data[1])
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
        url = simpledialog.askstring("Database URL", "Enter Database URL:", initialvalue=self.cfg.get("db_url", ""))
        if url:
            self.cfg["db_url"] = url
            save_config(self.cfg)
            self.lbl_db.config(text=_target(self.cfg))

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

    def _on_clear_log(self):
        self.log_text.delete("1.0", "end")

if __name__ == "__main__":
    root = tk.Tk()
    app = WatcherApp(root)
    root.mainloop()