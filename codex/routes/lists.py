"""To-do list routes."""

from typing import Any
from urllib.parse import urlsplit

from flask import Blueprint, abort, jsonify, redirect, render_template, request

from codex.services.completion import (
    CompletionError,
    finalize_expired_completions,
    set_task_status,
    undo_task_completion,
)
from codex.services.matcher import suggest_preset
from codex.services.presets import list_presets
from codex.services.projects import (
    ProjectError,
    ProjectNotFoundError,
    get_default_project_id,
    get_project,
    list_projects,
)
from codex.services.todo_lists import (
    ALL_TASKS_ID,
    TaskNotFoundError,
    TodoListError,
    TodoListNotFoundError,
    add_task,
    clear_blinders,
    create_list,
    delete_list,
    get_list,
    list_tasks,
    rename_list,
    update_list_document,
    update_task,
    undo_clear_blinders,
)
from codex.services.workspace import (
    get_active_user_id,
    get_blinders_settings,
    get_instance_settings,
    get_profile_settings,
    is_blinders_enabled_for_task,
    set_all_tasks_view_setting,
    set_blinders_scope_enabled,
    set_profile_visibility,
)


lists_bp = Blueprint("lists", __name__)


def _is_safe_http_link(value: str) -> bool:
    try:
        parsed_link = urlsplit(value)
    except ValueError:
        return False
    return parsed_link.scheme in {"http", "https"} and bool(parsed_link.netloc)


def _context():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    return data_dir, user_id


def _all_tasks_location(
    data_dir: str,
    user_id: str,
    project_id: str,
) -> str:
    if project_id:
        try:
            get_project(data_dir, user_id, project_id)
        except ProjectError:
            return "/lists/all"
        return f"/lists/all?project_id={project_id}"
    return "/lists/all"


def _all_tasks_return_location(
    data_dir: str,
    user_id: str,
    project_id: str,
) -> str:
    if request.form.get("return_to_blinders") == "true":
        return "/blinders"
    return _all_tasks_location(data_dir, user_id, project_id)


def _safe_return_to(default: str) -> str:
    candidate = request.form.get("return_to", "").strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
    ):
        return default
    return candidate


def _display_task(
    task: dict[str, Any],
    list_document: dict[str, Any],
    presets: list[dict[str, Any]],
    project_names: dict[str, str],
    *,
    blinders_settings: dict[str, Any] | None = None,
    filter_project_id: str = "",
    min_match_score: float | None = None,
) -> dict[str, Any]:
    mapped_preset = next(
        (preset for preset in presets if preset["id"] == task.get("preset_id")),
        None,
    )
    suggested_preset = (
        None
        if mapped_preset or task.get("preset_id")
        else (
            suggest_preset(task["task_name"], presets)
            if min_match_score is None
            else suggest_preset(task["task_name"], presets, minimum_score=min_match_score)
        )
    )
    blinders_allowed = (
        is_blinders_enabled_for_task(
            blinders_settings,
            list_id=list_document["id"],
            task_project_id=task.get("project_id", ""),
            filter_project_id=filter_project_id,
        )
        if blinders_settings is not None
        else True
    )
    return {
        **task,
        "mapped_preset": mapped_preset,
        "suggested_preset": suggested_preset,
        "mapping_active": (
            list_document.get("mapping_enabled", True)
            and task.get("mapping_enabled", True)
            and mapped_preset is not None
        ),
        "pending_completion": list_document.get(
            "pending_completions", {}
        ).get(task["id"]),
        "list_mapping_enabled": list_document.get("mapping_enabled", True),
        "status_buttons_enabled": list_document.get("status_buttons_enabled", True),
        "notes_enabled": list_document.get("notes_enabled", False),
        "link_enabled": list_document.get("link_enabled", False),
        "tags_enabled": list_document.get("tags_enabled", False),
        "attributes_enabled": list_document.get("attributes_enabled", False),
        "blinders_allowed": blinders_allowed,
        "safe_link": _is_safe_http_link(task.get("link", "")),
        "project_name": project_names.get(task.get("project_id", ""), "Default"),
    }


@lists_bp.get("/lists")
def lists_index():
    return redirect("/assets")


