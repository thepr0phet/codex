"""First-run data bootstrap."""

import json
from pathlib import Path
from typing import Any

from codex.storage.json_store import create_json_if_absent, read_json
from codex.storage.locking import ensure_directory
from codex.storage.migrations import MigrationError


class BootstrapError(RuntimeError):
    """Raised when existing instance data cannot be safely initialized."""


SETTINGS_DEFAULTS: dict[str, Any] = {
    "schema_version": 1,
    "setup_complete": False,
    "access_mode": "host_only",
    "allowed_ips": [],
    "sanity_check": {
        "enabled": False,
        "threshold": 60,
        "name": "sanity check",
    },
}
USERS_DEFAULTS: dict[str, Any] = {"schema_version": 1, "users": []}
PRESETS_DEFAULTS: dict[str, Any] = {"schema_version": 1, "presets": []}


def _read_or_create(
    path: Path,
    defaults: dict[str, Any],
    document_type: str,
) -> dict[str, Any]:
    create_json_if_absent(path, defaults)
    try:
        return read_json(path, document_type=document_type)
    except (json.JSONDecodeError, MigrationError) as error:
        raise BootstrapError(f"Cannot safely load existing data file {path}: {error}") from error


def _validate_settings(settings: dict[str, Any], path: Path) -> None:
    if type(settings.get("setup_complete")) is not bool:
        raise BootstrapError(f"Invalid setup_complete value in {path}")
    access_mode = settings.get("access_mode")
    if not isinstance(access_mode, str) or access_mode not in {"host_only", "allow_list"}:
        raise BootstrapError(f"Invalid access_mode value in {path}")
    if not isinstance(settings.get("allowed_ips"), list) or not all(
        isinstance(address, str) for address in settings["allowed_ips"]
    ):
        raise BootstrapError(f"Invalid allowed_ips value in {path}")

    sanity_check = settings.get("sanity_check")
    if not isinstance(sanity_check, dict):
        raise BootstrapError(f"Invalid sanity_check value in {path}")
    if (
        type(sanity_check.get("enabled")) is not bool
        or type(sanity_check.get("threshold")) not in (int, float)
        or not isinstance(sanity_check.get("name"), str)
    ):
        raise BootstrapError(f"Invalid sanity_check settings in {path}")


def _validate_collection(data: dict[str, Any], key: str, path: Path) -> None:
    items = data.get(key)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise BootstrapError(f"Invalid {key} collection in {path}")


def bootstrap_data(data_dir: str | Path) -> bool:
    """Create missing instance data and return whether setup is required."""
    root = Path(data_dir)
    for directory in (root, root / "users", root / "uploads", root / "backups"):
        ensure_directory(directory)

    settings_path = root / "settings.json"
    users_path = root / "users.json"
    presets_path = root / "presets.json"

    settings = _read_or_create(settings_path, SETTINGS_DEFAULTS, "settings")
    _validate_settings(settings, settings_path)

    users = _read_or_create(users_path, USERS_DEFAULTS, "users")
    _validate_collection(users, "users", users_path)

    presets = _read_or_create(presets_path, PRESETS_DEFAULTS, "presets")
    _validate_collection(presets, "presets", presets_path)

    return not settings["setup_complete"] or not users["users"]
