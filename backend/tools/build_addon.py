"""Package the in-game addon as a zip players extract into Interface\\AddOns.

    python tools/build_addon.py            # -> backend/dist/AHOracle-<version>.zip

The zip holds one top-level AHOracle/ folder, the layout every addon manager
and the "extract into AddOns" instructions expect. The version comes from the
TOC's "## Version:" line.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT.parent / "addon" / "AHOracle"
SHIPPED = {".lua", ".toc", ".xml", ".tga", ".blp"}


def addon_version(toc: Path) -> str:
    m = re.search(r"^## Version:\s*(\S+)", toc.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit(f"No '## Version:' line in {toc}")
    return m.group(1)


def build(out_dir: Path = ROOT / "dist") -> Path:
    toc = ADDON / "AHOracle.toc"
    version = addon_version(toc)
    listed = [ln.strip() for ln in toc.read_text(encoding="utf-8").splitlines()
              if ln.strip() and not ln.startswith("#")]
    missing = [f for f in listed if not (ADDON / f).is_file()]
    if missing:
        raise SystemExit(f"TOC lists missing files: {missing}")

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"AHOracle-{version}.zip"
    files = sorted(p for p in ADDON.rglob("*") if p.is_file() and p.suffix.lower() in SHIPPED)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, Path("AHOracle") / p.relative_to(ADDON))
    return out


def main() -> int:
    out = build()
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    print(f"Built {out} ({out.stat().st_size / 1e3:.0f} KB): {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
