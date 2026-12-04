"""Per-user dashboard definitions."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from codex.services.projects import list_projects
from codex.services.users import list_users
from codex.services.workspace import set_profile_visibility
from codex.storage.json_store import read_json, update_json


class DashboardError(ValueError):
    """Raised when a dashboard operation violates the data model."""


class DashboardNotFoundError(DashboardError):
    """Raised when a dashboard ID is unknown."""


_WIDGET_METRICS = {"disabled", "project", "task", "user", "priority"}
_WIDGET_ORDER = ("total", "recent", "tasks", "projects", "timechart", "pie")


def _clean_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise DashboardError("Dashboard name must not be empty")
    return name.strip()


def list_dashboards(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    document = read_json(path)
    return list(document.get("dashboards", []))


def get_dashboard(
    data_dir: str | Path,
    user_id: str,
    dashboard_id: str,
) -> dict[str, Any]:
    dashboard = next(
        (
            item
            for item in list_dashboards(data_dir, user_id)
            if item.get("id") == dashboard_id
        ),
        None,
    )
    if dashboard is None:
        raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
    return dashboard


def rename_dashboard(
    data_dir: str | Path,
    user_id: str,
    dashboard_id: str,
    name: str,
) -> dict[str, Any]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned_name = _clean_name(name)
    renamed: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboards = document.get("dashboards", [])
        dashboard = next(
            (item for item in dashboards if item.get("id") == dashboard_id),
            None,
        )
        if dashboard is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
        if any(
            item.get("id") != dashboard_id
            and item["name"].casefold() == cleaned_name.casefold()
            for item in dashboards
        ):
            raise DashboardError(f"A dashboard named {cleaned_name!r} already exists")
        dashboard["name"] = cleaned_name
        renamed.update(dashboard)
        return document

    update_json(path, update)
    return renamed


def create_dashboard(
    data_dir: str | Path,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned_name = _clean_name(name)
    created: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboards = document.setdefault("dashboards", [])
        if any(item["name"].casefold() == cleaned_name.casefold() for item in dashboards):
            raise DashboardError(f"A dashboard named {cleaned_name!r} already exists")
        dashboard = {
            "id": str(uuid4()),
            "name": cleaned_name,
            "grid": [],
            "project_ids": [],
            "project_filter_enabled": False,
            "user_ids": [],
            "user_filter_enabled": False,
            "time_range": "all",
            "sections": {
                "total": True,
                "recent": True,
                "tasks": True,
                "projects": True,
                "timechart": True,
                "pie": True,
            },
            "pie_group": "project",
            "widget_metrics": {
                "projects": "project",
                "timechart": "project",
                "pie": "project",
            },
            "widget_order": list(_WIDGET_ORDER),
        }
        dashboards.append(dashboard)
        created.update(dashboard)
        return document

    update_json(path, update)
    return created


def delete_dashboard(data_dir: str | Path, user_id: str, dashboard_id: str) -> None:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboards = document.get("dashboards", [])
        remaining = [item for item in dashboards if item.get("id") != dashboard_id]
        if len(remaining) == len(dashboards):
            raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
        document["dashboards"] = remaining
        return document

    update_json(path, update)
    set_profile_visibility(
        data_dir,
        user_id,
        kind="dashboards",
        item_id=dashboard_id,
        hidden=False,
    )


def update_dashboard_filters(
    data_dir: str | Path,
    user_id: str,
    dashboard_id: str,
    *,
    name: str | None = None,
    project_ids: list[str],
    project_filter_enabled: bool = True,
    user_ids: list[str] | None = None,
    user_filter_enabled: bool = False,
    time_range: str,
    sections: dict[str, bool] | None = None,
    pie_group: str = "project",
    widget_metrics: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Save dashboard identity, filters, and widget settings."""
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned_name = _clean_name(name) if name is not None else None
    if time_range not in {"all", "7d", "30d"}:
        raise DashboardError("Time range must be all, 7d, or 30d")
    if pie_group not in {"project", "task"}:
        raise DashboardError("Pie group must be project or task")
    cleaned_metrics: dict[str, str] | None = None
    if widget_metrics is not None:
        cleaned_metrics = {}
        for key in ("projects", "timechart", "pie"):
            metric = widget_metrics.get(key, "disabled")
            if metric not in _WIDGET_METRICS:
                raise DashboardError(f"Unknown metric for {key} widget")
            cleaned_metrics[key] = metric
    cleaned_project_ids = list(dict.fromkeys(
        project_id
        for project_id in project_ids
        if isinstance(project_id, str) and project_id
    ))
    valid_project_ids = {
        project["id"] for project in list_projects(data_dir, user_id)
    }
    if any(project_id not in valid_project_ids for project_id in cleaned_project_ids):
        raise DashboardError("One or more selected Projects do not exist")
    cleaned_user_ids = list(dict.fromkeys(
        selected_user_id
        for selected_user_id in user_ids or []
        if isinstance(selected_user_id, str) and selected_user_id
    ))
    valid_user_ids = {user["id"] for user in list_users(data_dir)}
    if any(selected_user_id not in valid_user_ids for selected_user_id in cleaned_user_ids):
        raise DashboardError("One or more selected users do not exist")
    updated: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboard = next(
            (
                item
                for item in document.get("dashboards", [])
                if item.get("id") == dashboard_id
            ),
            None,
        )
        if dashboard is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
        if cleaned_name is not None:
            if any(
                item.get("id") != dashboard_id
                and item["name"].casefold() == cleaned_name.casefold()
                for item in document.get("dashboards", [])
            ):
                raise DashboardError(
                    f"A dashboard named {cleaned_name!r} already exists"
                )
            dashboard["name"] = cleaned_name
        dashboard["project_ids"] = cleaned_project_ids
        dashboard["project_filter_enabled"] = bool(project_filter_enabled)
        dashboard["user_ids"] = cleaned_user_ids
        dashboard["user_filter_enabled"] = bool(user_filter_enabled)
        dashboard["time_range"] = time_range
        defaults = {
            "total": True,
            "recent": True,
            "tasks": True,
            "projects": True,
            "timechart": True,
            "pie": True,
        }
        if sections is not None:
            defaults.update({
                key: bool(value)
                for key, value in sections.items()
                if key in defaults
            })
        dashboard["sections"] = defaults
        dashboard["pie_group"] = pie_group
        if cleaned_metrics is not None:
            dashboard["widget_metrics"] = cleaned_metrics
            for key, metric in cleaned_metrics.items():
                dashboard["sections"][key] = metric != "disabled"
        updated.update(dashboard)
        return document

    update_json(path, update)
    return updated


def update_dashboard_widget_order(
    data_dir: str | Path,
    user_id: str,
    dashboard_id: str,
    widget_order: list[str],
) -> list[str]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned = list(dict.fromkeys(
        widget_id for widget_id in widget_order if widget_id in _WIDGET_ORDER
    ))
    cleaned.extend(widget_id for widget_id in _WIDGET_ORDER if widget_id not in cleaned)

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboard = next(
            (item for item in document.get("dashboards", []) if item.get("id") == dashboard_id),
            None,
        )
        if dashboard is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
        dashboard["widget_order"] = cleaned
        return document

    update_json(path, update)
    return cleaned
