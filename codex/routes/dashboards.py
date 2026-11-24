"""Dashboard routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.dashboards import (
    DashboardNotFoundError,
    create_dashboard,
    delete_dashboard,
    list_dashboards,
)
from codex.services.workspace import (
    get_active_user_id,
    get_profile_settings,
    set_profile_visibility,
)


dashboards_bp = Blueprint("dashboards", __name__)


@dashboards_bp.get("/dashboards")
def dashboards_index():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    visibility = get_profile_settings(data_dir, user_id)
    dashboards = list_dashboards(data_dir, user_id) if user_id else []
    return render_template("dashboards.html", dashboards=dashboards, visibility=visibility)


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
    return redirect(request.referrer or "/dashboards")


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
    return redirect("/dashboards")


@dashboards_bp.get("/dashboards/<dashboard_id>")
def dashboard_detail(dashboard_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    dashboards = list_dashboards(data_dir, user_id) if user_id else []
    dashboard = next((item for item in dashboards if item["id"] == dashboard_id), None)
    if dashboard is None:
        abort(404)
    return render_template(
        "dashboard.html",
        dashboard_id=dashboard["id"],
        dashboard_name=dashboard["name"],
    )
