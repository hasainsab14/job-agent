"""One search/apply at a time, plus a progress line the dashboard can show."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config


def _lock(name: str) -> Path:
    return config.data_dir() / f"{name}.lock"


def _progress(name: str) -> Path:
    return config.data_dir() / f"{name}.progress"


def running_pid(name: str) -> int | None:
    p = _lock(name)
    try:
        pid = int(p.read_text().strip())
        os.kill(pid, 0)  # raises if the process is gone
        return pid
    except (FileNotFoundError, ValueError, ProcessLookupError):
        p.unlink(missing_ok=True)
        return None
    except PermissionError:  # exists but owned by someone else
        return pid


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def hold(name: str) -> Iterator[None]:
    pid = running_pid(name)
    if pid:
        raise AlreadyRunning(f"A {name} is already running (pid {pid}). Wait for it to finish.")
    _lock(name).write_text(str(os.getpid()))
    try:
        yield
    finally:
        _lock(name).unlink(missing_ok=True)
        _progress(name).unlink(missing_ok=True)


_current: list[str] = []


@contextmanager
def tracking(name: str) -> Iterator[None]:
    _current.append(name)
    try:
        yield
    finally:
        _current.pop()


def set_progress(text: str) -> None:
    """Called from inside agents; a no-op unless a tracked command is running."""
    if _current:
        _progress(_current[-1]).write_text(text)


def progress(name: str) -> str | None:
    try:
        return _progress(name).read_text().strip() or None
    except FileNotFoundError:
        return None
