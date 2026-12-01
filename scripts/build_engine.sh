#!/bin/zsh
# Motore KeyPiano autonomo (Python, FluidSynth, soundfont inclusi) → desktop/engine-dist/keypiano-engine/
set -e
ROOT=${0:A:h:h}; cd "$ROOT"
ASSETS=${KEYPIANO_ASSETS:-$ROOT/build/assets}
rm -rf build/engine desktop/engine-dist
uv run --frozen python scripts/collect_licenses.py build/third-party
uv run pyinstaller --noconfirm --clean --name keypiano-engine \
  --distpath desktop/engine-dist --workpath build/engine --specpath build/engine \
  --add-binary "$ASSETS/fluidsynth-dist/lib/libfluidsynth.3.dylib:fluidsynth/lib" \
  --add-data "$ASSETS/soundfonts/GeneralUser-GS.sf2:assets" \
  --add-data "$ROOT/build/third-party:licenses" \
  --paths "$ROOT" --collect-submodules keypiano --collect-submodules pynput \
  --hidden-import link --hidden-import _link \
  --exclude-module tkinter --exclude-module PyInstaller \
  scripts/pyi_engine.py > build/engine.log 2>&1 || { tail -30 build/engine.log; exit 1; }
du -sh desktop/engine-dist/keypiano-engine
