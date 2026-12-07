"""Points formulas, entry logging, and append-only entry corrections."""

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

from codex.services.presets import list_presets
from codex.services.projects import canonical_project_id, list_projects
from codex.storage.csv_store import POINTS_LOG_COLUMNS, append_csv_row, read_csv_rows


class PointsError(ValueError):
    """Raised when a points entry is invalid or unavailable."""


def eastern_timestamp() -> str:
    utc_now = datetime.now(timezone.utc)
    year = utc_now.year
    dst_start = datetime(year, 3, 8, 7, tzinfo=timezone.utc)
    dst_start += timedelta(days=(6 - dst_start.weekday()) % 7)
    dst_end = datetime(year, 11, 1, 6, tzinfo=timezone.utc)
    dst_end += timedelta(days=(6 - dst_end.weekday()) % 7)
    offset_hours = -4 if dst_start <= utc_now < dst_end else -5
    eastern_now = utc_now.astimezone(timezone(timedelta(hours=offset_hours)))
    return eastern_now.isoformat(timespec="seconds")


def resolve_entry_project_id(
    data_dir: str | Path,
    user_id: str,
    row: dict[str, str],
) -> str:
    """Resolve the Project for a logged point or task outcome."""
    root = Path(data_dir)
    projects = list_projects(root, user_id)
    project_ids = {project["id"] for project in projects}
    default_project_id = next(
        project["id"] for project in projects if project.get("is_default")
    )
    outcome_project_id = canonical_project_id(root, row.get("project_id", ""))
    if outcome_project_id and outcome_project_id in project_ids:
        return outcome_project_id

    presets = list_presets(root)
    preset_id = row.get("preset_id", "")
    preset = next((item for item in presets if item["id"] == preset_id), None)
    if preset is not None:
        project_id = preset.get("project_id", "")
        return project_id if project_id in project_ids else default_project_id

    task_name = row.get("task_name", "").strip().casefold()
    if task_name:
        matching_preset = next(
            (item for item in presets if item["name"].strip().casefold() == task_name),
            None,
        )
        if matching_preset is not None:
            project_id = matching_preset.get("project_id", "")
            return project_id or default_project_id
    return ""


def _clean_nonnegative(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise PointsError(f"{label} must be a non-negative number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise PointsError(f"{label} must be a non-negative number") from error
    if not math.isfinite(number) or number < 0:
        raise PointsError(f"{label} must be a non-negative number")
    return number


def _format_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def list_points_entries(data_dir: str | Path) -> list[dict[str, str]]:
    rows = read_csv_rows(Path(data_dir) / "points-log.csv", POINTS_LOG_COLUMNS)
    latest: dict[str, tuple[int, dict[str, str]]] = {}
    for index, row in enumerate(rows):
        latest[row["entry_id"]] = (index, row)
    return sorted(
        (row for _, row in latest.values() if row["action"] != "delete"),
        key=lambda entry: latest[entry["entry_id"]][0],
        reverse=True,
    )


def log_points_entry(
    data_dir: str | Path,
    *,
    user_id: str,
    task_name: str,
    points: Any,
    source: str,
    preset_id: str = "",
    variant: str = "",
    time_spent_minutes: Any = "",
) -> dict[str, str]:
    name = task_name.strip() if isinstance(task_name, str) else ""
    if not name:
        raise PointsError("Task name must not be empty")
    if source not in {"preset", "manual"}:
        raise PointsError("Source must be preset or manual")
    amount = _clean_nonnegative(points, "Points")
    minutes = ""
    if time_spent_minutes not in ("", None):
        minutes = _format_number(_clean_nonnegative(time_spent_minutes, "Time spent"))

    row = {
        "row_id": str(uuid4()),
        "timestamp_et": eastern_timestamp(),
        "user_id": user_id,
        "entry_id": str(uuid4()),
        "task_name": name,
        "preset_id": preset_id,
        "variant": variant,
        "source": source,
        "points": _format_number(amount),
        "time_spent_minutes": minutes,
        "action": "add",
    }
    append_csv_row(Path(data_dir) / "points-log.csv", POINTS_LOG_COLUMNS, row)
    return row


def _current_entry(data_dir: str | Path, entry_id: str) -> dict[str, str]:
    rows = read_csv_rows(Path(data_dir) / "points-log.csv", POINTS_LOG_COLUMNS)
    latest = next((row for row in reversed(rows) if row["entry_id"] == entry_id), None)
    if latest is None or latest["action"] == "delete":
        raise PointsError(f"No active points entry exists with ID {entry_id!r}")
    return latest


def _append_revision(
    data_dir: str | Path,
    entry: dict[str, str],
    *,
    action: str,
) -> dict[str, str]:
    row = {**entry, "row_id": str(uuid4()), "timestamp_et": eastern_timestamp(), "action": action}
    append_csv_row(Path(data_dir) / "points-log.csv", POINTS_LOG_COLUMNS, row)
    return row


def edit_points_entry(
    data_dir: str | Path,
    entry_id: str,
    *,
    user_id: str,
    task_name: str,
    points: Any,
    time_spent_minutes: Any = "",
) -> dict[str, str]:
    entry = _current_entry(data_dir, entry_id)
    if entry["user_id"] != user_id:
        raise PointsError("Cannot edit another user's points entry")
    name = task_name.strip() if isinstance(task_name, str) else ""
    if not name:
        raise PointsError("Task name must not be empty")
    amount = _clean_nonnegative(points, "Points")
    minutes = ""
    if time_spent_minutes not in ("", None):
        minutes = _format_number(_clean_nonnegative(time_spent_minutes, "Time spent"))
    updated = {
        **entry,
        "task_name": name,
        "points": _format_number(amount),
        "time_spent_minutes": minutes,
    }
    return _append_revision(data_dir, updated, action="edit")


def delete_points_entry(
    data_dir: str | Path,
    entry_id: str,
    *,
    user_id: str,
) -> dict[str, str]:
    entry = _current_entry(data_dir, entry_id)
    if entry["user_id"] != user_id:
        raise PointsError("Cannot delete another user's points entry")
    return _append_revision(data_dir, entry, action="delete")
