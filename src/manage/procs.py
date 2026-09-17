"""Pidfiles, logs, start and stop for one Setu process.

Pid and log files live under ``app/var/run/``. A start against a port we do
not own is a hard refusal that names the holder — never a second listener,
never a kill of a pid we did not record.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping
from pathlib import Path

import httpx

from manage.config import ServiceSpec
from manage.errors import ForeignPortError, ManagerError
from manage.ports import holder_on

RUN_RELATIVE = "var/run"


def run_dir(app_root: Path) -> Path:
    return app_root / RUN_RELATIVE


def pid_path(directory: Path, name: str) -> Path:
    return directory / f"{name}.pid"


def log_path(directory: Path, name: str) -> Path:
    return directory / f"{name}.log"


def read_pid(path: Path) -> int | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        waited, _status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still accepts kill(pid, 0). Treat it as gone.
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "stat="],
                capture_output=True, text=True, check=False, timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError("cannot inspect macOS process state with ps") from exc
        state = result.stdout.strip()
        return result.returncode == 0 and bool(state) and not state.startswith("Z")
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    rparen = stat.rfind(")")
    if rparen != -1:
        fields = stat[rparen + 1 :].split()
        if fields and fields[0] == "Z":
            return False
    return True


def stub_command(spec: ServiceSpec, bind: str) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "manage.stub",
        "--name",
        spec.name,
        "--port",
        str(spec.port),
        "--bind",
        bind,
        "--kind",
        spec.kind.value,
        "--database",
        "stub",
    ]
    if spec.engine is not None:
        command.extend(["--engine", spec.engine.value])
    return command


def start_process(
    app_root: Path,
    spec: ServiceSpec,
    command: list[str],
    *,
    bind: str,
    environment: Mapping[str, str] | None = None,
    scrub_keys: Iterable[str] = (),
) -> int:
    directory = run_dir(app_root)
    directory.mkdir(parents=True, exist_ok=True)
    recorded = read_pid(pid_path(directory, spec.name))
    if recorded is not None and pid_alive(recorded):
        holder = holder_on(spec.port)
        if holder is None or holder.pid == recorded:
            return recorded
        raise ForeignPortError(spec.port, holder.pid, holder.comm, holder.cmdline)

    holder = holder_on(spec.port)
    if holder is not None:
        raise ForeignPortError(spec.port, holder.pid, holder.comm, holder.cmdline)

    env = os.environ.copy()
    for key in scrub_keys:
        env.pop(key, None)
    if environment is not None:
        env.update(environment)
    src = str(app_root / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing

    log_file = log_path(directory, spec.name).open("ab", buffering=0)
    try:
        proc = subprocess.Popen(
            command,
            cwd=app_root,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log_file.close()
        raise ManagerError(f"failed to start {spec.name}: {exc}") from exc

    pid_path(directory, spec.name).write_text(f"{proc.pid}\n", encoding="utf-8")
    return proc.pid


def _halt(bind: str, port: int) -> None:
    """Ask a stub to stop. Signals are not reliable in every environment we run in."""
    try:
        httpx.get(f"http://{bind}:{port}/halt", timeout=0.5)
    except httpx.HTTPError:
        return


def _wait_dead(pid: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return not pid_alive(pid)


def _send_signal(pid: int, sig: signal.Signals) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return
    except PermissionError:
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            return


def stop_process(
    app_root: Path,
    spec: ServiceSpec,
    *,
    bind: str = "127.0.0.1",
    timeout_s: float = 2.0,
) -> None:
    directory = run_dir(app_root)
    path = pid_path(directory, spec.name)
    pid = read_pid(path)
    if pid is None or not pid_alive(pid):
        path.unlink(missing_ok=True)
        return

    holder = holder_on(spec.port)
    if holder is not None and holder.pid not in {pid, -1}:
        raise ManagerError(
            f"refusing to signal pid {pid} for {spec.name}: "
            f"port {spec.port} is held by pid {holder.pid} ({holder.comm})"
        )

    _halt(bind, spec.port)
    if _wait_dead(pid, timeout_s):
        path.unlink(missing_ok=True)
        return

    _send_signal(pid, signal.SIGTERM)
    if _wait_dead(pid, timeout_s):
        path.unlink(missing_ok=True)
        return
    _send_signal(pid, signal.SIGKILL)
    if _wait_dead(pid, 2.0):
        path.unlink(missing_ok=True)
        return
    raise ManagerError(f"{spec.name} (pid {pid}) did not exit after SIGKILL")
