"""Coerenza fra l'archivio FluidSynth per Windows usato dalla build e quello dichiarato nel lock dei sorgenti."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WindowsSourcesTest(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((ROOT / "desktop/assets.lock.json").read_text(encoding="utf-8"))["windows_native"]
        self.setup = (ROOT / "scripts/setup_windows.ps1").read_text(encoding="utf-8")

    def test_binary_archive_matches_setup_script(self):
        sha = re.search(r"\$FluidSynthSha256 = '([0-9a-f]{64})'", self.setup).group(1)
        self.assertEqual(sha, self.lock["binary"]["sha256"])
        version = re.search(r"\$KeyPianoVersion = '([0-9.]+)'", self.setup).group(1)
        self.assertIn(f"v{version}/fluidsynth-v{version}-win10-x64-cpp11.zip", self.lock["binary"]["url"])

    def test_sources_are_pinned_https_archives(self):
        names = {s["name"] for s in self.lock["sources"]}
        self.assertTrue({"SDL3", "libsndfile", "FLAC", "Opus", "libvorbis", "libogg", "LAME", "mpg123"} <= names)
        for s in self.lock["sources"]:
            self.assertTrue(s["url"].startswith("https://"), s["name"])
            self.assertRegex(s["sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(s["url"].rsplit("/", 1)[1], r"\.tar\.(gz|xz|bz2)$")

    def test_notices_present(self):
        for f in ("SDL3-Zlib.txt", "libsndfile-LGPL-2.1.txt", "FLAC-BSD-3-Clause.txt", "Opus-BSD-3-Clause.txt",
                  "libvorbis-BSD-3-Clause.txt", "libogg-BSD-3-Clause.txt", "LAME-LGPL-2.0.txt", "mpg123-LGPL-2.1.txt"):
            self.assertTrue((ROOT / "licenses/windows" / f).is_file(), f)


if __name__ == "__main__":
    unittest.main()
