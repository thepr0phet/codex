"""To-do list routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.todo_lists import (
    TodoListNotFoundError,
    add_task,
    create_list,
    delete_list,
    get_list,
    list_lists,
)
from codex.services.users import list_users
from codex.services.workspace import (
    get_active_user_id,
    get_profile_settings,
    set_profile_visibility,
)


lists_bp = Blueprint("lists", __name__)


def _context():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    return data_dir, user_id


@lists_bp.get("/lists")
def lists_index():
    data_dir, user_id = _context()
    lists = list_lists(data_dir, user_id) if user_id else []
    visibility = get_profile_settings(data_dir, user_id)
    return render_template(
        "lists.html",
        lists=lists,
        visibility=visibility,
    )


@lists_bp.post("/lists")
def create_list_route():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before creating a list")
    try:
        todo_list = create_list(data_dir, user_id, request.form.get("name", ""))
    except Exception as error:
        abort(400, str(error))
    return redirect(f"/lists/{todo_list['id']}")


@lists_bp.post("/lists/<list_id>/hide")
def hide_list(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    set_profile_visibility(
        data_dir,
        user_id,
        kind="lists",
        item_id=list_id,
        hidden=request.form.get("hidden", "true") == "true",
    )
    return redirect(request.referrer or "/lists")


@lists_bp.post("/lists/<list_id>/delete")
def remove_list(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        delete_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    return redirect("/lists")


@lists_bp.post("/lists/all/hide")
def hide_all_tasks():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    from codex.services.workspace import set_all_tasks_visibility
    set_all_tasks_visibility(
        data_dir,
        user_id,
        hidden=request.form.get("hidden", "true") == "true",
    )
    return redirect(request.referrer or "/lists")


@lists_bp.get("/lists/all")
def all_tasks():
    data_dir, user_id = _context()
    lists = list_lists(data_dir, user_id) if user_id else []
    all_tasks = []
    for todo_list in lists:
        for task in todo_list["tasks"]:
            all_tasks.append({**task, "list_name": todo_list["name"], "list_id": todo_list["id"]})
    return render_template("list.html", is_all_tasks=True, list_name="All Tasks", tasks=all_tasks)


@lists_bp.get("/lists/<list_id>")
def list_detail(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(404)
    try:
        todo_list = get_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    return render_template(
        "list.html",
        is_all_tasks=False,
        list_name=todo_list["name"],
        list_id=todo_list["id"],
        tasks=todo_list["tasks"],
    )
