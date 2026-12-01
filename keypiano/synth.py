"""Load FluidSynth from the bundle or a prepared development asset directory."""

from __future__ import annotations

import ctypes.util
import importlib
import os
import sys
from pathlib import Path

_dll_directories = []  # Keep Windows DLL search-directory handles alive.


def load_fluidsynth():
    frozen = getattr(sys, "frozen", False)
    library = None
    if sys.platform == "win32":
        if frozen:
            folder = Path(sys._MEIPASS) / "fluidsynth/bin"
        elif override := os.environ.get("KEYPIANO_FLUIDSYNTH_DIR"):
            folder = Path(override)
        else:
            assets = Path(os.environ.get(
                "KEYPIANO_ASSETS", Path(__file__).resolve().parents[1] / "build/assets"
            ))
            folder = assets / "fluidsynth/bin"
        folder = folder.resolve()
        library = next((folder / name for name in (
            "libfluidsynth-3.dll", "fluidsynth-3.dll", "libfluidsynth.dll"
        ) if (folder / name).is_file()), None)
        if library is None:
            raise ImportError("FluidSynth DLL missing: run scripts/setup_windows.ps1")
        _dll_directories.append(os.add_dll_directory(str(folder)))
    elif frozen:
        library = Path(sys._MEIPASS) / "fluidsynth/lib/libfluidsynth.3.dylib"
    elif sys.platform == "darwin":
        os.environ.setdefault("HOMEBREW_PREFIX", "/opt/homebrew")

    original = ctypes.util.find_library
    working_directory = None
    try:
        if sys.platform == "win32":
            # pyfluidsynth adds CWD to DLL search at import. Restrict it to the
            # prepared library folder; this import precedes engine/listener threads.
            working_directory = Path.cwd()
            os.chdir(folder)
        if library is not None:
            ctypes.util.find_library = lambda name: (
                str(library) if "fluidsynth" in name else original(name)
            )
        return importlib.import_module("fluidsynth")
    finally:
        ctypes.util.find_library = original
        if working_directory is not None:
            os.chdir(working_directory)
