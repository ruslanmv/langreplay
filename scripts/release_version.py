"""Stamp both package and runtime versions in the CI checkout from a canonical vX.Y.Z tag."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                 r"(?:(?:a|b|rc)(?:0|[1-9][0-9]*))?")
PROJECT_VERSION = re.compile(r'(?m)^version = "[^"\n]+"$')
RUNTIME_VERSION = re.compile(r'(?m)^__version__ = "[^"\n]+"$')


def version_from_tag(tag: str) -> str:
    if TAG.fullmatch(tag) is None:
        raise ValueError(f"Invalid release tag {tag!r}: use vX.Y.Z, optionally followed by aN, bN or rcN")
    return tag[1:]


def stamp(root: Path, tag: str) -> str:
    version = version_from_tag(tag)
    project = root / "pyproject.toml"
    runtime = root / "src/langreplay/__init__.py"
    updated_project, count_project = PROJECT_VERSION.subn(f'version = "{version}"', project.read_text(encoding="utf-8"))
    updated_runtime, count_runtime = RUNTIME_VERSION.subn(f'__version__ = "{version}"', runtime.read_text(encoding="utf-8"))
    if (count_project, count_runtime) != (1, 1):
        raise ValueError("Expected exactly one package version and one runtime version assignment")
    project.write_text(updated_project, encoding="utf-8")
    runtime.write_text(updated_runtime, encoding="utf-8")
    return version


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        version = stamp(args.root, args.tag)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Building LangReplay {version}")


if __name__ == "__main__":
    main()
