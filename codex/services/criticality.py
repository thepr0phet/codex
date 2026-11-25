"""Shared task criticality level normalization, defaults, and ranking."""

import re
from typing import Any


CRITICALITY_COLORS = ("neutral", "info", "warning", "danger")

DEFAULT_CRITICALITY_LEVELS: tuple[dict[str, str], ...] = (
    {"key": "critical", "label": "Critical", "color": "danger"},
    {"key": "high", "label": "High", "color": "warning"},
    {"key": "medium", "label": "Medium", "color": "info"},
    {"key": "low", "label": "Low", "color": "neutral"},
)


class CriticalityError(ValueError):
    """Raised when a criticality level configuration is invalid."""


def default_criticality_levels() -> list[dict[str, str]]:
    """Return a mutable copy of the default instance criticality levels."""
    return [dict(item) for item in DEFAULT_CRITICALITY_LEVELS]


def _slugify_key(label: str, used_keys: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", label.casefold()).strip("_") or "level"
    candidate = base[:60]
    suffix = 2
    while candidate in used_keys:
        tail = f"_{suffix}"
        candidate = f"{base[:60 - len(tail)]}{tail}"
        suffix += 1
    return candidate


def normalize_criticality_levels(raw_levels: Any) -> list[dict[str, str]]:
    """Validate and normalize an ordered (highest-first) list of criticality levels."""
    if not isinstance(raw_levels, list) or not raw_levels:
        raise CriticalityError("At least one criticality level is required")

    normalized: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()

    for entry in raw_levels:
        if not isinstance(entry, dict):
            raise CriticalityError("Each criticality level must be an object")
        raw_label = entry.get("label")
        if not isinstance(raw_label, str) or not raw_label.strip():
            raise CriticalityError("Criticality level name must not be empty")
        label = raw_label.strip()
        if len(label) > 60:
            raise CriticalityError("Criticality level name cannot exceed 60 characters")
        normalized_label = label.casefold()
        if normalized_label in seen_labels:
            raise CriticalityError(f"Duplicate criticality level name {label!r}")

        raw_key = entry.get("key", "")
        if not isinstance(raw_key, str):
            raise CriticalityError("Criticality level key must be text")
        key = raw_key.strip().lower()
        if key:
            if len(key) > 60 or not re.fullmatch(r"[a-z0-9_.-]+", key):
                raise CriticalityError(
                    "Criticality level key must use letters, digits, '_', '-', or '.'"
                )
            if key in seen_keys:
                raise CriticalityError(f"Duplicate criticality level key {key!r}")
        else:
            key = _slugify_key(label, seen_keys)

        color = entry.get("color", "neutral")
        if not isinstance(color, str) or color.strip().lower() not in CRITICALITY_COLORS:
            raise CriticalityError(
                f"Criticality color must be one of {', '.join(CRITICALITY_COLORS)}"
            )

        normalized.append(
            {
                "key": key,
                "label": label,
                "color": color.strip().lower(),
            }
        )
        seen_keys.add(key)
        seen_labels.add(normalized_label)

    return normalized


def criticality_rank_map(levels: list[dict[str, str]]) -> dict[str, int]:
    """Return a mapping from level key to sort rank (0 = highest priority)."""
    return {level["key"]: index for index, level in enumerate(levels)}


def default_level_key(levels: list[dict[str, str]]) -> str:
    """Return the default level key ('low' if configured, otherwise the lowest-rank level)."""
    for level in levels:
        if level["key"] == "low":
            return "low"
    return levels[-1]["key"]