@lists_bp.post("/lists")
def create_list_route():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before creating a list")
    try:
        filter_field = request.form.get("filter_field", "tag")
        if filter_field == "attribute":
            filter_field = request.form.get("filter_attribute", "")
        filter_value = request.form.get("filter_value", "")
        if filter_field == "project_id":
            filter_value = request.form.get("filter_project", "")
            get_project(data_dir, user_id, filter_value)
        todo_list = create_list(
            data_dir,
            user_id,
            request.form.get("name", ""),
            filter_field=filter_field,
            filter_operator=request.form.get("filter_operator", "contains"),
            filter_value=filter_value,
        )
    except (TodoListError, ProjectError) as error:
        abort(400, str(error))
    return redirect(f"/lists/{todo_list['id']}")


def _create_task_for_list(
    data_dir: str,
    user_id: str,
    list_id: str,
    task_name: str,
    *,
    tags: str = "",
    attributes: str = "",
    project_id: str = "",
) -> None:
    todo_list = get_list(data_dir, user_id, list_id)
    presets = (
        list_presets(data_dir)
        if todo_list.get("mapping_enabled", True)
        else []
    )
    min_score = get_instance_settings(data_dir)["matcher_min_score"]
    suggested_preset = suggest_preset(task_name, presets, minimum_score=min_score)
    add_task(
        data_dir,
        user_id,
        list_id,
        task_name,
        tags=tags,
        attributes=attributes,
        project_id=project_id or None,
        preset_id=suggested_preset["id"] if suggested_preset else "",
    )


@lists_bp.post("/lists/all/tasks")
def create_task_from_all_tasks():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before adding a task")
    try:
        _create_task_for_list(
            data_dir,
            user_id,
            ALL_TASKS_ID,
            request.form.get("task_name", ""),
            tags=request.form.get("tags", ""),
            attributes=request.form.get("attributes", ""),
            project_id=request.form.get("project_id", ""),
        )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    return_project_id = request.form.get("return_project_id", "").strip()
    if return_project_id:
        try:
            get_project(data_dir, user_id, return_project_id)
        except ProjectError:
            return_project_id = ""
    if return_project_id:
        return redirect(f"/lists/all?project_id={return_project_id}")
    return redirect("/lists/all")


@lists_bp.post("/lists/<list_id>/tasks")
def create_task_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before adding a task")
    try:
        _create_task_for_list(
            data_dir,
            user_id,
            list_id,
            request.form.get("task_name", ""),
            tags=request.form.get("tags", ""),
            attributes=request.form.get("attributes", ""),
            project_id=request.form.get("project_id", ""),
        )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                request.form.get("return_project_id", "").strip(),
            )
        )
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/status")
def update_task_status_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        undo_window_seconds = get_instance_settings(data_dir)["undo_window_seconds"]
        result = set_task_status(
            data_dir,
            user_id,
            list_id,
            task_id,
            request.form.get("status", ""),
            variant_id=request.form.get("variant_id", ""),
            undo_window_seconds=undo_window_seconds,
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except (CompletionError, TodoListError) as error:
        abort(400, str(error))
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify(
            pending_action=result.get("pending_action"),
            pending_completion=result.get("pending_completion"),
            status=result["status"],
        )
    if list_id == ALL_TASKS_ID:
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                request.form.get("return_project_id", "").strip(),
            )
        )
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/blinders")
def update_task_blinders_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    blinders_settings = get_blinders_settings(data_dir)
    if not blinders_settings["enabled"]:
        abort(400, "Blinders is disabled")
    value = request.form.get("blinders", "false").strip().lower()
    if value not in {"true", "false"}:
        abort(400, "Blinders must be true or false")
    return_project_id = request.form.get("return_project_id", "").strip()
    return_to_blinders = request.form.get("return_to_blinders") == "true"
    try:
        todo_list = get_list(data_dir, user_id, list_id)
        task = next((item for item in todo_list["tasks"] if item["id"] == task_id), None)
        if task is None:
            raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
        if return_to_blinders:
            if task.get("project_id", "") in blinders_settings["disabled_project_ids"]:
                abort(400, "Blinders is disabled for this project")
        elif not is_blinders_enabled_for_task(
            blinders_settings,
            list_id=list_id,
            task_project_id=task.get("project_id", ""),
            filter_project_id=return_project_id,
        ):
            abort(400, "Blinders is disabled for this list or project")
        update_task(
            data_dir,
            user_id,
            list_id,
            task_id,
            blinders=value == "true",
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                return_project_id,
            )
        )
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/mapping")
def update_list_mapping_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    value = request.form.get("mapping_enabled", "").lower()
    if value not in {"true", "false"}:
        abort(400, "Mapping enabled must be true or false")
    mapping_enabled = value == "true"
    presets = list_presets(data_dir) if mapping_enabled else []
    min_score = get_instance_settings(data_dir)["matcher_min_score"]
    try:
        todo_list = get_list(data_dir, user_id, list_id)
        if mapping_enabled:
            for task in todo_list["tasks"]:
                if task.get("preset_id") or not task.get("mapping_enabled", True):
                    continue
                suggested_preset = suggest_preset(
                    task["task_name"], presets, minimum_score=min_score
                )
                if suggested_preset:
                    update_task(
                        data_dir,
                        user_id,
                        list_id,
                        task["id"],
                        preset_id=suggested_preset["id"],
                    )
        if list_id == ALL_TASKS_ID:
            set_all_tasks_view_setting(
                data_dir,
                user_id,
                setting="mapping_enabled",
                enabled=mapping_enabled,
            )
        else:
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {**document, "mapping_enabled": mapping_enabled},
            )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    return redirect(_safe_return_to(f"/lists/{list_id}"))


