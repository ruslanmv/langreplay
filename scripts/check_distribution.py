"""Smoke-test wheel and sdist in fresh environments, outside the source checkout."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

SMOKE = r'''
import importlib.metadata
import json
import subprocess
import sys
import sysconfig
import threading
import urllib.request
from pathlib import Path

import langreplay
from langreplay.ui.server import make_server

version = importlib.metadata.version("langreplay")
assert version == langreplay.__version__, (version, langreplay.__version__)
package = Path(langreplay.__file__).resolve().parent
assert package.is_relative_to(Path(sys.prefix).resolve()), package
for name in ("index.html", "app.js", "app.css", "responsive.css", "flow.js", "favicon.svg"):
    assert (package / "ui" / "static" / name).is_file(), name
for name in ("README.md", "concepts.md", "mcp.md", "flow-studio.md", "releasing.md"):
    assert (package / "_docs" / name).is_file(), name
examples = package / "flow" / "example_agents"
for name in ("research_assistant", "code_reviewer", "document_extractor", "sql_analyst", "trip_planner"):
    example = examples / name
    assert (example / "graph.py").is_file(), name
    assert list((example / "recorded_runs").glob("*.json")), name

entrypoint = Path(sysconfig.get_path("scripts")) / ("langreplay.exe" if sys.platform == "win32" else "langreplay")
assert entrypoint.is_file(), entrypoint
subprocess.run([str(entrypoint), "--version"], check=True, timeout=30)
project = Path.cwd() / "demo"
project.mkdir()
subprocess.run([str(entrypoint), "-C", str(project), "demo"], check=True, timeout=120)
subprocess.run(
    [str(entrypoint), "-C", str(project), "flow", "discover", "--example", "research_assistant"],
    check=True, timeout=60,
)

server = make_server(project, port=0)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
base = f"http://127.0.0.1:{server.server_address[1]}"
try:
    with urllib.request.urlopen(base + "/api/health", timeout=10) as response:
        assert json.load(response) == {"status": "ok", "version": version}
    for path in ("/", "/static/app.js", "/static/responsive.css", "/api/docs/mcp"):
        with urllib.request.urlopen(base + path, timeout=10) as response:
            assert response.status == 200 and response.read(), path
finally:
    server.shutdown()
    server.server_close()
    thread.join(timeout=10)
print(f"Installed LangReplay {version}: CLI, demo, Flow Studio, bundled docs and UI passed.")
'''


def main() -> None:
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(f"Expected one wheel and one source archive in {dist}")
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    for artifact in [*wheels, *sdists]:
        print(f"Testing {artifact.name}", flush=True)
        with tempfile.TemporaryDirectory(prefix="langreplay-dist-") as directory:
            root = Path(directory)
            venv.EnvBuilder(with_pip=True).create(root / "venv")
            python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            subprocess.run(
                [str(python), "-m", "pip", "install", str(artifact)],
                cwd=root, env=env, check=True, timeout=300,
            )
            subprocess.run([str(python), "-m", "pip", "check"], cwd=root, env=env, check=True, timeout=30)
            subprocess.run([str(python), "-c", SMOKE], cwd=root, env=env, check=True, timeout=300)


if __name__ == "__main__":
    main()
