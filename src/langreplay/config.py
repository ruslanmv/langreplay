"""Project configuration: one `langreplay.yaml`, found by walking up from the working directory.

Secrets never live in the file. A value may name an environment variable, `${env:NAME}` or `${env:NAME:-default}`,
which is read when the value is used. LangReplay does not load `.env` files: export the variables, or let your
shell or CI do it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

FILENAME = "langreplay.yaml"
_ENV = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class ConfigError(Exception):
    """The configuration, a case file or a command line cannot be used as written."""


def expand(value: Any, env: dict[str, str] | None = None) -> Any:
    """Replace `${env:NAME}` in strings at any depth. A variable that is not set and has no default is an error."""
    env = os.environ if env is None else env  # type: ignore[assignment]

    def sub(m: re.Match[str]) -> str:
        name, default = m.group(1), m.group(2)
        if name in env:
            return env[name]
        if default is not None:
            return default
        raise ConfigError(f"environment variable {name} is not set")

    if isinstance(value, str):
        return _ENV.sub(sub, value)
    if isinstance(value, dict):
        return {k: expand(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, env) for v in value]
    return value


class Config:
    def __init__(self, data: dict[str, Any] | None = None, root: Path | None = None) -> None:
        self.data = data or {}
        self.root = (root or Path.cwd()).resolve()

    @classmethod
    def find(cls, start: Path | None = None) -> "Config":
        here = (start or Path.cwd()).resolve()
        for folder in (here, *here.parents):
            path = folder / FILENAME
            if path.is_file():
                return cls.load(path)
        return cls({}, here)

    @classmethod
    def load(cls, path: Path) -> "Config":
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: expected a mapping at the top level")
        return cls(data, path.parent)

    def section(self, name: str) -> dict[str, Any]:
        value = self.data.get(name) or {}
        if not isinstance(value, dict):
            raise ConfigError(f"{FILENAME}: `{name}` must be a mapping")
        return value

    @property
    def store_dir(self) -> Path:
        return self.root / str(self.data.get("store") or ".langreplay")

    @property
    def cases_dir(self) -> Path:
        return self.root / str(self.data.get("cases") or "cases")

    def target(self, name: str) -> dict[str, Any]:
        targets = self.section("targets")
        if name not in targets:
            known = ", ".join(sorted(targets)) or "none defined"
            raise ConfigError(f"no target `{name}` in {FILENAME} (targets: {known})")
        return dict(targets[name], name=name)
