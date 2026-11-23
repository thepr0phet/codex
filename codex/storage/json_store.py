"""JSON reads and writes with schema versioning."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from codex.storage.locking import atomic_write_json, file_lock


def read_json(path: str | Path) -> dict[str, Any]:
    """Read a JSON object while holding its sidecar lock."""
    target = Path(path)
    with file_lock(target):
        with target.open(encoding="utf-8") as source:
            data = json.load(source)

    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {target}")
    return data


def write_json(path: str | Path, data: Mapping[str, Any]) -> None:
    """Atomically write a JSON object while holding its sidecar lock."""
    atomic_write_json(path, data)
