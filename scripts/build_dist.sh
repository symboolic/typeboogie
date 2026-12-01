#!/bin/zsh
# Crea dist/Typeboogie.app (Tauri + motore Python incluso), lo firma e notarizza (scripts/sign_notarize.sh)
# e prepara lo zip da distribuire.
set -e
ROOT=${0:A:h:h}; cd "$ROOT"
VERSION=${KEYPIANO_VERSION:-$(grep '__version__' keypiano/__init__.py | cut -d'"' -f2)}
# firma e notarizzazione: scripts/sign_notarize.sh (lo stesso script del job «sign» della CI).
# KEYPIANO_SIGN_ID=- fa una build di prova firmata ad-hoc.

# versione allineata ovunque
sed -i '' "s/\"version\": \"[0-9.]*\"/\"version\": \"$VERSION\"/" desktop/src-tauri/tauri.conf.json
sed -i '' "s/^version = \"[0-9.]*\"/version = \"$VERSION\"/" desktop/src-tauri/Cargo.toml

echo "→ asset (font, icone, soundfont, mascotte dalla CDN)"
python3 scripts/fetch_assets.py

echo "→ motore"
./scripts/build_engine.sh

echo "→ app Tauri"
(cd desktop/src-tauri && cargo tauri build --bundles app > "$ROOT/build/tauri.log" 2>&1) || { tail -30 build/tauri.log; exit 1; }
rm -rf dist && mkdir -p dist
ditto desktop/src-tauri/target/release/bundle/macos/Typeboogie.app dist/Typeboogie.app
# icona chiara/scura (macOS 26): AppIcon.icon compilata nel bundle; icon.icns resta il ripiego
if [ -d desktop/src-tauri/AppIcon.icon ]; then
  xcrun actool "$ROOT/desktop/src-tauri/AppIcon.icon" --compile "$ROOT/dist/Typeboogie.app/Contents/Resources" --platform macosx \
    --minimum-deployment-target 14.0 --app-icon AppIcon --output-partial-info-plist "$ROOT/build/icon-partial.plist" >/dev/null
  /usr/libexec/PlistBuddy -c "Add :CFBundleIconName string AppIcon" dist/Typeboogie.app/Contents/Info.plist 2>/dev/null || \
    /usr/libexec/PlistBuddy -c "Set :CFBundleIconName AppIcon" dist/Typeboogie.app/Contents/Info.plist
fi
scripts/sign_notarize.sh dist/Typeboogie.app "dist/Typeboogie-$VERSION-macOS-arm64.zip"
cp scripts/LEGGIMI.txt dist/
ls -la dist
