"""Pinned mascot assets stay intact, portable and confined to their folder."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.fetch_mascot import asset_path, fetch_bundle


class Response(io.BytesIO):
    def geturl(self):
        return "https://example.test/mascot/asset"


class MascotDownloadTests(unittest.TestCase):
    def test_rejects_absolute_and_parent_paths_on_both_platforms(self):
        for name in ("../outside", "/absolute", "C:/outside", "C:\\outside",
                     "transitions/../../outside", "a\\b", "./a", "a//b", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                asset_path(Path("mascot"), name)

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = root / "mascot"
            destination.mkdir()
            (destination / "outside").symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError):
                asset_path(destination, "outside/file.webp")

    def test_nested_transitions_survive_cleanup_and_verified_cache_needs_no_network(self):
        digest = lambda data: hashlib.sha256(data).hexdigest()
        manifest = json.dumps({
            "variants": {"dark": {"path": "dark/", "sha256": {"idle.webp": digest(b"dark")}}},
            "anims": {"idle": {"sheet": "idle.webp", "sha256": digest(b"idle")}},
            "transitions": {"out": {"idle": [{"sheet": "out.webp", "frames": 4,
                                               "sha256": digest(b"transition")}]}}}).encode()
        lock = {"base": "https://example.test/mascot/", "id": "test",
                "manifest": "manifest.json", "manifest_sha256": digest(manifest)}
        content = {"manifest.json": manifest, "idle.webp": b"idle",
                   "transitions/out.webp": b"transition", "dark/idle.webp": b"dark"}
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            (destination / "obsolete.webp").write_bytes(b"old")
            def download(url, timeout):
                return Response(content[url.removeprefix(lock["base"])])
            with patch("scripts.fetch_mascot.urllib.request.urlopen", side_effect=download) as get:
                fetch_bundle(lock, destination)
                self.assertEqual((destination / "transitions/out.webp").read_bytes(), b"transition")
                self.assertEqual((destination / "dark/idle.webp").read_bytes(), b"dark")
                self.assertFalse((destination / "obsolete.webp").exists())
                get.reset_mock()
                fetch_bundle(lock, destination)
                get.assert_not_called()

    def test_bad_download_does_not_overwrite_existing_asset(self):
        lock = {"base": "https://example.test/", "id": "test",
                "manifest": "manifest.json", "manifest_sha256": "0" * 64}
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            (destination / "manifest.json").write_bytes(b"previous")
            with (patch("scripts.fetch_mascot.urllib.request.urlopen",
                        return_value=Response(b"corrupt")), self.assertRaises(ValueError)):
                fetch_bundle(lock, destination)
            self.assertEqual((destination / "manifest.json").read_bytes(), b"previous")

    def test_selected_resolutions_include_dark_variants_but_exclude_unbundled_sizes(self):
        def digest(data):
            return hashlib.sha256(data).hexdigest()

        manifest = {
            "frame": 256,
            "anims": {"idle": {"sheet": "idle.webp", "sha256": digest(b"idle")}},
            "variants": {"dark": {"path": "dark/", "sha256": {"idle.webp": digest(b"dark")}}},
            "sizes": {
                "384": {"path": "384/", "sha256": {"idle.webp": digest(b"large")},
                        "variants": {"dark": {"path": "384/dark/",
                                              "sha256": {"idle.webp": digest(b"large dark")}}}},
                "512": {"path": "512/", "sha256": {"idle.webp": digest(b"unused")}},
            },
        }
        content = {"manifest.json": json.dumps(manifest).encode(), "idle.webp": b"idle",
                   "dark/idle.webp": b"dark", "384/idle.webp": b"large",
                   "384/dark/idle.webp": b"large dark"}
        lock = {"base": "https://example.test/mascot/", "id": "test",
                "manifest": "manifest.json", "manifest_sha256": digest(content["manifest.json"]),
                "sizes": [256, 384]}
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            (destination / "512").mkdir()
            (destination / "512/idle.webp").write_bytes(b"stale")
            with patch("scripts.fetch_mascot.urllib.request.urlopen", side_effect=lambda url, timeout:
                       Response(content[url.removeprefix(lock["base"])])) as get:
                fetch_bundle(lock, destination)
                self.assertEqual(json.loads((destination / "sizes.json").read_text()), [256, 384])
                for name, data in content.items():
                    self.assertEqual((destination / name).read_bytes(), data)
                self.assertFalse((destination / "512/idle.webp").exists())
                get.reset_mock()
                fetch_bundle(lock, destination)
                get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
