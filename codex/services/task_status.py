"""Task status definitions and validation."""

import re
from typing import Any


STATUS_COLORS = (
    "neutral",
    "info",
    "warning",
    "danger",
    "success",
    "purple",
    "teal",
    "orange",
    "pink",
    "indigo",
)
TERMINAL_STATUS_LEVELS = (
    {"key": "completed", "label": "Completed", "color": "success"},
    {"key": "rejected", "label": "Rejected", "color": "danger"},
)
DEFAULT_TASK_STATUS_LEVELS = (
    {"key": "in_progress", "label": "In progress", "color": "info"},
    {"key": "na", "label": "N/A", "color": "neutral"},
    {"key": "on_hold", "label": "On hold", "color": "warning"},
)
_KEY_PATTERN = re.compile(r"[a-z0-9_.-]{1,60}\Z")


class TaskStatusError(ValueError):
    """Raised when a Task Status definition is invalid."""


def default_task_status_levels() -> list[dict[str, str]]:
    """Return the default intermediate statuses followed by fixed terminal statuses."""
    return [
        *(dict(level) for level in DEFAULT_TASK_STATUS_LEVELS),
        *(dict(level) for level in TERMINAL_STATUS_LEVELS),
    ]


def is_valid_task_status_key(value: Any) -> bool:
    return isinstance(value, str) and _KEY_PATTERN.fullmatch(value) is not None


def normalize_task_status_levels(raw_levels: Any) -> list[dict[str, str]]:
    """Validate configurable intermediate statuses and preserve fixed terminal states."""
    if not isinstance(raw_levels, list):
        raise TaskStatusError("Task Status levels must be a list")
    normalized: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()
    for entry in raw_levels:
        if not isinstance(entry, dict):
            raise TaskStatusError("Each Task Status level must be an object")
        raw_label = entry.get("label")
        if not isinstance(raw_label, str) or not raw_label.strip():
            raise TaskStatusError("Task Status name must not be empty")
        label = raw_label.strip()
        if len(label) > 60:
            raise TaskStatusError("Task Status name cannot exceed 60 characters")
        raw_key = entry.get("key", "")
        if not isinstance(raw_key, str):
            raise TaskStatusError("Task Status key must be text")
        key = raw_key.strip().lower()
        if not key:
            key = re.sub(r"[^a-z0-9]+", "_", label.casefold()).strip("_")[:60] or "status"
            base = key
            suffix = 2
            while key in seen_keys or key in {"completed", "rejected"}:
                tail = f"_{suffix}"
                key = f"{base[:60 - len(tail)]}{tail}"
                suffix += 1
        if not _KEY_PATTERN.fullmatch(key):
            raise TaskStatusError(
                "Task Status keys must use letters, digits, '_', '-', or '.'"
            )
        if key in {"completed", "rejected"}:
            continue
        if key in seen_keys:
            raise TaskStatusError(f"Duplicate Task Status key {key!r}")
        if label.casefold() in seen_labels:
            raise TaskStatusError(f"Duplicate Task Status name {label!r}")
        color = entry.get("color", "neutral")
        if not isinstance(color, str) or color.strip().lower() not in STATUS_COLORS:
            raise TaskStatusError(
                f"Task Status color must be one of {', '.join(STATUS_COLORS)}"
            )
        normalized.append(
            {"key": key, "label": label, "color": color.strip().lower()}
        )
        seen_keys.add(key)
        seen_labels.add(label.casefold())

    if "na" not in seen_keys:
        raise TaskStatusError("The default N/A status cannot be removed")
    for level in TERMINAL_STATUS_LEVELS:
        if level["label"].casefold() in seen_labels:
            raise TaskStatusError(f"Task Status name {level['label']!r} is reserved")
    return [
        *normalized,
        *(dict(level) for level in TERMINAL_STATUS_LEVELS),
    ]
