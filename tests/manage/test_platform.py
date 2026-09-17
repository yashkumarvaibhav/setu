"""Mac inspection must preserve lifecycle and foreign-listener protections."""

import os
import shutil
import socket
import subprocess

import pytest

from manage import ports, procs
from manage.errors import ManagerError


@pytest.mark.parametrize("state,alive", [("S", True), ("R+", True), ("Z", False), ("", False)])
def test_mac_pid_state(monkeypatch: pytest.MonkeyPatch, state: str, alive: bool) -> None:
    monkeypatch.setattr(procs.sys, "platform", "darwin")
    monkeypatch.setattr(procs.os, "waitpid", lambda *_: (0, 0))
    monkeypatch.setattr(procs.os, "kill", lambda *_: None)
    monkeypatch.setattr(
        procs.subprocess, "run",
        lambda argv, **_: subprocess.CompletedProcess(argv, 0, state + "\n", ""),
    )
    assert procs.pid_alive(12345) is alive


def test_mac_lsof_names_foreign_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ports.sys, "platform", "darwin")

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "lsof":
            assert "-iTCP:7102" in argv and "-sTCP:LISTEN" in argv
            return subprocess.CompletedProcess(argv, 0, "p4321\ncPython\nf7\nn10.0.0.2:7102\n", "")
        assert argv == ["ps", "-p", "4321", "-o", "command="]
        return subprocess.CompletedProcess(argv, 0, "python other_project.py\n", "")

    monkeypatch.setattr(ports.subprocess, "run", run)
    holder = ports.holder_on(7102)
    assert holder is not None
    assert (holder.pid, holder.comm, holder.bind) == (4321, "Python", "10.0.0.2")
    assert holder.cmdline == "python other_project.py"


def test_mac_free_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ports.sys, "platform", "darwin")
    monkeypatch.setattr(
        ports.subprocess, "run",
        lambda argv, **_: subprocess.CompletedProcess(argv, 1, "", ""),
    )
    assert ports.holder_on(7102) is None


def test_mac_missing_inspector_is_not_a_free_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ports.sys, "platform", "darwin")

    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError("lsof")

    monkeypatch.setattr(ports.subprocess, "run", missing)
    with pytest.raises(ManagerError, match="lsof"):
        ports.holder_on(7102)


@pytest.mark.skipif(shutil.which("lsof") is None, reason="optional system lsof unavailable")
def test_real_lsof_listener_and_release() -> None:
    """Exercise the Mac-format parser against an actual ephemeral TCP socket."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    try:
        holder = ports._holder_from_lsof(port)
        assert holder is not None and holder.pid == os.getpid()
        assert holder.bind == "127.0.0.1"
    finally:
        sock.close()
    assert ports._holder_from_lsof(port) is None
