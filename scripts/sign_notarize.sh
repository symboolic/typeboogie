#!/bin/zsh
# Firma Developer ID di Symboolic (hardened runtime) e notarizzazione Apple di un Typeboogie.app già costruito,
# poi lo zip da distribuire. Usato da build_dist.sh in locale e dal job «sign» della CI (che non esegue altro codice).
#   scripts/sign_notarize.sh <Typeboogie.app> [<zip di uscita>]
# KEYPIANO_SIGN_ID=- firma ad-hoc (build di prova, niente notarizzazione).
# Notarizzazione: profilo «typeboogie» del portachiavi (xcrun notarytool store-credentials typeboogie …) oppure
# Apple ID + password specifica per l'app (NOTARY_APPLE_ID / NOTARY_PASSWORD / NOTARY_TEAM_ID) o chiave API di
# App Store Connect (NOTARY_KEY_PATH / NOTARY_KEY_ID / NOTARY_ISSUER). KEYPIANO_REQUIRE_NOTARY=1: senza credenziali è un errore.
set -e
ROOT=${0:A:h:h}
APP=${1:?uso: sign_notarize.sh <Typeboogie.app> [<zip>]}; APP=${APP:A}
ZIP=${2:+${2:A}}
[ -d "$APP/Contents/MacOS" ] || { echo "non è un bundle: $APP"; exit 1; }
SIGN_ID=${KEYPIANO_SIGN_ID:-$(security find-identity -v -p codesigning | grep "Developer ID Application" | grep -v REVOKED | head -1 | awk '{print $2}')}
[ -n "$SIGN_ID" ] || { echo "nessuna identità «Developer ID Application» nel portachiavi (KEYPIANO_SIGN_ID=- per una build di prova)"; exit 1; }
if [ "$SIGN_ID" = "-" ]; then SIGN_OPTS=(--timestamp=none); else SIGN_OPTS=(--timestamp --options runtime); fi
[ "$SIGN_ID" = "-" ] && [ -n "$KEYPIANO_REQUIRE_NOTARY" ] && { echo "firma ad-hoc e notarizzazione obbligatoria sono incompatibili"; exit 1; }
ENTITLEMENTS="$ROOT/desktop/src-tauri/Entitlements.plist"
NOTARY_PROFILE=${KEYPIANO_NOTARY_PROFILE:-typeboogie}
WORK=$(mktemp -d -t typeboogie-sign)
trap 'rm -rf "$WORK"' EXIT

echo "→ firma"
ENGINE="$APP/Contents/Resources/engine"
# ogni Mach-O del motore firmato singolarmente (la notarizzazione non accetta --deep né binari senza firma)
if [ -d "$ENGINE" ]; then
  find "$ENGINE" -type f -print0 | xargs -0 file | grep 'Mach-O' | cut -d: -f1 | while read -r f; do
    if file "$f" | grep -q executable; then
      codesign --force "${SIGN_OPTS[@]}" --entitlements "$ENTITLEMENTS" --sign "$SIGN_ID" "$f"
    else
      codesign --force "${SIGN_OPTS[@]}" --sign "$SIGN_ID" "$f"
    fi
  done
  # un Python «framework» (es. quello di python.org) va firmato come bundle, non solo il suo binario
  find "$ENGINE" -type d -name "*.framework" | while read -r fw; do
    for v in "$fw"/Versions/*(N/); do [ -L "$v" ] || codesign --force "${SIGN_OPTS[@]}" --sign "$SIGN_ID" "$v"; done
  done
fi
# il bundle per ultimo, senza --deep: il motore dentro Resources è già firmato
codesign --force "${SIGN_OPTS[@]}" --entitlements "$ENTITLEMENTS" --sign "$SIGN_ID" --identifier com.symboolic.keypiano "$APP"
codesign --verify --deep --strict "$APP"
if [ "$SIGN_ID" != "-" ]; then
  # lo stesso requisito che l'updater pretende: team Symboolic, Developer ID, identificativo dell'app
  REQ='identifier "com.symboolic.keypiano" and anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = "679YTWB626"'
  codesign --verify --deep --strict "-R=$REQ" "$APP" || { echo "la firma non soddisfa il requisito dell'updater"; exit 1; }
fi
if [ -n "$KEYPIANO_EXPECT_VERSION" ]; then
  v=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP/Contents/Info.plist")
  [ "$v" = "$KEYPIANO_EXPECT_VERSION" ] || { echo "versione del bundle $v diversa da $KEYPIANO_EXPECT_VERSION"; exit 1; }
fi

if [ "$SIGN_ID" != "-" ]; then
  echo "→ notarizzazione"
  if [ -n "$NOTARY_KEY_PATH" ]; then NOTARY_AUTH=(--key "$NOTARY_KEY_PATH" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER")
  elif [ -n "$NOTARY_APPLE_ID" ]; then NOTARY_AUTH=(--apple-id "$NOTARY_APPLE_ID" --team-id "${NOTARY_TEAM_ID:-679YTWB626}" --password "$NOTARY_PASSWORD")
  elif xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1; then NOTARY_AUTH=(--keychain-profile "$NOTARY_PROFILE")
  else NOTARY_AUTH=(); fi
  if [ ${#NOTARY_AUTH} -gt 0 ]; then
    ditto -c -k --keepParent "$APP" "$WORK/notarize.zip"
    xcrun notarytool submit "$WORK/notarize.zip" "${NOTARY_AUTH[@]}" --wait --output-format json > "$WORK/notary.json" || true
    if ! grep -q '"status" *: *"Accepted"' "$WORK/notary.json"; then
      cat "$WORK/notary.json"; id=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("id",""))' "$WORK/notary.json" 2>/dev/null)
      [ -n "$id" ] && xcrun notarytool log "$id" "${NOTARY_AUTH[@]}"
      echo "notarizzazione rifiutata"; exit 1
    fi
    xcrun stapler staple "$APP"
    spctl -a -vv "$APP"
  elif [ -n "$KEYPIANO_REQUIRE_NOTARY" ]; then
    echo "credenziali di notarizzazione mancanti"; exit 1
  else
    echo "  ⚠️  niente credenziali di notarizzazione: app firmata ma non notarizzata"
  fi
fi

if [ -n "$ZIP" ]; then
  echo "→ zip"
  rm -f "$ZIP"; mkdir -p "${ZIP:h}"
  cp "$ROOT/scripts/LEGGIMI.txt" "$WORK/LEGGIMI.txt"
  (cd "${APP:h}" && ditto -c -k --sequesterRsrc --keepParent "${APP:t}" "$ZIP")
  (cd "$WORK" && zip -q "$ZIP" LEGGIMI.txt)
  echo "  $ZIP"
fi
