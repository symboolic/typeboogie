"""Packages retain the project's GPL/MIT texts and transitive Python notices."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import collect_licenses


class LicenseCollectionTests(unittest.TestCase):
    def test_project_and_transitive_notices_are_packaged(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "source"
            root.mkdir()
            for name in ("LICENSE", "COPYING", "THIRD_PARTY_NOTICES.md"):
                (root / name).write_text(name)
            (root / "licenses/fonts").mkdir(parents=True)
            (root / "licenses/fonts/OFL.txt").write_text("font license")
            notice = root / "NOTICE"
            notice.write_text("dependency notice")
            package = SimpleNamespace(requires=[], files=[Path("NOTICE")], locate_file=lambda path: notice)
            packages = dict.fromkeys(("numpy", "pyfluidsynth", "linkpython-extern", "pyinstaller", "six"), package)
            packages["pynput"] = SimpleNamespace(
                requires=["six", "not-installed; extra == 'test'"], files=[], locate_file=lambda path: None)
            destination = Path(folder) / "bundle"
            with (patch.object(collect_licenses, "ROOT", root),
                  patch.object(collect_licenses, "distribution", side_effect=packages.__getitem__)):
                collect_licenses.collect(destination)
            self.assertEqual((destination / "COPYING").read_text(), "COPYING")
            self.assertEqual((destination / "libraries/fonts/OFL.txt").read_text(), "font license")
            self.assertTrue((destination / "python/six/NOTICE").is_file())
            self.assertTrue((destination / "python/pyinstaller/NOTICE").is_file())


if __name__ == "__main__":
    unittest.main()
