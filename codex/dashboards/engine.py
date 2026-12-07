"""Dashboard grid, filters, and point calculations."""

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from codex.services.presets import list_presets
from codex.services.dashboards import dashboard_widgets
from codex.services.points import eastern_timestamp
from codex.services.projects import (
    canonical_project_id,
    get_effective_criticality_levels,
    list_projects,
)
from codex.services.todo_lists import ALL_TASKS_ID, list_tasks_across_users
from codex.services.users import list_users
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
    *,
    custom_start_date: str = "",
    custom_end_date: str = "",
) -> bool:
    if time_range == "all":
        return True
    timestamp = _timestamp(row)
    if timestamp is None:
        return False
    if time_range == "custom":
        try:
            start_date = date.fromisoformat(custom_start_date)
            end_date = date.fromisoformat(custom_end_date)
        except ValueError:
            return False
        return start_date <= timestamp.date() <= end_date
    if time_range in {"day", "week", "month"}:
        reference_date = (
            now.date()
            if now is not None
            else datetime.fromisoformat(eastern_timestamp()).date()
        )
        entry_date = timestamp.date()
        if time_range == "day":
            return entry_date == reference_date
        if time_range == "week":
            return entry_date.isocalendar()[:2] == reference_date.isocalendar()[:2]
        return (
            entry_date.year == reference_date.year
            and entry_date.month == reference_date.month
        )
    reference = now or datetime.now(timestamp.tzinfo)
    if reference.tzinfo is None and timestamp.tzinfo is not None:
        reference = reference.replace(tzinfo=timestamp.tzinfo)
    elif reference.tzinfo is not None and timestamp.tzinfo is not None:
        reference = reference.astimezone(timestamp.tzinfo)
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


