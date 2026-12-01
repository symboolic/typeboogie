# Typeboogie

A menu bar app for macOS and Windows that turns your typing into music. While you type in any app, a backing track
plays in a loop and every key press becomes an improvised piano melody on top of it. A small 3D piano mascot dances
along.

Typeboogie observes the **physical position** and **timing** of keys; it never saves the text you type. On macOS,
Secure Input silences password fields. Windows has no equivalent guarantee: pause the app when typing sensitive
information. The app does not save keystrokes or send them over the network.

## Download

- **macOS** (Apple Silicon, macOS 14+): [Typeboogie-macOS-arm64.zip](https://github.com/symboolic/typeboogie/releases/latest/download/Typeboogie-macOS-arm64.zip) — signed and notarized, updates itself.
- **Windows** (x64): [Typeboogie-windows-x64-setup.exe](https://github.com/symboolic/typeboogie/releases/latest/download/Typeboogie-windows-x64-setup.exe) — not code-signed yet (SmartScreen: *More info → Run anyway*); the app tells you when a new version is out.

## How typing becomes music

| Gesture | Effect |
|---|---|
| Key position (left→right, bottom row→numbers) | register (low→high); the zone drifts gradually |
| Typing speed | dynamics (faster = louder) and note length |
| Shift | accent + double stop |
| Keys pressed together (within 25 ms) | played as a chord |
| Space | breath; resolves tension notes |
| Enter | cadence: an arpeggio that closes the phrase |
| Backspace | a softer step down |
| Tab | chord tone + octave |
| Pause > 1.4 s | new phrase; sometimes recalls the previous motif, varied |
| Cmd/Ctrl + key | silent (shortcuts) |

The current harmony guides the melody. **Improvisation** sets how free it is: leaps, chromatic
passing notes, ornaments, motif variations. Styles: late-night jazz, ambient, classical, lo-fi.

## Ensemble (LAN)

**Solo** or **Multiplayer ▸ Host / Client**. The host plays the backing and everyone's notes and decides the harmony;
clients generate notes and send them to the host. Tempo is shared with Ableton Link; peers find each other via
multicast/broadcast and exchange notes over unicast. Only generated notes travel on the network, never keys.

**Trusted networks only:** peers are not authenticated and traffic is not encrypted. The app announces a neutral,
music-themed alias, never the computer name.

## Building

Assets (fonts, logo, icons, the GeneralUser GS sound bank and the mascot sprites) are downloaded from Symboolic's CDN
and verified against the SHA-256 checksums in `desktop/assets.lock.json` and `desktop/mascot.lock.json`.

### macOS (Apple Silicon, macOS 14+)

```sh
brew install fluid-synth ninja cmake && uv sync
./scripts/setup_assets.sh                             # assets from the CDN + a minimal FluidSynth for the bundle
uv run python tests/ui_bridge.py                      # the UI in a browser with the real engine: http://127.0.0.1:8780
cd desktop/src-tauri && cargo tauri dev               # the Tauri app in development
PYTHONPATH=. uv run python tests/solo_fingerprint.py  # solo mode must stay identical
KEYPIANO_SIGN_ID=- ./scripts/build_dist.sh            # unsigned local build → dist/Typeboogie.app
```

Official builds are signed with Symboolic's Developer ID and notarized by Apple. Local signed builds use
`scripts/sign_notarize.sh`, the same script as CI.

### Releases

Releases are published only by CI (`.github/workflows/release.yml`):

1. bump the version in `keypiano/__init__.py`, `pyproject.toml` (then `uv lock`), `desktop/src-tauri/tauri.conf.json`
   and `desktop/src-tauri/Cargo.toml`;
2. merge it into `main` through a pull request;
3. tag the merge commit `vX.Y.Z` and push the tag.

CI builds the macOS app (job `build`, no secrets), signs and notarizes it (job `sign`, environment `release`), builds
the Windows installer (job `build-windows`, no secrets) and the corresponding-source archive (job `source`), and creates
the GitHub release with all three (job `publish`). Installed macOS apps find it through the built-in updater.

### Windows (x64)

Download `Typeboogie-X.Y.Z-windows-x64-setup.exe` from the releases page. The installer is **not code-signed yet**:
Windows SmartScreen will warn about an unknown publisher — choose **More info → Run anyway**. Because it is unsigned,
the Windows app does not install updates itself: it tells you when a new version is out and opens its release page.

To build it yourself see [scripts/README-windows.txt](scripts/README-windows.txt): `scripts/setup_windows.ps1`, then
`scripts/build_windows.ps1`.

### Local checks

```sh
PYTHONPATH=. uv run --frozen python -m unittest discover -s tests -p 'test_*.py'
PYTHONPATH=. uv run --frozen python tests/solo_fingerprint.py --events
node tests/window_controls.test.cjs
```

The event fingerprints compare generated music across platforms. The default PCM fingerprint also depends on
the FluidSynth version and platform; its reference was recorded on macOS. Run checks locally before releasing.

## Layout

- `keypiano/`: the Python engine — FluidSynth synthesis (`engine.py`), the improviser (`improviser.py`), the global
  key listener (`keys.py`, `windows_keys.py`), ensemble (`ensemble.py`, `net.py`, `clock.py`), updates (`updater*.py`).
  `server.py` exposes it to the UI as JSON lines on stdin/stdout.
- `desktop/`: the Tauri shell (`src-tauri/`) and the panel UI (`ui/`).
- `scripts/`: asset download, builds, signing. `tests/`: tests and development tools.

## License

Typeboogie's code and Symboolic's original artwork are MIT; the application as distributed is GPL-3.0-or-later
because it includes Ableton Link; every release ships its complete corresponding source as
`Typeboogie-<version>-source.tar.gz` (built by `scripts/source_bundle.py`). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

© 2026 Symboolic S.r.l.
