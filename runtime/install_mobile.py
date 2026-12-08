"""
Pure-Python Local & Smartphone Installer for QUIRE-R1 Core
========================================================
Works without bash or pip build steps on:
  - iPhone / iPad: a-Shell, Pythonista, iSH
  - Android:       Termux, Pydroid 3
  - Desktop:       Linux, Chromebook Crostini, macOS

Run:
    python3 runtime/install_mobile.py
"""

from __future__ import annotations

import os
import site
import stat
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent


def _launcher_script(py_exec: str) -> str:
    return (
        f"#!{py_exec}\n"
        '"""QUIRE-R1 Core CLI launcher."""\n'
        "import sys\n"
        f"REPO = {str(REPO_DIR)!r}\n"
        "if REPO not in sys.path:\n"
        "    sys.path.insert(0, REPO)\n"
        "from runtime.quire_r1_cli import main\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n"
    )


def install() -> None:
    # 1. Register `quire_r1` and `runtime` into Python user site-packages via .pth
    candidate_sites = []
    try:
        user_site = site.getusersitepackages()
        if user_site:
            candidate_sites.append(Path(user_site))
    except Exception:
        pass

    # Fallback site-packages for iOS Pythonista / a-Shell if user_site is unavailable
    for p in sys.path:
        if "site-packages" in p and p:
            candidate_sites.append(Path(p))
            break

    pth_installed = None
    for s_dir in candidate_sites:
        try:
            s_dir.mkdir(parents=True, exist_ok=True)
            pth_file = s_dir / "quire_r1.pth"
            pth_file.write_text(f"{REPO_DIR}\n", encoding="utf-8")
            pth_installed = pth_file
            break
        except OSError:
            continue

    # 2. Install executable `quire-r1` CLI shim into appropriate bin directories
    bin_dirs = [Path.home() / ".local" / "bin"]

    # Android Termux uses $PREFIX/bin
    termux_prefix = os.environ.get("PREFIX", "")
    if termux_prefix and Path(termux_prefix).is_dir():
        bin_dirs.append(Path(termux_prefix) / "bin")

    # iPhone a-Shell uses ~/Documents/bin on PATH
    docs_bin = Path.home() / "Documents" / "bin"
    if docs_bin.parent.is_dir() and (
        sys.platform == "ios"
        or "a-Shell" in os.environ.get("HOME", "")
        or "iPhone" in os.environ.get("DEVICE_MODEL", "")
    ):
        bin_dirs.append(docs_bin)

    installed_bins = []
    content = _launcher_script(sys.executable or "/usr/bin/env python3")
    for b_dir in bin_dirs:
        try:
            b_dir.mkdir(parents=True, exist_ok=True)
            target = b_dir / "quire-r1"
            target.write_text(content, encoding="utf-8")
            mode = target.stat().st_mode
            target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            installed_bins.append(target)
        except OSError:
            continue

    print("QUIRE-R1 Core Mobile/Local Python Installation Summary:")
    print(f"  Repository : {REPO_DIR}")
    print(f"  Python     : {sys.executable}")
    print(f"  Package    : {pth_installed or 'Warning: could not write .pth (run from repo root or set PYTHONPATH)'}")
    for b in installed_bins:
        print(f"  Executable : {b}")
    print("\nTest import anywhere with:")
    print('  python3 -c "from quire_r1 import QuireCoProcessor; print(QuireCoProcessor)"')


if __name__ == "__main__":
    install()
