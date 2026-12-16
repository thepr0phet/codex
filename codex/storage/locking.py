"""Cross-platform file locking and atomic JSON writes."""

import json
import os
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from codex.storage import invalidate_request_cache


@contextmanager
def file_lock(path: str | Path) -> Iterator[None]:
    """Exclusively lock a path using a persistent sidecar lock file."""
    target = Path(path)
    ensure_directory(target.parent)
    lock_path = target.with_name(f".{target.name}.lock")

    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def ensure_directory(path: str | Path) -> None:
    """Create a directory and its parents if they do not already exist."""
    Path(path).mkdir(parents=True, exist_ok=True)


def create_directory_if_absent(path: str | Path) -> bool:
    """Create one directory without reusing an existing filesystem entry."""
    try:
        Path(path).mkdir()
    except FileExistsError:
        return False
    return True


def atomic_write_json(path: str | Path, data: Mapping[str, Any]) -> None:
    """Write JSON under a lock, replacing the destination atomically."""
    target = Path(path)
    ensure_directory(target.parent)

    with file_lock(target):
        _replace_json_atomically(target, data)
    invalidate_request_cache(target)


def _replace_json_atomically(path: Path, data: Mapping[str, Any]) -> None:
    """Replace a JSON file atomically; the caller must hold its file lock."""
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary_file:
            json.dump(data, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)
