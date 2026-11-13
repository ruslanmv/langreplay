#!/usr/bin/env python3
"""Find a TCP port nobody uses, starting at a preferred one. Standard library only: the Makefile calls it before
anything is installed.

    python3 scripts/free_port.py --prefer 7340 [--span 50]

A port is skipped when any of these holds:

- something on this machine listens on it (a bind test on 0.0.0.0, 127.0.0.1 and [::]);
- a Docker container publishes it (`docker ps`), which matters when Docker forwards a port without a listener;
- on WSL, a Windows program listens on it (`netstat.exe`): WSL forwards localhost to Windows, so a port Windows
  already holds would not reach the container from a Windows browser.

The chosen port goes to stdout, and why each skipped port was skipped goes to stderr. Exit status 1 when every port
in the range is taken. Checking and using a port are two steps, so a port can still be taken in between; the
container then fails to start with Docker's own message.
"""

from __future__ import annotations

import argparse
import errno
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

_DOCKER_PORT = re.compile(r"(?:\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-fA-F:]*\]|::):(\d+)(?:-(\d+))?->")
_NETSTAT_LISTEN = re.compile(r"^\s*TCP\s+(?:\[[0-9a-fA-F:%\w]*\]|[\d.]+):(\d+)\s+(?:\[[0-9a-fA-F:]*\]|[\d.]+):0\s", re.M)


def listening_here(port: int) -> bool:
    """True when this machine cannot bind the port: something listens on it, on any address.

    The test binds the way servers do. On Linux and macOS that means SO_REUSEADDR, so the connections that closed
    in the last minute (TIME_WAIT) do not make a port look taken, while a listener still does. On Windows the option
    would let one socket take over another's port, so it is left off there."""
    for family, address in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::")):
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue                                   # no IPv6 on this machine
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((address, port))
        except OSError as exc:
            if exc.errno in (errno.EADDRINUSE, errno.EACCES, getattr(errno, "WSAEADDRINUSE", -1), getattr(errno, "WSAEACCES", -1)):
                return True
        finally:
            sock.close()
    return False


def docker_ports(text: str) -> set[int]:
    """Host ports in `docker ps --format '{{.Ports}}'` output: `0.0.0.0:8093->8080/tcp`, `[::]:8000-8001->...`."""
    ports: set[int] = set()
    for first, last in _DOCKER_PORT.findall(text):
        ports.update(range(int(first), int(last or first) + 1))
    return ports


def windows_ports(text: str) -> set[int]:
    """Listening ports in `netstat.exe -ano` output. A listener is the line whose foreign address ends in :0, which
    holds in every Windows language (the state word itself is translated)."""
    return {int(p) for p in _NETSTAT_LISTEN.findall(text)}


def _run(argv: list[str]) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _in_wsl() -> bool:
    try:
        return platform.system() == "Linux" and "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def taken_elsewhere() -> dict[int, str]:
    """Ports held where a bind test cannot see them: Docker's published ports, and Windows' listeners on WSL."""
    taken: dict[int, str] = {}
    if shutil.which("docker"):
        for port in docker_ports(_run(["docker", "ps", "--format", "{{.Ports}}"])):
            taken[port] = "published by a Docker container"
    if _in_wsl():
        netstat = shutil.which("netstat.exe") or "/mnt/c/Windows/System32/netstat.exe"
        if Path(netstat).exists():
            out = _run([netstat, "-ano", "-p", "TCP"]) + _run([netstat, "-ano", "-p", "TCPv6"])
            for port in windows_ports(out):
                taken.setdefault(port, "used by a Windows program")
    return taken


def find(prefer: int, span: int, taken: dict[int, str] | None = None, here=listening_here) -> tuple[int | None, list[str]]:
    taken = taken_elsewhere() if taken is None else taken
    skipped: list[str] = []
    for port in range(prefer, min(prefer + span, 65535) + 1):
        if port in taken:
            skipped.append(f"{port} is {taken[port]}")
        elif here(port):
            skipped.append(f"{port} is in use on this machine")
        else:
            return port, skipped
    return None, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the first free TCP port from --prefer on.")
    parser.add_argument("--prefer", type=int, default=7340, help="the port to try first (default 7340)")
    parser.add_argument("--span", type=int, default=50, help="how many ports after it to try (default 50)")
    args = parser.parse_args(argv)
    port, skipped = find(args.prefer, args.span)
    for line in skipped:
        print(f"port {line}: trying the next one", file=sys.stderr)
    if port is None:
        print(f"no free port between {args.prefer} and {args.prefer + args.span}: free one, or set PORT=...", file=sys.stderr)
        return 1
    print(port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
