"""Release version stamping must keep package and runtime metadata in sync."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release_version.py"


@pytest.mark.parametrize("tag", ["v0.1.0", "v1.2.3", "v0.2.0rc1"])
def test_release_stamps_both_versions(tmp_path, tag):
    project = tmp_path / "pyproject.toml"
    project.write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
    runtime = tmp_path / "src/langreplay/__init__.py"
    runtime.parent.mkdir(parents=True)
    runtime.write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    subprocess.run([sys.executable, str(SCRIPT), tag, "--root", str(tmp_path)], check=True)
    assert project.read_text(encoding="utf-8") == f'[project]\nversion = "{tag[1:]}"\n'
    assert runtime.read_text(encoding="utf-8") == f'__version__ = "{tag[1:]}"\n'


@pytest.mark.parametrize("tag", ["latest", "1.2.3", "v01.2.3", "v1.2.3;echo unsafe", "v1.2.3+local"])
def test_invalid_tag_cannot_stamp_version(tmp_path, tag):
    result = subprocess.run([sys.executable, str(SCRIPT), tag, "--root", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 2
    assert "Invalid release tag" in result.stderr