@lists_bp.post("/lists/<list_id>/settings")
def update_list_settings_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    setting = request.form.get("setting", "")
    raw_value = request.form.get("value", "").strip()
    if setting == "name":
        try:
            rename_list(data_dir, user_id, list_id, raw_value)
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
        return redirect(_safe_return_to(f"/lists/{list_id}"))
    if setting == "default_project_id":
        if list_id == ALL_TASKS_ID:
            abort(400, "A default project can only be set on a saved List")
        try:
            get_project(data_dir, user_id, raw_value)
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {
                    **document,
                    "default_project_id": raw_value,
                },
            )
        except ProjectError as error:
            abort(400, str(error))
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
        return redirect(_safe_return_to(f"/lists/{list_id}"))

    value = raw_value.lower()
    if setting == "blinders_enabled":
        if value not in {"true", "false"}:
            abort(400, "List setting must be true or false")
        return_project_id = request.form.get("return_project_id", "").strip()
        if list_id == ALL_TASKS_ID and return_project_id:
            try:
                get_project(data_dir, user_id, return_project_id)
            except ProjectError as error:
                abort(400, str(error))
            set_blinders_scope_enabled(
                data_dir,
                scope="project",
                target_id=return_project_id,
                enabled=value == "true",
            )
            return redirect(
                _safe_return_to(
                    _all_tasks_return_location(data_dir, user_id, return_project_id)
                )
            )
        if list_id != ALL_TASKS_ID:
            try:
                get_list(data_dir, user_id, list_id)
            except TodoListNotFoundError as error:
                abort(404, str(error))
        set_blinders_scope_enabled(
            data_dir,
            scope="list",
            target_id=list_id,
            enabled=value == "true",
        )
        if list_id == ALL_TASKS_ID:
            return redirect(
                _safe_return_to(_all_tasks_return_location(data_dir, user_id, ""))
            )
        return redirect(_safe_return_to(f"/lists/{list_id}"))

    if setting not in {
        "mapping_enabled",
        "status_buttons_enabled",
        "notes_enabled",
        "link_enabled",
        "tags_enabled",
        "attributes_enabled",
    }:
        abort(400, "Unknown list setting")
    if value not in {"true", "false"}:
        abort(400, "List setting must be true or false")
    try:
        if list_id == ALL_TASKS_ID:
            set_all_tasks_view_setting(
                data_dir,
                user_id,
                setting=setting,
                enabled=value == "true",
            )
        else:
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {**document, setting: value == "true"},
            )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        return redirect(
            _safe_return_to(
                _all_tasks_return_location(
                    data_dir,
                    user_id,
                    request.form.get("return_project_id", "").strip(),
                )
            )
        )
    return redirect(_safe_return_to(f"/lists/{list_id}"))


