"""Dashboard grid, filters, and point calculations."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from codex.services.presets import list_presets
from codex.services.projects import list_projects
from codex.storage.csv_store import (
    POINTS_LOG_COLUMNS,
    TASK_OUTCOMES_COLUMNS,
    read_csv_rows,
)


def _latest_entries(
    rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    latest: dict[str, tuple[int, dict[str, str]]] = {}
    for index, row in enumerate(rows):
        latest[row["entry_id"]] = (index, row)
    return [row for _, row in latest.values() if row["action"] != "delete"]


def _timestamp(row: dict[str, str]) -> datetime | None:
    try:
        return datetime.fromisoformat(row["timestamp_et"])
    except (KeyError, TypeError, ValueError):
        return None


def _in_time_range(
    row: dict[str, str],
    time_range: str,
    now: datetime | None = None,
) -> bool:
    if time_range == "all":
        return True
    timestamp = _timestamp(row)
    if timestamp is None:
        return False
    reference = now or datetime.now(timestamp.tzinfo)
    if time_range == "7d":
        return timestamp >= reference - timedelta(days=7)
    if time_range == "30d":
        return timestamp >= reference - timedelta(days=30)
    return True


def _points(row: dict[str, str]) -> float:
    try:
        return float(row.get("points", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def resolve_entry_project_id(
    data_dir: str | Path,
    user_id: str,
    row: dict[str, str],
) -> str:
    """Resolve the Project for a log row using stable preset or task metadata."""
    root = Path(data_dir)
    projects = list_projects(root, user_id)
    default_project_id = next(
        project["id"] for project in projects if project.get("is_default")
    )
    outcome_project_id = row.get("project_id", "")
    if outcome_project_id and outcome_project_id in {project["id"] for project in projects}:
        return outcome_project_id
    presets = list_presets(root)

    preset_id = row.get("preset_id", "")
    preset = next(
        (item for item in presets if item["id"] == preset_id),
        None,
    )
    if preset is not None:
        project_id = preset.get("project_id", "")
        return project_id or default_project_id

    task_name = row.get("task_name", "").strip().casefold()
    if task_name:
        matching_preset = next(
            (
                item
                for item in presets
                if item["name"].strip().casefold() == task_name
            ),
            None,
        )
        if matching_preset is not None:
            project_id = matching_preset.get("project_id", "")
            return project_id or default_project_id

    return ""


def dashboard_data(
    data_dir: str | Path,
    user_id: str,
    dashboard: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read and aggregate the latest active log rows for one dashboard."""
    root = Path(data_dir)
    project_ids = [
        project_id
        for project_id in dashboard.get("project_ids", [])
        if isinstance(project_id, str) and project_id
    ]
    project_ids_set = set(project_ids)
    project_filter_enabled = dashboard.get(
        "project_filter_enabled",
        bool(project_ids),
    )
    time_range = dashboard.get("time_range", "all")

    point_rows = _latest_entries(
        read_csv_rows(root / "points-log.csv", POINTS_LOG_COLUMNS)
    )
    outcome_rows = _latest_entries(
        read_csv_rows(root / "task-outcomes.csv", TASK_OUTCOMES_COLUMNS)
    )

    combined: list[dict[str, str]] = []
    for row in point_rows:
        if row["user_id"] == user_id:
            combined.append({**row, "_log_type": "points"})
    for row in outcome_rows:
        if row["user_id"] == user_id:
            combined.append({**row, "_log_type": "outcome"})

    filtered: list[dict[str, str]] = []
    total = 0.0
    projects = list_projects(root, user_id)
    project_totals: dict[str, float] = {
        project["id"]: 0.0
        for project in projects
        if not project_filter_enabled or project["id"] in project_ids_set
    }
    projects_by_id = {project["id"]: project for project in projects}
    daily_totals: dict[str, dict[str, float]] = {}
    pie_totals: dict[str, float] = {}
    pie_group = dashboard.get("pie_group", "project")

    for row in combined:
        if not _in_time_range(row, time_range, now):
            continue
        project_id = resolve_entry_project_id(root, user_id, row)
        if project_filter_enabled and project_id not in project_ids_set:
            continue
        amount = _points(row)
        total += amount
        if project_id in project_totals:
            project_totals[project_id] += amount
        timestamp = _timestamp(row)
        if timestamp is not None:
            date_key = timestamp.date().isoformat()
            daily_totals.setdefault(date_key, {})
            daily_totals[date_key][project_id or "unknown"] = (
                daily_totals[date_key].get(project_id or "unknown", 0.0) + amount
            )
        if pie_group == "project":
            pie_name = projects_by_id.get(project_id, {}).get("name", "Unassigned")
        else:
            preset_id = row.get("preset_id", "")
            preset = next(
                (item for item in list_presets(root) if item["id"] == preset_id),
                None,
            )
            pie_name = preset["name"] if preset is not None else row.get("task_name", "Custom")
        pie_totals[pie_name] = pie_totals.get(pie_name, 0.0) + amount
        filtered.append({**row, "_project_id": project_id})

    filtered.sort(
        key=lambda row: (_timestamp(row) or datetime.min.replace(tzinfo=None)).isoformat(),
        reverse=True,
    )

    project_totals_output = [
        {
            "id": project["id"],
            "name": project["name"],
            "points": project_totals.get(project["id"], 0.0),
        }
        for project in projects
        if not project_filter_enabled or project["id"] in project_ids_set
    ]

    return {
        "total_points": total,
        "project_totals": project_totals_output,
        "daily_totals": [
            {"date": date_key, "series": series}
            for date_key, series in sorted(daily_totals.items())
        ],
        "pie_totals": [
            {"name": name, "points": points}
            for name, points in sorted(pie_totals.items(), key=lambda item: (-item[1], item[0]))
        ],
        "recent_entries": filtered[:20],
        "projects": projects,
        "projects_by_id": projects_by_id,
        "selected_project_ids": project_ids,
        "project_filter_enabled": project_filter_enabled,
        "time_range": time_range,
    }
