"""scripts/free_port.py: the port the Makefile gives the container."""

import importlib.util
import socket
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("free_port", Path(__file__).resolve().parents[1] / "scripts" / "free_port.py")
free_port = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(free_port)


def test_a_port_in_use_here_is_skipped_for_the_next_free_one():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert free_port.listening_here(port)
        chosen, skipped = free_port.find(port, 20, taken={})
    assert chosen is not None and chosen > port
    assert skipped[0] == f"{port} is in use on this machine"


def test_ports_held_by_docker_or_windows_are_skipped_without_a_bind_test():
    taken = {7340: "published by a Docker container", 7341: "used by a Windows program"}
    chosen, skipped = free_port.find(7340, 5, taken=taken, here=lambda port: False)
    assert chosen == 7342
    assert skipped == ["7340 is published by a Docker container", "7341 is used by a Windows program"]


def test_no_free_port_in_the_range_is_reported():
    assert free_port.find(7340, 2, taken={}, here=lambda port: True) == (None, [f"{p} is in use on this machine" for p in (7340, 7341, 7342)])


def test_docker_published_ports_are_read_from_docker_ps():
    text = ("app 0.0.0.0:8093->8080/tcp, [::]:8093->8080/tcp\n"
            "db 127.0.0.1:5432->5432/tcp\n"
            "range 0.0.0.0:9000-9002->9000-9002/tcp\n"
            "internal 9009/tcp\n")
    assert free_port.docker_ports(text) == {8093, 5432, 9000, 9001, 9002}


def test_windows_listeners_are_read_from_netstat_in_any_language():
    text = ("  Proto  Local Address          Foreign Address        State           PID\n"
            "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1180\n"
            "  TCP    127.0.0.1:7340         0.0.0.0:0              ABHÖREN         4242\n"
            "  TCP    127.0.0.1:52344        127.0.0.1:7341         ESTABLISHED     77\n"
            "  TCP    [::]:445               [::]:0                 LISTENING       4\n")
    assert free_port.windows_ports(text) == {135, 7340, 445}


def test_the_command_prints_the_port_and_says_why_it_skipped_others(capsys, monkeypatch):
    monkeypatch.setattr(free_port, "taken_elsewhere", lambda: {7340: "published by a Docker container"})
    monkeypatch.setattr(free_port, "listening_here", lambda port: False)
    assert free_port.main(["--prefer", "7340", "--span", "3"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "7341" and "7340 is published by a Docker container" in out.err