@lists_bp.post("/lists/<list_id>/filter")
def update_list_filter_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    field = request.form.get("filter_field", "").strip()
    if field == "attribute":
        field = f"attribute:{request.form.get('filter_attribute', '').strip()}"
    value = request.form.get("filter_value", "").strip()
    if field == "project_id":
        value = request.form.get("filter_project", "").strip()
        try:
            get_project(data_dir, user_id, value)
        except ProjectError as error:
            abort(400, str(error))
    filter_rule = {
        "field": field,
        "operator": request.form.get("filter_operator", "").strip().lower(),
        "value": value,
    }
    try:
        update_list_document(
            data_dir,
            user_id,
            list_id,
            lambda document: {
                **document,
                "filter": filter_rule,
                **(
                    {"default_project_id": value}
                    if field == "project_id"
                    else {}
                ),
            },
        )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    return redirect(_safe_return_to(f"/lists/{list_id}"))


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/mapping")
def update_task_mapping_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    if "mapping_enabled" in request.form:
        value = request.form.get("mapping_enabled", "").lower()
        if value not in {"true", "false"}:
            abort(400, "Mapping enabled must be true or false")
        changes = {"mapping_enabled": value == "true"}
    else:
        preset_id = request.form.get("preset_id", "").strip()
        if preset_id and not any(
            preset["id"] == preset_id for preset in list_presets(data_dir)
        ):
            abort(400, "Selected preset does not exist")
        changes = {"preset_id": preset_id}
    try:
        update_task(data_dir, user_id, list_id, task_id, **changes)
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                request.form.get("return_project_id", "").strip(),
            )
        )
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/details")
def update_task_details_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    changes: dict[str, str] = {}
    if "notes" in request.form:
        notes = request.form.get("notes", "")
        if len(notes) > 5000:
            abort(400, "Notes cannot exceed 5000 characters")
        changes["notes"] = notes
    if "link" in request.form:
        link = request.form.get("link", "").strip()
        if len(link) > 2048:
            abort(400, "Link cannot exceed 2048 characters")
        if link and not _is_safe_http_link(link):
            abort(400, "Link must use http or https")
        changes["link"] = link
    if "tags" in request.form:
        changes["tags"] = request.form.get("tags", "")
    if "attributes" in request.form:
        attributes = request.form.get("attributes", "")
        if len(attributes) > 5000:
            abort(400, "Attributes cannot exceed 5000 characters")
        changes["attributes"] = attributes
    if "project_id" in request.form:
        changes["project_id"] = request.form.get("project_id", "")
    if not changes:
        abort(400, "No task details were provided")
    try:
        update_task(data_dir, user_id, list_id, task_id, **changes)
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    if request.form.get("from_all_tasks") == "true":
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                request.form.get("return_project_id", "").strip(),
            )
        )
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/undo")
def undo_task_completion_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        undo_task_completion(data_dir, user_id, list_id, task_id)
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except (CompletionError, TodoListError) as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        return redirect(
            _all_tasks_return_location(
                data_dir,
                user_id,
                request.form.get("return_project_id", "").strip(),
            )
        )
    return redirect(f"/lists/{list_id}")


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
    return redirect(_safe_return_to(request.referrer or "/lists"))


