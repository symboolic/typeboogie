# Third-party notices

Typeboogie's own code and original artwork are offered under the MIT license in
[LICENSE](LICENSE). Third-party software, fonts, models and samples retain their
own licenses. MIT does not relicense those components. The integrated application
distribution is GPL-3.0-or-later (see below and the full GPLv3 text in [COPYING](COPYING)).

| Component | License | Notice / source |
| --- | --- | --- |
| FluidSynth 2.6.2 | LGPL-2.1 | [License](licenses/FluidSynth-LGPL-2.1.txt), [source](https://github.com/FluidSynth/fluidsynth/tree/v2.6.2); built by `scripts/setup_assets.sh` |
| Ableton Link, via linkpython-extern 1.3.0 | GPL-2.0-or-later | [Upstream notice](licenses/Ableton-Link-GPL-2.0-or-later.txt), [source](https://github.com/Ableton/link) |
| linkpython-extern | Unlicense for the wrapper; underlying Link is separate | [Source and dependency licenses](https://github.com/thegamecracks/link-python) |
| pynput | LGPL-3.0 | [Source](https://github.com/moses-palmer/pynput); installed package notice collected for release |
| pyfluidsynth 1.4.0 | LGPL-2.1 | [Source](https://github.com/nwhitehead/pyfluidsynth); the bundled LICENSE and the source headers are LGPL-2.1 (the PyPI metadata says MIT, an upstream metadata error); the LGPL notice ships in release packages |
| NumPy | BSD-3-Clause and bundled third-party terms | [Source](https://github.com/numpy/numpy); installed package notices collected for release |
| Python | PSF license | [License](https://docs.python.org/3/license.html) |
| PyInstaller bootloader | GPL with distribution exception | [License and exception](https://pyinstaller.org/en/stable/license.html) |
| Tauri | MIT or Apache-2.0 | [Source](https://github.com/tauri-apps/tauri); Rust dependencies are locked in `desktop/src-tauri/Cargo.lock` |
| Windows: FluidSynth 2.6.2 DLLs | FluidSynth LGPL-2.1-or-later | Official FluidSynth 2.6.2 Windows x64 archive, pinned by SHA-256 in `desktop/assets.lock.json` (`windows_native`); sources in each release's source archive |
| Windows: SDL3 3.2.10 (`SDL3.dll`) | Zlib | [License](licenses/windows/SDL3-Zlib.txt) · [source](https://github.com/libsdl-org/SDL/releases/tag/release-3.2.10) |
| Windows: libsndfile 1.2.2 (`sndfile.dll`) | LGPL-2.1-or-later | [License](licenses/windows/libsndfile-LGPL-2.1.txt) · [source](https://github.com/libsndfile/libsndfile/releases/tag/1.2.2) |
| Windows: FLAC 1.4.2 (static in `sndfile.dll`) | BSD-3-Clause (libFLAC) | [License](licenses/windows/FLAC-BSD-3-Clause.txt) · [source](https://downloads.xiph.org/releases/flac/) |
| Windows: Opus 1.4 (static in `sndfile.dll`) | BSD-3-Clause | [License](licenses/windows/Opus-BSD-3-Clause.txt) · [source](https://downloads.xiph.org/releases/opus/) |
| Windows: libvorbis 1.3.7, libogg 1.3.5 (static in `sndfile.dll`) | BSD-3-Clause | [libvorbis](licenses/windows/libvorbis-BSD-3-Clause.txt), [libogg](licenses/windows/libogg-BSD-3-Clause.txt) · [source](https://downloads.xiph.org/releases/) |
| Windows: LAME 3.100 (static in `sndfile.dll`) | LGPL-2.0-or-later | [License](licenses/windows/LAME-LGPL-2.0.txt) · [source](https://sourceforge.net/projects/lame/files/lame/3.100/) |
| Windows: mpg123 1.31.3 (static in `sndfile.dll`) | LGPL-2.1 | [License](licenses/windows/mpg123-LGPL-2.1.txt) · [source](https://www.mpg123.de/download/) |
| CPython (interpreter bundled in the engine) | PSF-2.0 | `CPython-<version>-LICENSE.txt` copied from the bundled interpreter; incorporated software in [licenses/python-runtime/CPython-incorporated-software.rst](licenses/python-runtime/CPython-incorporated-software.rst) |
| OpenSSL 3 (linked into CPython) | Apache-2.0 | [licenses/python-runtime/OpenSSL-Apache-2.0.txt](licenses/python-runtime/OpenSSL-Apache-2.0.txt) |
| libffi (CPython `ctypes`) | MIT | [licenses/python-runtime/libffi-MIT.txt](licenses/python-runtime/libffi-MIT.txt) |
| zlib, bzip2, xz/liblzma, expat (CPython modules) | zlib, bzip2 (BSD-style), 0BSD/public domain, MIT | [licenses/python-runtime/](licenses/python-runtime/) |
| GeneralUser GS SoundFont | GeneralUser GS License v2.0 | [License](licenses/GeneralUser-GS-License-v2.0.txt); S. Christian Collins |
| Bravura | SIL OFL 1.1 | [License](licenses/fonts/Bravura-OFL.txt); Steinberg |
| Manrope | SIL OFL 1.1 | [License](licenses/fonts/manrope-OFL.txt) |
| Noto Music | SIL OFL 1.1 | [License](licenses/fonts/notomusic-OFL.txt) |
| Zalando Sans SemiExpanded | SIL OFL 1.1 | [License](licenses/fonts/zalandosanssemiexpanded-OFL.txt) |
| DM Mono | SIL OFL 1.1 | [License](licenses/fonts/dmmono-OFL.txt) |
| Typeboogie mascot sprites and transitions | MIT, Copyright 2026 Symboolic S.r.l. | Original Symboolic artwork, served from Symboolic's CDN and pinned by `desktop/mascot.lock.json` |
| Typeboogie logo and app icons | MIT, Copyright 2026 Symboolic S.r.l. | Original Symboolic artwork, served from Symboolic's CDN and pinned by `desktop/assets.lock.json` |

Fonts, logo, icons, the GeneralUser GS sound bank and the mascot are downloaded from Symboolic's CDN
by `scripts/fetch_assets.py` and verified against the SHA-256 checksums in `desktop/assets.lock.json`
and `desktop/mascot.lock.json`.

## Licensing and distribution

Typeboogie's original source code (Python, Rust, HTML/CSS/JavaScript) and Symboolic's
original artwork — the mascot, its animations, the logo and the app icons — are released
under the **MIT License** ([LICENSE](LICENSE)).

The **application as distributed is licensed under GPL-3.0-or-later** ([COPYING](COPYING)),
because it includes [Ableton Link](https://github.com/Ableton/link) (GPL-2.0-or-later) for
tempo sync in multiplayer mode. This does not change the MIT grant on the original files,
which can still be reused on their own under MIT.

Third-party components keep their own licenses — see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The GeneralUser GS sound bank has its own
license and the fonts use the SIL Open Font License. The music you create with Typeboogie is
yours: the app's license does not apply to it.

Build scripts verify downloaded assets and FluidSynth archives against pinned SHA-256 checksums.
Python and Rust dependencies are locked. Both packages include the project's licenses and the
installed Python dependencies' notices.

## Corresponding source

Every release ships, next to the application, a `Typeboogie-<version>-source.tar.gz` archive with
the complete corresponding source required by GPLv3 §6(d): Typeboogie's code at the release commit,
the source distributions of the Python packages included in the app (among them linkpython-extern
with Ableton Link, pyfluidsynth and pynput) and of PyInstaller, the FluidSynth and CPython sources,
the vendored Rust crates, and `SOURCES.md` with versions, checksums and build instructions. It is
produced by `scripts/source_bundle.py` from the same pinned inputs as the build.

The LGPL components — FluidSynth and pyfluidsynth (LGPL-2.1) and pynput (LGPL-3.0) — can be
modified or replaced by rebuilding the application from that archive.