def _dimension_value(
    row: dict[str, str],
    metric: str,
    *,
    projects_by_id: dict[str, dict[str, Any]],
    presets_by_id: dict[str, dict[str, Any]],
    presets_by_name: dict[str, dict[str, Any]],
    users_by_id: dict[str, dict[str, Any]],
    priority_labels: dict[str, dict[str, str]],
) -> str:
    if metric == "project":
        if row.get("_project_name"):
            return row["_project_name"]
        project = projects_by_id.get(row.get("_project_id", ""))
        return project["name"] if project else "Unassigned"
    if metric == "task":
        preset = presets_by_id.get(row.get("preset_id", ""))
        if preset is None:
            preset = presets_by_name.get(row.get("task_name", "").strip().casefold())
        return preset["name"] if preset else (row.get("task_name", "").strip() or "Custom")
    if metric == "user":
        user = users_by_id.get(row.get("user_id", ""))
        return user["display_name"] if user else "Unknown user"
    priority = row.get("priority", "").strip()
    if not priority:
        return "Unspecified"
    project_id = row.get("_project_id", "")
    return priority_labels.get(project_id, {}).get(priority, priority.replace("_", " ").title())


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
    outcome_project_id = canonical_project_id(root, row.get("project_id", ""))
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
        if project_id in {project["id"] for project in projects}:
            return project_id
        return default_project_id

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
    widgets = dashboard_widgets(dashboard)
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
    user_ids = [
        selected_user_id
        for selected_user_id in dashboard.get("user_ids", [])
        if isinstance(selected_user_id, str) and selected_user_id
    ]
    user_ids_set = set(user_ids)
    user_filter_enabled = dashboard.get("user_filter_enabled", False)
    time_range = dashboard.get("time_range", "all")

    point_rows = _latest_entries(
        read_csv_rows(root / "points-log.csv", POINTS_LOG_COLUMNS)
    )
    outcome_rows = _latest_entries(
        read_csv_rows(root / "task-outcomes.csv", TASK_OUTCOMES_COLUMNS)
    )

    widget_metrics = {
        widget_type: next(
            (
                widget["metric"]
                for widget in widgets
                if widget["type"] == widget_type and "metric" in widget
            ),
            "disabled",
        )
        for widget_type in ("projects", "timechart", "pie")
    }
    include_all_profiles = any(
        widget.get("metric") == "user" for widget in widgets
    )

    def include_user_row(row_user_id: str) -> bool:
        if user_filter_enabled:
            return row_user_id in user_ids_set
        return row_user_id == user_id or include_all_profiles

    combined: list[dict[str, str]] = []
    for row in point_rows:
        if include_user_row(row["user_id"]):
            combined.append({**row, "_log_type": "points"})
    for row in outcome_rows:
        if include_user_row(row["user_id"]):
            combined.append({**row, "_log_type": "outcome"})

    projects = list_projects(root, user_id)
    projects_by_id = {project["id"]: project for project in projects}
    projects_by_owner: dict[str, dict[str, dict[str, Any]]] = {
        user_id: projects_by_id
    }
    selected_project_names = {
        project["name"]
        for project in projects
        if project["id"] in project_ids_set
    }
    presets = list_presets(root)
    presets_by_id = {preset["id"]: preset for preset in presets}
    presets_by_name = {
        preset["name"].strip().casefold(): preset
        for preset in presets
    }
    users_by_id = {user["id"]: user for user in list_users(root)}
    priority_labels: dict[str, dict[str, str]] = {}
    for project in projects:
        priority_labels[project["id"]] = {
            level["key"]: level["label"]
            for level in get_effective_criticality_levels(
                root,
                user_id,
                project["id"],
            )
        }

    widget_results = {
        widget["id"]: {
            "total_points": 0.0,
            "breakdown_totals": {},
            "daily_totals": {},
            "pie_totals": {},
            "recent_entries": [],
        }
        for widget in widgets
    }

    for row in combined:
        row_user_id = row["user_id"]
        is_active_user = row_user_id == user_id
        project_id = resolve_entry_project_id(root, row_user_id, row)
        if row_user_id not in projects_by_owner:
            projects_by_owner[row_user_id] = {
                project["id"]: project
                for project in list_projects(root, row_user_id)
            }
        owner_projects = projects_by_owner[row_user_id]
        owner_project = owner_projects.get(project_id)
        if project_filter_enabled:
            if is_active_user:
                project_included = project_id in project_ids_set
            else:
                project_included = bool(
                    owner_project
                    and owner_project["name"] in selected_project_names
                )
            if not project_included:
                continue
        include_in_dashboard = is_active_user or user_filter_enabled
        amount = _points(row)
        row_with_project = {
            **row,
            "_project_id": project_id,
            "_project_name": owner_project["name"] if owner_project else "Unassigned",
        }
        timestamp = _timestamp(row)
        for widget in widgets:
            widget_type = widget["type"]
            if widget_type == "tasks" or not _in_time_range(
                row,
                widget["time_range"],
                now,
                custom_start_date=widget["custom_start_date"],
                custom_end_date=widget["custom_end_date"],
            ):
                continue
            result = widget_results[widget["id"]]
            if widget_type == "total":
                if include_in_dashboard:
                    result["total_points"] += amount
            elif widget_type == "recent":
                if include_in_dashboard:
                    result["recent_entries"].append(row_with_project)
            elif widget_type in {"projects", "timechart", "pie"}:
                metric = widget["metric"]
                if not (
                    include_in_dashboard
                    or metric == "user" and include_all_profiles
                ):
                    continue
                name = _dimension_value(
                    row_with_project,
                    metric,
                    projects_by_id=projects_by_id,
                    presets_by_id=presets_by_id,
                    presets_by_name=presets_by_name,
                    users_by_id=users_by_id,
                    priority_labels=priority_labels,
                )
                if widget_type == "projects":
                    breakdown_totals = result["breakdown_totals"]
                    breakdown_totals[name] = (
                        breakdown_totals.get(name, 0.0) + amount
                    )
                elif widget_type == "timechart" and timestamp is not None:
                    date_key = timestamp.date().isoformat()
                    daily_totals = result["daily_totals"]
                    daily_totals.setdefault(date_key, {})
                    daily_totals[date_key][name] = (
                        daily_totals[date_key].get(name, 0.0) + amount
                    )
                elif widget_type == "pie":
                    pie_totals = result["pie_totals"]
                    pie_totals[name] = pie_totals.get(name, 0.0) + amount

    task_profiles = user_ids if user_filter_enabled else [user_id]
    dashboard_tasks = list_tasks_across_users(
        root,
        user_id,
        ALL_TASKS_ID,
        task_user_ids=task_profiles,
        task_user_filter_enabled=True,
    )
    if project_filter_enabled:
        dashboard_tasks = [
            task for task in dashboard_tasks
            if task.get("project_id") in project_ids_set
        ]
    dashboard_tasks = [
        {
            **task,
            "task_profile_name": users_by_id.get(
                task.get("_task_store_user_id", ""),
                {},
            ).get("display_name", "Unknown user"),
            "assigned_user_name": users_by_id.get(
                task.get("assigned_user_id", ""),
                {},
            ).get("display_name", "Unassigned"),
            "project_name": projects_by_id.get(
                task.get("project_id", ""),
                {},
            ).get("name", "Unassigned"),
        }
        for task in dashboard_tasks
    ]

    for result in widget_results.values():
        result["breakdown_totals"] = [
            {"name": name, "points": points}
            for name, points in sorted(
                result["breakdown_totals"].items(),
                key=lambda item: (-item[1], item[0].casefold()),
            )
        ]
        result["daily_totals"] = [
            {"date": date_key, "series": series}
            for date_key, series in sorted(result["daily_totals"].items())
        ]
        result["pie_totals"] = [
            {"name": name, "points": points}
            for name, points in sorted(
                result["pie_totals"].items(),
                key=lambda item: (-item[1], item[0]),
            )
        ]
        result["recent_entries"].sort(
            key=lambda row: (
                _timestamp(row) or datetime.min.replace(tzinfo=None)
            ).isoformat(),
            reverse=True,
        )
        result["recent_entries"] = result["recent_entries"][:20]

    def first_widget_data(widget_type: str) -> dict[str, Any]:
        widget = next((item for item in widgets if item["type"] == widget_type), None)
        if widget is not None:
            return widget_results[widget["id"]]
        return {
            "total_points": 0.0,
            "breakdown_totals": [],
            "daily_totals": [],
            "pie_totals": [],
            "recent_entries": [],
        }

    total_data = first_widget_data("total")
    recent_data = first_widget_data("recent")
    breakdown_data = first_widget_data("projects")
    timechart_data = first_widget_data("timechart")
    pie_data = first_widget_data("pie")

    return {
        "total_points": total_data["total_points"],
        "project_totals": breakdown_data["breakdown_totals"],
        "breakdown_totals": breakdown_data["breakdown_totals"],
        "daily_totals": timechart_data["daily_totals"],
        "pie_totals": pie_data["pie_totals"],
        "recent_entries": recent_data["recent_entries"],
        "widgets": widget_results,
        "tasks": dashboard_tasks,
        "projects": projects,
        "projects_by_id": projects_by_id,
        "selected_project_ids": project_ids,
        "project_filter_enabled": project_filter_enabled,
        "selected_user_ids": user_ids,
        "user_filter_enabled": user_filter_enabled,
        "time_range": time_range,
        "widget_metrics": widget_metrics,
    }
