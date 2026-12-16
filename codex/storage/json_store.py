"""JSON reads and writes with schema versioning."""

import json
import os
from copy import deepcopy
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from codex.storage import (
    get_request_cache_value,
    invalidate_request_cache,
    set_request_cache_value,
)
from codex.storage.locking import (
    _replace_json_atomically,
    atomic_write_json,
    ensure_directory,
    file_lock,
)
from codex.storage.migrations import migrate_document, validate_schema_version


def read_json(
    path: str | Path,
    *,
    document_type: str | None = None,
) -> dict[str, Any]:
    """Read JSON and optionally migrate it before returning."""
    target = Path(path)
    cache_namespace = f"json:{document_type or ''}"
    cached, data = get_request_cache_value(cache_namespace, target)
    if cached:
        return data

    with file_lock(target):
        with target.open(encoding="utf-8") as source:
            data = json.load(source)

        if not isinstance(data, dict):
            raise ValueError(f"Expected a JSON object in {target}")

        if document_type is None:
            validate_schema_version(data, str(target))
        else:
            migrated = migrate_document(document_type, data)
            if migrated != data:
                _replace_json_atomically(target, migrated)
                invalidate_request_cache(target)
                data = migrated

    set_request_cache_value(cache_namespace, target, data)
    return data


def write_json(path: str | Path, data: Mapping[str, Any]) -> None:
    """Atomically write a JSON object while holding its sidecar lock."""
    validate_schema_version(data, str(path))
    atomic_write_json(path, data)


def delete_json(path: str | Path) -> bool:
    """Delete a JSON document while holding its sidecar lock."""
    target = Path(path)
    with file_lock(target):
        try:
            target.unlink()
        except FileNotFoundError:
            invalidate_request_cache(target)
            return False
    invalidate_request_cache(target)
    return True


def create_json_if_absent(path: str | Path, data: Mapping[str, Any]) -> bool:
    """Create a JSON file only if no filesystem entry already exists."""
    target = Path(path)
    validate_schema_version(data, str(target))
    ensure_directory(target.parent)

    with file_lock(target):
        if os.path.lexists(target):
            return False
        _replace_json_atomically(target, data)
        invalidate_request_cache(target)
        return True


def list_json_files(directory: str | Path) -> list[Path]:
    """Return JSON files in a directory in stable filename order."""
    return sorted(Path(directory).glob("*.json"), key=lambda path: path.name)


def update_json(
    path: str | Path,
    updater: Callable[[dict[str, Any]], Mapping[str, Any]],
    *,
    document_type: str | None = None,
) -> dict[str, Any]:
    """Read, update, and atomically replace a JSON object under one lock."""
    target = Path(path)
    with file_lock(target):
        with target.open(encoding="utf-8") as source:
            original = json.load(source)
        if not isinstance(original, dict):
            raise ValueError(f"Expected a JSON object in {target}")

        if document_type is None:
            validate_schema_version(original, str(target))
            current = original
        else:
            current = migrate_document(document_type, original)

        updated = updater(deepcopy(current))
        if not isinstance(updated, Mapping):
            raise TypeError("JSON updater must return an object")
        result = dict(updated)
        validate_schema_version(result, str(target))

        if result != original:
            _replace_json_atomically(target, result)
    invalidate_request_cache(target)
    return result
