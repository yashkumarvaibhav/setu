"""Who is listening on a TCP port, without adding a dependency.

`psutil` is not in `DEPENDENCIES.tsv`. `ss -ltnp` is the cheap query on this
box; a walk of `/proc/*/fd` is not — k3d and the other compose projects here
make that walk take seconds per lookup, which would stall `bin/setu up`.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from manage.errors import ManagerError

PROC = Path("/proc")
_USERS = re.compile(
    r'users:\(\("(?P<comm>[^"]+)",pid=(?P<pid>\d+)'
)


@dataclass(frozen=True)
class PortHolder:
    pid: int
    comm: str
    cmdline: str
    bind: str


def holder_on(port: int) -> PortHolder | None:
    """Return the process listening on ``port``, or None if the port is free."""
    if sys.platform == "darwin":
        return _holder_from_lsof(port)
    try:
        result = subprocess.run(
            ["ss", "-ltnp", f"sport = :{port}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return _holder_from_proc(port)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    # First line is the header. Any further LISTEN line is a holder.
    listen_lines = [line for line in lines[1:] if "LISTEN" in line]
    if not listen_lines:
        return None
    line = listen_lines[0]
    bind = _bind_from_ss(line, port)
    match = _USERS.search(line)
    if match is None:
        return PortHolder(pid=-1, comm="unknown", cmdline="unknown", bind=bind)
    pid = int(match.group("pid"))
    comm = match.group("comm")
    return PortHolder(pid=pid, comm=comm, cmdline=_cmdline(pid), bind=bind)


def _bind_from_ss(line: str, port: int) -> str:
    for token in line.split():
        if token.endswith(f":{port}"):
            return token[: -len(f":{port}")] or "0.0.0.0"
    return "unknown"


def _cmdline(pid: int) -> str:
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True, text=True, check=False, timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        text = result.stdout.strip()
        return (text[:157] + "..." if len(text) > 160 else text) or "unknown"
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return "unknown"
    text = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    if len(text) > 160:
        return text[:157] + "..."
    return text or "unknown"


def _holder_from_lsof(port: int) -> PortHolder | None:
    """macOS has lsof/ps rather than Linux's ss and /proc."""
    try:
        result = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpcn"],
            capture_output=True, text=True, check=False, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError("cannot inspect macOS ports with lsof") from exc
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return None
    if result.returncode != 0:
        raise ManagerError("lsof could not inspect listening ports")
    pid: int | None = None
    comm, bind = "unknown", "unknown"
    for line in result.stdout.splitlines():
        if line.startswith("p"):
            if pid is not None:
                break
            try:
                pid = int(line[1:])
            except ValueError as exc:
                raise ManagerError("lsof returned an invalid process ID") from exc
        elif line.startswith("c"):
            comm = line[1:]
        elif line.startswith("n"):
            bind = line[1:].removesuffix(f":{port}").strip("[]")
    if pid is None:
        raise ManagerError("lsof returned no process ID for a listening port")
    return PortHolder(pid=pid, comm=comm, cmdline=_cmdline(pid), bind=bind)


def _holder_from_proc(port: int) -> PortHolder | None:
    """Fallback when `ss` is missing. Only used for the one inode we care about."""
    inode = _listen_inode(port)
    if inode is None:
        return None
    pid = _pid_for_inode(inode)
    if pid is None:
        return PortHolder(pid=-1, comm="unknown", cmdline="unknown", bind="unknown")
    return PortHolder(
        pid=pid,
        comm=_comm(pid),
        cmdline=_cmdline(pid),
        bind="unknown",
    )


def _listen_inode(port: int) -> int | None:
    for path in (PROC / "net" / "tcp", PROC / "net" / "tcp6"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 10:
                continue
            try:
                state = int(parts[3], 16)
                listened = int(parts[1].split(":")[1], 16)
                inode = int(parts[9])
            except (ValueError, IndexError):
                continue
            if state == 0x0A and listened == port:
                return inode
    return None


def _pid_for_inode(inode: int) -> int | None:
    needle = f"socket:[{inode}]"
    try:
        entries = list(PROC.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        fd_dir = entry / "fd"
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(fd) == needle:
                    return int(entry.name)
            except OSError:
                continue
    return None


def _comm(pid: int) -> str:
    try:
        return (PROC / str(pid) / "comm").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"
