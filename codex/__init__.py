"""CODEX Flask application package."""

from pathlib import Path

from flask import Flask, redirect, render_template, request

from codex.access import bind_host_for_settings, deny_unapproved_request, load_access_settings
from codex.bootstrap import bootstrap_data
from codex.config import get_data_dir
from codex.routes.settings import settings_bp
from codex.routes.lists import lists_bp
from codex.routes.dashboards import dashboards_bp
from codex.routes.users import users_bp
from codex.routes.points import points_bp
from codex.routes.projects import projects_bp
from codex.services.todo_lists import list_lists
from codex.services.workspace import (
    get_active_user_id,
    get_blinders_settings,
    get_profile_settings,
)
from codex.services.dashboards import list_dashboards
from codex.services.users import list_users
from codex.storage.backup import MAX_ARCHIVE_BYTES


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATA_DIR=get_data_dir(),
        MAX_CONTENT_LENGTH=MAX_ARCHIVE_BYTES + 1024 * 1024,
    )
    if test_config is not None:
        app.config.update(test_config)
    app.config["SETUP_REQUIRED"] = bootstrap_data(Path(app.config["DATA_DIR"]))
    access_settings = load_access_settings(app.config["DATA_DIR"])
    app.config["ACCESS_MODE"] = access_settings["access_mode"]
    app.config["ALLOWED_IPS"] = access_settings["allowed_ips"]
    app.config["BIND_HOST"] = bind_host_for_settings(access_settings)
    app.register_blueprint(settings_bp)
    app.register_blueprint(lists_bp)
    app.register_blueprint(dashboards_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(points_bp)
    app.register_blueprint(projects_bp)

    @app.context_processor
    def workspace_navigation():
        data_dir = app.config["DATA_DIR"]
        user_id = get_active_user_id(data_dir, request.remote_addr)
        users = list_users(data_dir)
        visibility = get_profile_settings(data_dir, user_id)
        visible_lists = []
        if user_id:
            visible_lists = [
                todo_list
                for todo_list in list_lists(data_dir, user_id)
                if todo_list["id"] not in visibility["hidden_lists"]
            ]
        visible_dashboards = []
        if user_id:
            visible_dashboards = [
                dashboard
                for dashboard in list_dashboards(data_dir, user_id)
                if dashboard["id"] not in visibility["hidden_dashboards"]
            ]
        return {
            "visible_lists": visible_lists,
            "visible_dashboards": visible_dashboards,
            "hidden_all_tasks": visibility["hidden_all_tasks"],
            "blinders_enabled": get_blinders_settings(data_dir)["enabled"],
            "active_user_id": user_id,
            "users": users,
        }

    @app.before_request
    def enforce_access():
        request.environ["DATA_DIR"] = app.config["DATA_DIR"]
        settings = {
            "access_mode": app.config["ACCESS_MODE"],
            "allowed_ips": app.config["ALLOWED_IPS"],
        }
        denial = deny_unapproved_request(settings)
        if denial is not None:
            return denial
        return None

    @app.get("/")
    def index():
        return redirect("/assets")

    return app
