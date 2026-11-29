"""First-run data bootstrap."""

import ipaddress
import json
import math
import uuid
from pathlib import Path
from typing import Any

from codex.services.criticality import (
    CriticalityError,
    default_criticality_levels,
    normalize_criticality_levels,
)
from codex.services.task_status import (
    TaskStatusError,
    default_task_status_levels,
    normalize_task_status_levels,
)
from codex.storage.json_store import create_json_if_absent, read_json
from codex.storage.csv_store import (
    POINTS_LOG_COLUMNS,
    TASK_OUTCOMES_COLUMNS,
    CsvStoreError,
    ensure_csv,
)
from codex.storage.locking import ensure_directory
from codex.storage.migrations import MigrationError


class BootstrapError(RuntimeError):
    """Raised when existing instance data cannot be safely initialized."""


SETTINGS_DEFAULTS: dict[str, Any] = {
    "schema_version": 1,
    "setup_complete": False,
    "access_mode": "internal",
    "allowed_ips": [],
    "ip_users": {},
    "sanity_check": {
        "enabled": False,
        "threshold": 60,
        "name": "sanity check",
    },
    "blinders": {
        "enabled": True,
        "disabled_list_ids": [],
        "disabled_project_ids": [],
    },
    "task_assignment": {
        "enabled": False,
        "disabled_list_ids": [],
        "disabled_project_ids": [],
    },
    "task_criticality": {
        "enabled": False,
        "disabled_list_ids": [],
        "disabled_project_ids": [],
        "levels": default_criticality_levels(),
    },
    "task_status": {
        "enabled": True,
        "disabled_list_ids": [],
        "disabled_project_ids": [],
        "levels": default_task_status_levels(),
    },
    "undo_window_seconds": 3.0,
    "matcher_min_score": 0.4,
    "log_animation_delay_ms": 750,
    "log_sound_enabled": True,
    "complete_sound_enabled": True,
}
USERS_DEFAULTS: dict[str, Any] = {"schema_version": 1, "users": []}
PRESETS_DEFAULTS: dict[str, Any] = {
    "schema_version": 5,
    "presets": [],
}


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
    if not isinstance(access_mode, str) or access_mode not in {
        "host_only",
        "allow_list",
        "internal",
    }:
        raise BootstrapError(f"Invalid access_mode value in {path}")
    allowed_ips = settings.get("allowed_ips")
    if not isinstance(allowed_ips, list) or not all(isinstance(address, str) for address in allowed_ips):
        raise BootstrapError(f"Invalid allowed_ips value in {path}")
    for address in allowed_ips:
        try:
            if "/" in address:
                ipaddress.ip_network(address, strict=False)
            else:
                ipaddress.ip_address(address)
        except ValueError as error:
            raise BootstrapError(f"Invalid allowed IP or CIDR value in {path}: {address}") from error

    sanity_check = settings.get("sanity_check")
    if not isinstance(sanity_check, dict):
        raise BootstrapError(f"Invalid sanity_check value in {path}")
    if (
        type(sanity_check.get("enabled")) is not bool
        or type(sanity_check.get("threshold")) not in (int, float)
        or not isinstance(sanity_check.get("name"), str)
    ):
        raise BootstrapError(f"Invalid sanity_check settings in {path}")
    ip_users = settings.get("ip_users", {})
    if not isinstance(ip_users, dict) or not all(
        isinstance(address, str) and isinstance(user_id, str)
        for address, user_id in ip_users.items()
    ):
        raise BootstrapError(f"Invalid ip_users settings in {path}")
    for feature_key in ("blinders", "task_assignment", "task_criticality", "task_status"):
        feature = settings.get(feature_key)
        if feature is not None:
            if not isinstance(feature, dict):
                raise BootstrapError(f"Invalid {feature_key} value in {path}")
            if type(feature.get("enabled", True)) is not bool:
                raise BootstrapError(f"Invalid {feature_key}.enabled value in {path}")
            for key in ("disabled_list_ids", "disabled_project_ids"):
                items = feature.get(key, [])
                if not isinstance(items, list) or not all(
                    isinstance(item, str) for item in items
                ):
                    raise BootstrapError(f"Invalid {feature_key}.{key} value in {path}")
            if feature_key == "task_criticality" and "levels" in feature:
                try:
                    normalize_criticality_levels(feature["levels"])
                except CriticalityError as error:
                    raise BootstrapError(
                        f"Invalid task_criticality.levels value in {path}: {error}"
                    ) from error
            if feature_key == "task_status" and "levels" in feature:
                try:
                    normalize_task_status_levels(feature["levels"])
                except TaskStatusError as error:
                    raise BootstrapError(
                        f"Invalid task_status.levels value in {path}: {error}"
                    ) from error
    undo_window = settings.get("undo_window_seconds", 3.0)
    if (
        type(undo_window) not in (int, float)
        or not math.isfinite(undo_window)
        or undo_window < 0
        or undo_window > 60
    ):
        raise BootstrapError(f"Invalid undo_window_seconds value in {path}")
    matcher_min_score = settings.get("matcher_min_score", 0.4)
    if (
        type(matcher_min_score) not in (int, float)
        or not math.isfinite(matcher_min_score)
        or matcher_min_score < 0
        or matcher_min_score > 1
    ):
        raise BootstrapError(f"Invalid matcher_min_score value in {path}")
    log_delay = settings.get("log_animation_delay_ms", 750)
    if type(log_delay) is not int or log_delay < 0 or log_delay > 10000:
        raise BootstrapError(f"Invalid log_animation_delay_ms value in {path}")
    for sound_key in ("log_sound_enabled", "complete_sound_enabled"):
        if type(settings.get(sound_key, True)) is not bool:
            raise BootstrapError(f"Invalid {sound_key} value in {path}")


def _validate_collection(data: dict[str, Any], key: str, path: Path) -> None:
    items = data.get(key)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise BootstrapError(f"Invalid {key} collection in {path}")
    if key == "users":
        ids: set[str] = set()
        names: set[str] = set()
        for user in items:
            user_id = user.get("id")
            display_name = user.get("display_name")
            if not isinstance(user_id, str) or not isinstance(display_name, str):
                raise BootstrapError(f"Invalid user record in {path}")
            try:
                parsed_id = uuid.UUID(user_id)
            except ValueError as error:
                raise BootstrapError(f"Invalid user ID in {path}: {user_id}") from error
            if parsed_id.version != 4 or str(parsed_id) != user_id:
                raise BootstrapError(f"Invalid user ID in {path}: {user_id}")
            normalized_name = display_name.strip().casefold()
            if not normalized_name or display_name != display_name.strip():
                raise BootstrapError(f"Invalid display name in {path}")
            if user_id in ids or normalized_name in names:
                raise BootstrapError(f"Duplicate user ID or display name in {path}")
            ids.add(user_id)
            names.add(normalized_name)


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

    try:
        ensure_csv(root / "points-log.csv", POINTS_LOG_COLUMNS)
        ensure_csv(root / "task-outcomes.csv", TASK_OUTCOMES_COLUMNS)
    except CsvStoreError as error:
        raise BootstrapError(f"Cannot safely initialize CSV logs in {root}: {error}") from error

    return not settings["setup_complete"] or not users["users"]
