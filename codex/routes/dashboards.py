"""Dashboard routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.dashboards import (
    DashboardError,
    DashboardNotFoundError,
    create_dashboard,
    delete_dashboard,
    get_dashboard,
    list_dashboards,
    rename_dashboard,
    update_dashboard_filters,
    update_dashboard_widget_order,
)
from codex.dashboards.engine import dashboard_data
from codex.services.projects import list_known_criticality_levels, list_projects
from codex.services.todo_lists import ALL_TASKS_ID, list_lists, get_list
from codex.services.users import list_users
from codex.services.workspace import (
    get_active_user_id,
    get_profile_settings,
    set_profile_visibility,
)


dashboards_bp = Blueprint("dashboards", __name__)


def _safe_return_target(candidate: str, default: str) -> str:
    candidate = candidate.strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
    ):
        return default
    return candidate


def _safe_return_to(default: str) -> str:
    return _safe_return_target(request.form.get("return_to", ""), default)


@dashboards_bp.get("/dashboards")
def dashboards_index():
    return redirect("/assets")


@dashboards_bp.get("/assets")
def assets_index():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    visibility = get_profile_settings(data_dir, user_id)
    projects = list_projects(data_dir, user_id) if user_id else []
    users = list_users(data_dir)
    dashboards = list_dashboards(data_dir, user_id) if user_id else []
    todo_lists = list_lists(data_dir, user_id) if user_id else []
    tasks = [
        task
        for user in users
        for task in get_list(data_dir, user["id"], ALL_TASKS_ID)["tasks"]
    ]
    project_counts = {
        project["id"]: sum(task["project_id"] == project["id"] for task in tasks)
        for project in projects
    }
    return render_template(
        "assets.html",
        projects=projects,
        project_counts=project_counts,
        dashboards=dashboards,
        lists=todo_lists,
        users=users,
        visibility=visibility,
        filter_criticality_levels=list_known_criticality_levels(data_dir, user_id),
    )


@dashboards_bp.post("/dashboards")
def create_dashboard_route():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "Create a user before creating a dashboard")
    try:
        dashboard = create_dashboard(data_dir, user_id, request.form.get("name", ""))
    except Exception as error:
        abort(400, str(error))
    return redirect(f"/dashboards/{dashboard['id']}")


@dashboards_bp.post("/dashboards/<dashboard_id>/hide")
def hide_dashboard(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    set_profile_visibility(
        data_dir,
        user_id,
        kind="dashboards",
        item_id=dashboard_id,
        hidden=request.form.get("hidden", "true") == "true",
    )
    return redirect(_safe_return_to(request.referrer or "/assets"))


@dashboards_bp.post("/dashboards/<dashboard_id>/delete")
def remove_dashboard(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        delete_dashboard(data_dir, user_id, dashboard_id)
    except DashboardNotFoundError as error:
        abort(404, str(error))
    return redirect(_safe_return_to("/assets"))


@dashboards_bp.get("/dashboards/<dashboard_id>")
def dashboard_detail(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    dashboards = list_dashboards(data_dir, user_id) if user_id else []
    dashboard = next((item for item in dashboards if item["id"] == dashboard_id), None)
    if dashboard is None:
        abort(404)
    visibility = get_profile_settings(data_dir, user_id)
    data = dashboard_data(data_dir, user_id, dashboard, now=None)
    projects = list_projects(data_dir, user_id)
    users = list_users(data_dir)
    section_defaults = {
        "total": True,
        "recent": dashboard.get("sections", {}).get("recent", True) is not False,
        "tasks": dashboard.get("sections", {}).get("tasks", True) is not False,
        "projects": dashboard.get("widget_metrics", {}).get(
            "projects",
            "disabled"
            if dashboard.get("sections", {}).get("projects") is False
            else "project",
        ) != "disabled",
        "timechart": dashboard.get("widget_metrics", {}).get(
            "timechart",
            "disabled"
            if dashboard.get("sections", {}).get("timechart") is False
            else "project",
        ) != "disabled",
        "pie": dashboard.get("widget_metrics", {}).get(
            "pie",
            "disabled"
            if dashboard.get("sections", {}).get("pie") is False
            else dashboard.get("pie_group", "project"),
        ) != "disabled",
    }
    sections = section_defaults
    widget_order = list(
        dashboard.get(
            "widget_order",
            ["total", "recent", "tasks", "projects", "timechart", "pie"],
        )
    )
    if "tasks" not in widget_order:
        widget_order.insert(min(2, len(widget_order)), "tasks")
    return render_template(
        "dashboard.html",
        dashboard_id=dashboard["id"],
        dashboard_name=dashboard["name"],
        dashboard_hidden_in_nav=dashboard["id"] in visibility["hidden_dashboards"],
        dashboard=dashboard,
        dashboard_data=data,
        dashboard_sections=sections,
        projects=projects,
        users=users,
        current_user_id=user_id,
        widget_order=widget_order,
        widget_metric_labels={
            "project": "Project",
            "task": "Task Type",
            "user": "User",
            "priority": "Priority",
        },
    )


@dashboards_bp.post("/dashboards/<dashboard_id>/layout")
def update_dashboard_layout(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        update_dashboard_widget_order(
            data_dir,
            user_id,
            dashboard_id,
            request.form.getlist("widget_order"),
        )
    except DashboardNotFoundError as error:
        abort(404, str(error))
    return "", 204


@dashboards_bp.get("/dashboards/<dashboard_id>/settings")
def dashboard_settings_page(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(404)
    try:
        dashboard = get_dashboard(data_dir, user_id, dashboard_id)
    except DashboardNotFoundError as error:
        abort(404, str(error))
    visibility = get_profile_settings(data_dir, user_id)
    projects = list_projects(data_dir, user_id)
    users = list_users(data_dir)
    return render_template(
        "dashboard_settings.html",
        dashboard=dashboard,
        projects=projects,
        users=users,
        current_user_id=user_id,
        dashboard_hidden_in_nav=dashboard["id"] in visibility["hidden_dashboards"],
        return_to=_safe_return_target(
            request.args.get("return_to", ""),
            f"/dashboards/{dashboard['id']}",
        ),
    )


@dashboards_bp.post("/dashboards/<dashboard_id>/settings/save")
def save_dashboard_settings(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        update_dashboard_filters(
            data_dir,
            user_id,
            dashboard_id,
            name=request.form.get("dashboard_name", ""),
            project_ids=request.form.getlist("project_ids"),
            project_filter_enabled=True,
            user_ids=request.form.getlist("user_ids"),
            user_filter_enabled=True,
            time_range=request.form.get("time_range", "all"),
            sections={
                "recent": request.form.get("widget_recent", "enabled") != "disabled",
                "tasks": request.form.get("widget_tasks", "enabled") != "disabled",
            },
            widget_metrics={
                key: request.form.get(f"widget_{key}", "disabled")
                for key in ("projects", "timechart", "pie")
            },
        )
        set_profile_visibility(
            data_dir,
            user_id,
            kind="dashboards",
            item_id=dashboard_id,
            hidden=request.form.get("visible_in_top_bar") != "true",
        )
    except DashboardNotFoundError as error:
        abort(404, str(error))
    except DashboardError as error:
        abort(400, str(error))
    return redirect(_safe_return_to(f"/dashboards/{dashboard_id}"))


@dashboards_bp.post("/dashboards/<dashboard_id>/settings")
def update_dashboard_settings(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    setting = request.form.get("setting", "")
    try:
        if setting == "name":
            rename_dashboard(
                data_dir,
                user_id,
                dashboard_id,
                request.form.get("value", ""),
            )
        elif setting == "filters":
            update_dashboard_filters(
                data_dir,
                user_id,
                dashboard_id,
                project_ids=request.form.getlist("project_ids"),
                project_filter_enabled=request.form.get(
                    "project_filter_enabled",
                    "true",
                ) == "true",
                user_ids=request.form.getlist("user_ids"),
                user_filter_enabled=request.form.get(
                    "user_filter_enabled",
                    "false",
                ) == "true",
                time_range=request.form.get("time_range", "all"),
                sections={
                    "recent": request.form.get("widget_recent", "enabled") != "disabled",
                    "tasks": request.form.get("widget_tasks", "enabled") != "disabled",
                } if request.form.get("widget_controls") == "true" else None,
                widget_metrics={
                    key: request.form.get(f"widget_{key}", "disabled")
                    for key in ("projects", "timechart", "pie")
                } if request.form.get("widget_controls") == "true" else None,
            )
        else:
            abort(400, "Unknown dashboard setting")
    except DashboardNotFoundError as error:
        abort(404, str(error))
    except DashboardError as error:
        abort(400, str(error))
    return redirect(_safe_return_to(f"/dashboards/{dashboard_id}"))
