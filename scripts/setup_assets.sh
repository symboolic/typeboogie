#!/bin/zsh
# Prepara gli asset di build in build/assets (o $KEYPIANO_ASSETS):
# soundfont e FluidSynth minimale per l'app distribuibile (macOS 13+).
set -e
ROOT=${0:A:h:h}
A=${KEYPIANO_ASSETS:-$ROOT/build/assets}
mkdir -p "$A/soundfonts" "$A/build-src"
# font, icone, soundfont e mascotte dalla CDN (desktop/assets.lock.json)
python3 "$ROOT"/scripts/fetch_assets.py
cmp -s "$ROOT/assets/audio/GeneralUser-GS.sf2" "$A/soundfonts/GeneralUser-GS.sf2" || cp "$ROOT/assets/audio/GeneralUser-GS.sf2" "$A/soundfonts/"
# versione, URL e SHA-256 del sorgente di FluidSynth: desktop/assets.lock.json (gli stessi dell'archivio dei sorgenti)
read -r V FS_URL FS_SHA < <(python3 -c 'import json,sys; f=json.load(open(sys.argv[1]))["fluidsynth"]; print(f["version"], f["url"], f["sha256"])' "$ROOT/desktop/assets.lock.json")
if [ ! -f "$A/fluidsynth-dist/lib/libfluidsynth.3.dylib" ]; then
  cd "$A/build-src"
  # sorgente verificato prima di estrarlo e compilarlo (si riusa fs.tar.gz se già presente, es. dall'archivio dei sorgenti)
  echo "$FS_SHA  fs.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 || curl -sSfL -o fs.tar.gz "$FS_URL"
  echo "$FS_SHA  fs.tar.gz" | shasum -a 256 -c - >/dev/null \
    || { echo "FluidSynth: checksum del sorgente non corrispondente"; exit 1; }
  tar xzf fs.tar.gz
  cmake -S fluidsynth-$V -B fluidsynth-$V/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=13.0 -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_INSTALL_PREFIX="$A/fluidsynth-dist" \
    -Denable-framework=off -Denable-portaudio=off -Denable-libsndfile=off -Denable-readline=off -Denable-dbus=off \
    -Denable-jack=off -Denable-pulseaudio=off -Denable-pipewire=off -Denable-sdl3=off -Denable-ladspa=off \
    -Denable-openmp=off -Denable-systemd=off -Denable-native-dls=off -DCMAKE_DISABLE_FIND_PACKAGE_GLib2=ON
  cmake --build fluidsynth-$V/build && cmake --install fluidsynth-$V/build
fi
echo "asset pronti in $A"
