"""Project management routes."""

from flask import Blueprint, abort, redirect, request

from codex.services.projects import (
    ProjectError,
    ProjectNotFoundError,
    create_project,
    delete_project,
    get_project,
    rename_project,
    update_project_access,
)
from codex.services.todo_lists import TodoListError
from codex.services.workspace import get_active_user_id


projects_bp = Blueprint("projects", __name__)


@projects_bp.get("/projects/<project_id>/tasks")
def project_tasks_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(404)
    try:
        get_project(data_dir, user_id, project_id)
    except ProjectNotFoundError as error:
        abort(404, str(error))
    return redirect(f"/lists/all?project_id={project_id}")


@projects_bp.post("/projects")
def create_project_route():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "Create a user before creating a project")
    try:
        create_project(data_dir, user_id, request.form.get("name", ""))
    except ProjectError as error:
        abort(400, str(error))
    return redirect("/assets")


@projects_bp.post("/projects/<project_id>/sharing")
def update_project_sharing_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        update_project_access(
            data_dir,
            user_id,
            project_id,
            everyone=request.form.get("everyone") == "true",
            user_ids=request.form.getlist("user_ids"),
        )
    except ProjectNotFoundError as error:
        abort(404, str(error))
    except ProjectError as error:
        abort(400, str(error))
    return redirect("/assets")


@projects_bp.post("/projects/<project_id>/rename")
def rename_project_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        rename_project(
            data_dir,
            user_id,
            project_id,
            request.form.get("name", ""),
        )
    except ProjectNotFoundError as error:
        abort(404, str(error))
    except ProjectError as error:
        abort(400, str(error))
    return redirect("/assets")


@projects_bp.post("/projects/<project_id>/delete")
def delete_project_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "No active user")
    try:
        delete_project(data_dir, user_id, project_id)
    except ProjectNotFoundError as error:
        abort(404, str(error))
    except (ProjectError, TodoListError) as error:
        abort(400, str(error))
    return redirect("/assets")
