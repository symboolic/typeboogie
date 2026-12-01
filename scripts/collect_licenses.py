"""Collect project, asset and installed runtime dependency notices for releases."""

import shutil
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def collect(destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    for filename in ("LICENSE", "COPYING", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / filename, destination / filename)
    shutil.copytree(ROOT / "licenses", destination / "libraries", dirs_exist_ok=True)
    # licenza dell'interprete Python incluso nel pacchetto (la stessa versione che esegue la build)
    cpython = Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt"
    if cpython.is_file():
        runtime = destination / "libraries" / "python-runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cpython, runtime / f"CPython-{sys.version.split()[0]}-LICENSE.txt")
    pending = ["numpy", "pyfluidsynth", "pynput", "linkpython-extern", "pyinstaller"]
    seen = set()
    while pending:
        name = canonicalize_name(pending.pop())
        if name in seen:
            continue
        seen.add(name)
        package = distribution(name)
        for dependency in package.requires or []:
            requirement = Requirement(dependency)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name)
        for path in package.files or []:
            if any(
                part.lower().startswith(("license", "copying", "notice"))
                for part in path.parts
            ):
                target = destination / "python" / name / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(package.locate_file(path), target)


if __name__ == "__main__":
    collect(Path(sys.argv[1]))
