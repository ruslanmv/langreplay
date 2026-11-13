"""Everything is configured in pyproject.toml. This file only adds one build step: copy README.md and docs/*.md into
the package as langreplay/_docs/, so the UI's Documentation page shows the docs of the installed version. A source
checkout needs no build: the UI reads docs/ directly."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent


class BuildWithDocs(build_py):
    def run(self) -> None:
        super().run()
        target = Path(self.build_lib) / "langreplay" / "_docs"
        target.mkdir(parents=True, exist_ok=True)
        for source in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
            if source.is_file():
                (target / source.name).write_bytes(source.read_bytes())


setup(cmdclass={"build_py": BuildWithDocs})
