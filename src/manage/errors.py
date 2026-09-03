"""Errors the service manager raises and the CLI prints."""

from __future__ import annotations


class ManagerError(Exception):
    """Operational failure: a foreign port, a dead engine, a missing command."""


class ForeignPortError(ManagerError):
    """A port in Setu's band is already held by a process we did not start."""

    def __init__(self, port: int, pid: int, comm: str, cmdline: str) -> None:
        self.port = port
        self.pid = pid
        self.comm = comm
        self.cmdline = cmdline
        super().__init__(
            f"port {port} is held by pid {pid} ({comm}: {cmdline}); "
            "refusing to start a second listener"
        )


class EngineError(ManagerError):
    """The compose project `setu` could not be started, probed, or stopped."""