@lists_bp.post("/lists/<list_id>/delete")
def remove_list(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    if list_id == "all":
        abort(400, "All Tasks cannot be deleted")
    try:
        delete_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    return redirect(_safe_return_to("/assets"))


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
    return redirect(_safe_return_to(request.referrer or "/lists"))


@lists_bp.post("/blinders/clear")
def clear_blinders_route():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    if not get_blinders_settings(data_dir)["enabled"]:
        abort(404, "Blinders is disabled")
    try:
        clear_blinders(data_dir, user_id)
    except TodoListError as error:
        abort(400, str(error))
    return redirect("/blinders")


@lists_bp.post("/blinders/undo")
def undo_clear_blinders_route():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    if not get_blinders_settings(data_dir)["enabled"]:
        abort(404, "Blinders is disabled")
    try:
        undo_clear_blinders(data_dir, user_id)
    except TodoListError as error:
        abort(400, str(error))
    return redirect("/blinders")


@lists_bp.get("/blinders")
def blinders_view():
    data_dir, user_id = _context()
    blinders_settings = get_blinders_settings(data_dir)
    if not blinders_settings["enabled"]:
        abort(404, "Blinders is disabled")
    finalize_expired_completions(data_dir)
    projects = list_projects(data_dir, user_id) if user_id else []
    task_document = get_list(data_dir, user_id, ALL_TASKS_ID) if user_id else {
        "tasks": [],
        "pending_completions": {},
        "blinders_undo_task_ids": [],
        "mapping_enabled": True,
        "status_buttons_enabled": True,
        "notes_enabled": False,
        "link_enabled": False,
    }
    presets = list_presets(data_dir)
    instance_settings = get_instance_settings(data_dir)
    min_score = instance_settings["matcher_min_score"]
    project_names = {project["id"]: project["name"] for project in projects}
    disabled_projects = set(blinders_settings["disabled_project_ids"])
    blinded_tasks = (
        [
            task
            for task in list_tasks(data_dir, user_id, ALL_TASKS_ID)
            if task["blinders"] and task.get("project_id", "") not in disabled_projects
        ]
        if user_id
        else []
    )
    blinded_tasks.sort(
        key=lambda task: project_names.get(
            task.get("project_id", ""), "Default"
        ).casefold()
    )
    return render_template(
        "list.html",
        is_all_tasks=True,
        is_blinders_view=True,
        blinders_instance_enabled=True,
        view_blinders_enabled=True,
        blinders_undo_available=bool(task_document["blinders_undo_task_ids"]),
        list_id=ALL_TASKS_ID,
        list_name="Blinders",
        is_project_view=False,
        tasks=[
            {
                **_display_task(
                    task,
                    task_document,
                    presets,
                    project_names,
                    min_match_score=min_score,
                ),
                "list_id": ALL_TASKS_ID,
            }
            for task in blinded_tasks
        ],
        projects=projects,
        selected_project_id="",
        tags_enabled=task_document.get("tags_enabled", False),
        attributes_enabled=task_document.get("attributes_enabled", False),
        complete_sound_enabled=instance_settings["complete_sound_enabled"],
        undo_window_seconds=instance_settings["undo_window_seconds"],
        presets=presets,
    )


def _all_tasks_view_context(
    data_dir: str,
    user_id: str | None,
    filter_project_id: str,
) -> dict[str, Any]:
    blinders_settings = get_blinders_settings(data_dir)
    instance_settings = get_instance_settings(data_dir)
    visibility = get_profile_settings(data_dir, user_id)
    projects = list_projects(data_dir, user_id) if user_id else []
    selected_project_id = filter_project_id
    selected_project = None
    if filter_project_id:
        try:
            selected_project = get_project(data_dir, user_id, filter_project_id)
        except ProjectNotFoundError as error:
            abort(404, str(error))
    elif user_id:
        selected_project_id = get_default_project_id(data_dir, user_id)
    task_document = get_list(data_dir, user_id, ALL_TASKS_ID) if user_id else {
        "id": ALL_TASKS_ID,
        "tasks": [],
        "pending_completions": {},
        "mapping_enabled": True,
        "status_buttons_enabled": True,
        "notes_enabled": False,
        "link_enabled": False,
        "tags_enabled": False,
        "attributes_enabled": False,
    }
    view_blinders_enabled = blinders_settings["enabled"] and (
        filter_project_id not in blinders_settings["disabled_project_ids"]
        if selected_project is not None
        else ALL_TASKS_ID not in blinders_settings["disabled_list_ids"]
    )
    return {
        "is_all_tasks": True,
        "blinders_instance_enabled": blinders_settings["enabled"],
        "view_blinders_enabled": view_blinders_enabled,
        "list_id": ALL_TASKS_ID,
        "list_name": selected_project["name"] if selected_project else "All Tasks",
        "is_project_view": selected_project is not None,
        "list_hidden_in_nav": visibility["hidden_all_tasks"],
        "projects": projects,
        "selected_project_id": selected_project_id,
        "mapping_enabled": task_document.get("mapping_enabled", True),
        "status_buttons_enabled": task_document.get("status_buttons_enabled", True),
        "notes_enabled": task_document.get("notes_enabled", False),
        "link_enabled": task_document.get("link_enabled", False),
        "tags_enabled": task_document.get("tags_enabled", False),
        "attributes_enabled": task_document.get("attributes_enabled", False),
        "task_document": task_document,
        "blinders_settings": blinders_settings,
        "instance_settings": instance_settings,
    }


@lists_bp.get("/lists/all/settings")
def all_tasks_settings_page():
    data_dir, user_id = _context()
    filter_project_id = request.args.get("project_id", "").strip()
    ctx = _all_tasks_view_context(data_dir, user_id, filter_project_id)
    back_url = (
        f"/lists/all?project_id={filter_project_id}"
        if ctx["is_project_view"]
        else "/lists/all"
    )
    return_to = (
        f"/lists/all/settings?project_id={filter_project_id}"
        if ctx["is_project_view"]
        else "/lists/all/settings"
    )
    return render_template(
        "list_settings.html",
        **ctx,
        back_url=back_url,
        return_to=return_to,
    )


@lists_bp.get("/lists/<list_id>/settings")
def list_settings_page(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(404)
    blinders_settings = get_blinders_settings(data_dir)
    visibility = get_profile_settings(data_dir, user_id)
    try:
        todo_list = get_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    projects = list_projects(data_dir, user_id)
    selected_project_id = todo_list.get("default_project_id") or (
        todo_list.get("filter", {}).get("value", "")
        if todo_list.get("filter", {}).get("field") == "project_id"
        else get_default_project_id(data_dir, user_id)
    )
    return render_template(
        "list_settings.html",
        is_all_tasks=False,
        is_project_view=False,
        blinders_instance_enabled=blinders_settings["enabled"],
        view_blinders_enabled=(
            blinders_settings["enabled"]
            and list_id not in blinders_settings["disabled_list_ids"]
        ),
        list_name=todo_list["name"],
        list_id=todo_list["id"],
        list_hidden_in_nav=todo_list["id"] in visibility["hidden_lists"],
        mapping_enabled=todo_list.get("mapping_enabled", True),
        status_buttons_enabled=todo_list.get("status_buttons_enabled", True),
        notes_enabled=todo_list.get("notes_enabled", False),
        link_enabled=todo_list.get("link_enabled", False),
        tags_enabled=todo_list.get("tags_enabled", False),
        attributes_enabled=todo_list.get("attributes_enabled", False),
        list_filter=todo_list.get("filter", {}),
        projects=projects,
        selected_project_id=selected_project_id,
        back_url=f"/lists/{todo_list['id']}",
        return_to=f"/lists/{todo_list['id']}/settings",
        delete_return_to="/assets",
    )


@lists_bp.get("/lists/all")
def all_tasks():
    data_dir, user_id = _context()
    finalize_expired_completions(data_dir)
    filter_project_id = request.args.get("project_id", "").strip()
    ctx = _all_tasks_view_context(data_dir, user_id, filter_project_id)
    presets = list_presets(data_dir)
    instance_settings = ctx["instance_settings"]
    min_score = instance_settings["matcher_min_score"]
    project_names = {project["id"]: project["name"] for project in ctx["projects"]}
    all_tasks = [
        {
            **_display_task(
                task,
                ctx["task_document"],
                presets,
                project_names,
                blinders_settings=ctx["blinders_settings"],
                filter_project_id=filter_project_id,
                min_match_score=min_score,
            ),
            "list_id": ALL_TASKS_ID,
        }
        for task in ctx["task_document"]["tasks"]
        if not filter_project_id or task["project_id"] == filter_project_id
    ]
    return render_template(
        "list.html",
        **ctx,
        tasks=all_tasks,
        complete_sound_enabled=instance_settings["complete_sound_enabled"],
        undo_window_seconds=instance_settings["undo_window_seconds"],
        presets=presets,
    )


@lists_bp.get("/lists/<list_id>")
def list_detail(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(404)
    finalize_expired_completions(data_dir)
    blinders_settings = get_blinders_settings(data_dir)
    visibility = get_profile_settings(data_dir, user_id)
    try:
        todo_list = get_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    presets = list_presets(data_dir)
    instance_settings = get_instance_settings(data_dir)
    min_score = instance_settings["matcher_min_score"]
    projects = list_projects(data_dir, user_id)
    project_names = {project["id"]: project["name"] for project in projects}
    selected_project_id = todo_list.get("default_project_id") or (
        todo_list.get("filter", {}).get("value", "")
        if todo_list.get("filter", {}).get("field") == "project_id"
        else get_default_project_id(data_dir, user_id)
    )
    return render_template(
        "list.html",
        is_all_tasks=False,
        blinders_instance_enabled=blinders_settings["enabled"],
        view_blinders_enabled=(
            blinders_settings["enabled"]
            and list_id not in blinders_settings["disabled_list_ids"]
        ),
        list_name=todo_list["name"],
        list_id=todo_list["id"],
        list_hidden_in_nav=todo_list["id"] in visibility["hidden_lists"],
        mapping_enabled=todo_list.get("mapping_enabled", True),
        status_buttons_enabled=todo_list.get("status_buttons_enabled", True),
        notes_enabled=todo_list.get("notes_enabled", False),
        link_enabled=todo_list.get("link_enabled", False),
        tags_enabled=todo_list.get("tags_enabled", False),
        attributes_enabled=todo_list.get("attributes_enabled", False),
        list_filter=todo_list.get("filter", {}),
        projects=projects,
        selected_project_id=selected_project_id,
        tasks=[
            _display_task(
                task,
                todo_list,
                presets,
                project_names,
                blinders_settings=blinders_settings,
                min_match_score=min_score,
            )
            for task in list_tasks(data_dir, user_id, list_id)
        ],
        complete_sound_enabled=instance_settings["complete_sound_enabled"],
        undo_window_seconds=instance_settings["undo_window_seconds"],
        presets=presets,
    )
