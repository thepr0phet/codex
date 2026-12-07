"""Per-user dashboard definitions."""

from datetime import date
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
_TIME_RANGES = {"all", "day", "week", "month", "7d", "30d", "custom"}


def dashboard_widgets(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """Return configured widget instances, converting older fixed-widget dashboards."""
    stored_widgets = dashboard.get("widgets")
    if isinstance(stored_widgets, list):
        widgets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in stored_widgets:
            if not isinstance(item, dict):
                continue
            widget_id = item.get("id")
            widget_type = item.get("type")
            if (
                not isinstance(widget_id, str)
                or not widget_id
                or widget_id in seen_ids
                or widget_type not in _WIDGET_ORDER
            ):
                continue
            time_range = item.get("time_range", "all")
            if time_range not in _TIME_RANGES:
                time_range = "all"
            widget = {
                "id": widget_id,
                "type": widget_type,
                "time_range": time_range,
                "name": item.get("name", "").strip()
                if isinstance(item.get("name", ""), str)
                else "",
                "custom_start_date": item.get("custom_start_date", ""),
                "custom_end_date": item.get("custom_end_date", ""),
            }
            for key in ("custom_start_date", "custom_end_date"):
                value = widget[key]
                try:
                    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                        widget[key] = ""
                except ValueError:
                    widget[key] = ""
            if (
                time_range == "custom"
                and (
                    not widget["custom_start_date"]
                    or not widget["custom_end_date"]
                    or widget["custom_start_date"] > widget["custom_end_date"]
                )
            ):
                widget["time_range"] = "all"
            if widget_type in {"projects", "timechart", "pie"}:
                metric = item.get("metric", "project")
                widget["metric"] = (
                    metric if metric in _WIDGET_METRICS - {"disabled"} else "project"
                )
            widgets.append(widget)
            seen_ids.add(widget_id)
        order = dashboard.get("widget_order", [])
        if isinstance(order, list):
            by_id = {widget["id"]: widget for widget in widgets}
            ordered = [by_id[item] for item in order if item in by_id]
            ordered.extend(widget for widget in widgets if widget["id"] not in order)
            return ordered
        return widgets

    metrics = dashboard.get("widget_metrics", {})
    sections = dashboard.get("sections", {})
    if not isinstance(metrics, dict):
        metrics = {}
    if not isinstance(sections, dict):
        sections = {}
    raw_order = dashboard.get("widget_order", _WIDGET_ORDER)
    order = [item for item in raw_order if item in _WIDGET_ORDER] if isinstance(
        raw_order, list
    ) else list(_WIDGET_ORDER)
    order.extend(widget_type for widget_type in _WIDGET_ORDER if widget_type not in order)
    time_range = dashboard.get("time_range", "all")
    if time_range not in _TIME_RANGES:
        time_range = "all"
    widgets = []
    for widget_type in order:
        if sections.get(widget_type) is False:
            continue
        widget: dict[str, Any] = {
            "id": widget_type,
            "type": widget_type,
            "time_range": time_range,
            "name": "",
            "custom_start_date": "",
            "custom_end_date": "",
        }
        if widget_type in {"projects", "timechart", "pie"}:
            default_metric = (
                dashboard.get("pie_group", "project")
                if widget_type == "pie"
                else "project"
            )
            metric = metrics.get(widget_type, default_metric)
            if metric == "disabled":
                continue
            widget["metric"] = (
                metric if metric in _WIDGET_METRICS - {"disabled"} else "project"
            )
        widgets.append(widget)
    return widgets


def _clean_widgets(widgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(widgets, list):
        raise DashboardError("Dashboard widgets must be a list")
    cleaned: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in widgets:
        if not isinstance(item, dict):
            raise DashboardError("Each dashboard widget must be an object")
        widget_id = item.get("id")
        widget_type = item.get("type")
        time_range = item.get("time_range")
        if not isinstance(widget_id, str) or not widget_id.strip() or len(widget_id) > 100:
            raise DashboardError("Each dashboard widget needs a valid ID")
        if widget_id in seen_ids:
            raise DashboardError("Dashboard widget IDs must be unique")
        if widget_type not in _WIDGET_ORDER:
            raise DashboardError("Unknown dashboard widget type")
        if time_range not in _TIME_RANGES:
            raise DashboardError("Unknown dashboard widget timeframe")
        name = item.get("name", "")
        if not isinstance(name, str) or len(name.strip()) > 120:
            raise DashboardError("Dashboard widget names must be 120 characters or fewer")
        custom_dates: dict[str, str] = {}
        for key in ("custom_start_date", "custom_end_date"):
            value = item.get(key, "")
            if not isinstance(value, str):
                raise DashboardError("Dashboard widget dates must be valid dates")
            value = value.strip()
            if value:
                try:
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError
                except ValueError as error:
                    raise DashboardError("Dashboard widget dates must use YYYY-MM-DD") from error
            custom_dates[key] = value
        if time_range == "custom":
            start_date = custom_dates["custom_start_date"]
            end_date = custom_dates["custom_end_date"]
            if not start_date or not end_date:
                raise DashboardError("Custom dashboard timeframes need a start and end date")
            if start_date > end_date:
                raise DashboardError("Custom dashboard timeframe start must not follow its end")
        widget = {
            "id": widget_id,
            "type": widget_type,
            "time_range": time_range,
            "name": name.strip(),
            **custom_dates,
        }
        if widget_type in {"projects", "timechart", "pie"}:
            metric = item.get("metric", "project")
            if metric not in _WIDGET_METRICS - {"disabled"}:
                raise DashboardError(f"Unknown metric for {widget_type} widget")
            widget["metric"] = metric
        cleaned.append(widget)
        seen_ids.add(widget_id)
    return cleaned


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
    widgets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Save dashboard identity, filters, and widget settings."""
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned_name = _clean_name(name) if name is not None else None
    if time_range not in _TIME_RANGES:
        raise DashboardError("Time range must be a supported calendar or legacy range")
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
    cleaned_widgets = _clean_widgets(widgets) if widgets is not None else None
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
        if cleaned_widgets is not None:
            dashboard["widgets"] = cleaned_widgets
            previous_order = dashboard.get("widget_order", [])
            widget_ids = {widget["id"] for widget in cleaned_widgets}
            dashboard["widget_order"] = [
                widget_id
                for widget_id in previous_order
                if widget_id in widget_ids
            ] + [
                widget["id"]
                for widget in cleaned_widgets
                if widget["id"] not in previous_order
            ]
            dashboard["sections"] = {
                widget_type: any(
                    widget["type"] == widget_type for widget in cleaned_widgets
                )
                for widget_type in _WIDGET_ORDER
            }
            dashboard["widget_metrics"] = {
                widget_type: next(
                    (
                        widget["metric"]
                        for widget in cleaned_widgets
                        if widget["type"] == widget_type
                        and "metric" in widget
                    ),
                    "disabled",
                )
                for widget_type in ("projects", "timechart", "pie")
            }
            dashboard["pie_group"] = dashboard["widget_metrics"]["pie"]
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
    cleaned: list[str] = []

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboard = next(
            (item for item in document.get("dashboards", []) if item.get("id") == dashboard_id),
            None,
        )
        if dashboard is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id!r} does not exist")
        valid_ids = {widget["id"] for widget in dashboard_widgets(dashboard)}
        cleaned.extend(dict.fromkeys(
            widget_id for widget_id in widget_order if widget_id in valid_ids
        ))
        cleaned.extend(widget["id"] for widget in dashboard_widgets(dashboard)
                       if widget["id"] not in cleaned)
        dashboard["widget_order"] = cleaned
        return document

    update_json(path, update)
    return cleaned
