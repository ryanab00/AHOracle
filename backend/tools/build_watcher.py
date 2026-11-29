"""Build the AHOracle Watcher as a single Windows .exe (no Python needed to run it).

    pip install -r requirements-dev.txt
    python tools/build_watcher.py          # -> backend/dist/AHOracleWatcher.exe

The packaged watcher has no backend/.env, so unless the user points it somewhere
else it uploads to the public AHOracle API (anonymously) and downloads realm
prices for the in-game tooltips from it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEP = ";" if os.name == "nt" else ":"


def main() -> int:
    import PyInstaller.__main__

    os.chdir(ROOT)
    PyInstaller.__main__.run([
        "watcher_gui.py",
        "--name", "AHOracleWatcher",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        # Vendor reagent prices go into the addon's data file.
        "--add-data", f"{ROOT / 'ahoracle' / 'data'}{SEP}ahoracle/data",
        # pystray picks its platform backend at runtime.
        "--hidden-import", "pystray._win32",
        # The watcher doesn't serve the API or run the analyst.
        "--exclude-module", "fastapi",
        "--exclude-module", "uvicorn",
        "--exclude-module", "anthropic",
        "--exclude-module", "pytest",
        "--specpath", "build",
        "--workpath", "build",
        "--distpath", "dist",
    ])
    exe = ROOT / "dist" / ("AHOracleWatcher.exe" if os.name == "nt" else "AHOracleWatcher")
    print(f"\nBuilt {exe} ({exe.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
