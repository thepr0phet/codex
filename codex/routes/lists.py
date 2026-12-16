"""To-do list routes."""

from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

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
    get_effective_criticality_levels,
    get_effective_task_status_levels,
    get_project,
    list_known_criticality_levels,
    list_projects,
)
from codex.services.todo_lists import (
    ALL_TASKS_ID,
    TaskNotFoundError,
    TaskUndoNotFoundError,
    TodoListError,
    TodoListNotFoundError,
    _normalize_attributes,
    _normalize_tags,
    _require_assigned_user,
    add_task,
    clear_blinders,
    create_list,
    delete_list,
    get_list,
    get_list_across_users,
    list_lists,
    list_tasks,
    list_tasks_across_users,
    rename_list,
    remove_task,
    update_list_document,
    update_task,
    undo_task_change,
    undo_clear_blinders,
)
from codex.services.task_schedules import (
    TaskScheduleError,
    create_recurring_task_schedule,
    find_recurring_schedule_owner,
    list_time_based_tasks,
    normalize_recurrence_pattern,
    parse_schedule_at,
    stop_recurring_task_schedule,
    remove_one_time_scheduled_task,
    remove_recurring_task_schedule,
    update_one_time_scheduled_task,
    update_recurring_task_schedule,
)
from codex.services.natural_schedule import parse_natural_task_schedule
from codex.services.users import list_users
from codex.services.workspace import (
    get_active_user_id,
    get_blinders_settings,
    get_instance_settings,
    get_profile_settings,
    get_scoped_feature_settings,
    is_scoped_feature_enabled_for_task,
    set_all_tasks_view_setting,
    set_all_tasks_task_users,
    set_all_tasks_visibility,
    set_profile_visibility,
    set_scoped_feature_scope_enabled,
)

_LIST_SCOPED_FEATURE_SETTINGS = {
    "blinders_enabled": "blinders",
    "task_assignment_enabled": "task_assignment",
    "task_criticality_enabled": "task_criticality",
    "task_status_enabled": "task_status",
}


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


def _list_filter_rules_from_form() -> tuple[list[dict[str, str]], str]:
    fields = request.form.getlist("filter_field")
    attributes = request.form.getlist("filter_attribute")
    operators = request.form.getlist("filter_operator")
    text_values = request.form.getlist("filter_value")
    project_values = request.form.getlist("filter_project")
    assigned_values = request.form.getlist("filter_assigned_user")
    urgency_values = request.form.getlist("filter_urgency")
    if not (
        len(fields)
        == len(attributes)
        == len(operators)
        == len(text_values)
        == len(project_values)
        == len(assigned_values)
        == len(urgency_values)
    ):
        abort(400, "Filter fields are incomplete")
    if len(fields) > 20:
        abort(400, "A list can have no more than 20 filters")

    filter_rules: list[dict[str, str]] = []
    for index, field in enumerate(fields):
        if field == "attribute":
            attribute = attributes[index].strip()
            if not attribute:
                abort(400, "Custom attribute filters need an attribute name")
            field = f"attribute:{attribute}"
        if field in {"project_id", "assigned_user_id", "urgency"}:
            value = {
                "project_id": project_values[index],
                "assigned_user_id": assigned_values[index],
                "urgency": urgency_values[index],
            }[field]
        else:
            value = text_values[index]
        filter_rules.append({
            "field": field,
            "operator": operators[index],
            "value": value.strip(),
        })

    filter_mode = request.form.get("filter_mode", "all").strip().lower()
    if filter_mode not in {"all", "any"}:
        abort(400, "Filter mode must be all or any")
    return filter_rules, filter_mode


@lists_bp.post("/lists/<list_id>/settings/save")
def save_list_settings_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    is_all_tasks = list_id == ALL_TASKS_ID
    return_project_id = request.form.get("return_project_id", "").strip()
    if return_project_id and not is_all_tasks:
        abort(400, "Only All Tasks settings can be scoped to a Project")
    if return_project_id:
        try:
            get_project(data_dir, user_id, return_project_id)
        except ProjectError as error:
            abort(400, str(error))

    task_user_scope = request.form.get("task_user_scope", "").strip()
    if task_user_scope not in {"all", "selected"}:
        abort(400, "Task user scope must be all or selected")
    task_user_ids = list(dict.fromkeys(request.form.getlist("task_user_ids")))
    valid_user_ids = {user["id"] for user in list_users(data_dir)}
    if any(selected_id not in valid_user_ids for selected_id in task_user_ids):
        abort(400, "One or more selected users do not exist")

    todo_list = None
    filter_rules: list[dict[str, str]] = []
    filter_mode = "all"
    updates: dict[str, Any] = {}
    if is_all_tasks:
        try:
            get_list(data_dir, user_id, ALL_TASKS_ID)
        except TodoListNotFoundError as error:
            abort(404, str(error))
    else:
        try:
            todo_list = get_list(data_dir, user_id, list_id)
        except TodoListNotFoundError as error:
            abort(404, str(error))

        list_name = request.form.get("list_name", "").strip()
        if not list_name or len(list_name) > 120:
            abort(400, "List name must be between 1 and 120 characters")
        if any(
            item["id"] != list_id
            and item["name"].casefold() == list_name.casefold()
            for item in list_lists(data_dir, user_id)
        ):
            abort(400, f"A list named {list_name!r} already exists")

        filter_rules, filter_mode = _list_filter_rules_from_form()
        try:
            for rule in filter_rules:
                if rule["field"] == "project_id":
                    get_project(data_dir, user_id, rule["value"])
                elif rule["field"] == "assigned_user_id":
                    _require_assigned_user(data_dir, rule["value"])
                elif rule["field"] == "urgency" and rule["value"] not in {
                    level["key"]
                    for level in list_known_criticality_levels(data_dir, user_id)
                }:
                    abort(400, "Selected criticality level is not available")

            project_filter = next(
                (
                    rule["value"]
                    for rule in filter_rules
                    if rule["field"] == "project_id"
                ),
                "",
            )
            default_project_id = request.form.get("default_project_id", "").strip()
            if default_project_id:
                get_project(data_dir, user_id, default_project_id)
                updates["default_project_id"] = default_project_id
            elif "default_project_id" in request.form:
                abort(400, "A default project is required")

            default_assignee = request.form.get("default_assigned_user_id", "").strip()
            if "default_assigned_user_id" in request.form:
                updates["default_assigned_user_id"] = _require_assigned_user(
                    data_dir, default_assignee
                )

            if "default_urgency" in request.form:
                normalized_urgency = (
                    request.form.get("default_urgency", "").strip().lower()
                )
                selected_project_id = (
                    default_project_id
                    or project_filter
                    or todo_list.get("default_project_id")
                    or get_default_project_id(data_dir, user_id)
                )
                if normalized_urgency and normalized_urgency not in {
                    level["key"]
                    for level in get_effective_criticality_levels(
                        data_dir, user_id, selected_project_id
                    )
                }:
                    abort(400, "Selected criticality level is not available for this list")
                updates["default_urgency"] = normalized_urgency
            if "default_tags" in request.form:
                updates["default_tags"] = _normalize_tags(
                    request.form.get("default_tags", "")
                )
            if "default_attributes" in request.form:
                default_attributes = request.form.get("default_attributes", "")
                if len(default_attributes) > 5000:
                    abort(400, "Default attributes cannot exceed 5000 characters")
                updates["default_attributes"] = _normalize_attributes(
                    default_attributes
                )
        except ProjectError as error:
            abort(400, str(error))
        except TodoListError as error:
            abort(400, str(error))

        updates.update({
            "name": list_name,
            "filters": filter_rules,
            "filter": filter_rules[0] if filter_rules else {},
            "filter_mode": filter_mode,
            "task_user_filter_enabled": task_user_scope == "selected",
            "task_user_ids": task_user_ids,
            **{
                setting: request.form.get(setting) == "true"
                for setting in (
                    "mapping_enabled",
                    "status_buttons_enabled",
                    "notes_enabled",
                    "link_enabled",
                    "tags_enabled",
                    "attributes_enabled",
                )
            },
        })

    if not is_all_tasks:
        try:
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {**document, **updates},
            )
            if "visibility_control" in request.form:
                set_profile_visibility(
                    data_dir,
                    user_id,
                    kind="lists",
                    item_id=list_id,
                    hidden=request.form.get("visible_in_top_bar") != "true",
                )
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
    else:
        try:
            set_all_tasks_task_users(
                data_dir,
                user_id,
                filter_enabled=task_user_scope == "selected",
                user_ids=task_user_ids,
            )
            if "visibility_control" in request.form:
                set_all_tasks_visibility(
                    data_dir,
                    user_id,
                    request.form.get("visible_in_top_bar") != "true",
                )
            for setting in (
                "mapping_enabled",
                "status_buttons_enabled",
                "notes_enabled",
                "link_enabled",
                "tags_enabled",
                "attributes_enabled",
            ):
                set_all_tasks_view_setting(
                    data_dir,
                    user_id,
                    setting=setting,
                    enabled=request.form.get(setting) == "true",
                )
        except ValueError as error:
            abort(400, str(error))

    feature_scopes = (
        ("blinders_enabled", "blinders"),
        ("task_assignment_enabled", "task_assignment"),
        ("task_criticality_enabled", "task_criticality"),
        ("task_status_enabled", "task_status"),
    )
    for setting, feature in feature_scopes:
        if setting not in request.form:
            continue
        set_scoped_feature_scope_enabled(
            data_dir,
            feature,
            scope=("project" if return_project_id else "list"),
            target_id=return_project_id or list_id,
            enabled=request.form.get(setting) == "true",
        )

    default_return = (
        f"/lists/all?project_id={return_project_id}"
        if return_project_id
        else ("/lists/all" if is_all_tasks else f"/lists/{list_id}")
    )
    return redirect(_safe_return_to(default_return))


def _task_from_shared_view(
    data_dir: str,
    user_id: str,
    list_id: str,
    task_id: str,
) -> tuple[str, dict[str, Any]]:
    view = get_list_across_users(data_dir, user_id, list_id)
    matches = [
        task for task in view["tasks"]
        if task["id"] == task_id
    ]
    if len(matches) != 1:
        raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
    task = matches[0]
    return task["_task_store_user_id"], task


def _display_task(
    task: dict[str, Any],
    list_document: dict[str, Any],
    presets: list[dict[str, Any]],
    project_names: dict[str, str],
    *,
    blinders_settings: dict[str, Any] | None = None,
    assignment_settings: dict[str, Any] | None = None,
    criticality_settings: dict[str, Any] | None = None,
    project_criticality_map: dict[str, list[dict[str, str]]] | None = None,
    task_status_settings: dict[str, Any] | None = None,
    project_task_status_map: dict[str, list[dict[str, str]]] | None = None,
    users_by_id: dict[str, str] | None = None,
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
    task_project_id = task.get("project_id", "")
    blinders_allowed = (
        is_scoped_feature_enabled_for_task(
            blinders_settings,
            list_id=list_document["id"],
            task_project_id=task_project_id,
            filter_project_id=filter_project_id,
        )
        if blinders_settings is not None
        else True
    )
    assignment_allowed = (
        is_scoped_feature_enabled_for_task(
            assignment_settings,
            list_id=list_document["id"],
            task_project_id=task_project_id,
            filter_project_id=filter_project_id,
        )
        if assignment_settings is not None
        else False
    )
    criticality_allowed = (
        is_scoped_feature_enabled_for_task(
            criticality_settings,
            list_id=list_document["id"],
            task_project_id=task_project_id,
            filter_project_id=filter_project_id,
        )
        if criticality_settings is not None
        else False
    )
    task_status_allowed = (
        is_scoped_feature_enabled_for_task(
            task_status_settings,
            list_id=list_document["id"],
            task_project_id=task_project_id,
            filter_project_id=filter_project_id,
        )
        if task_status_settings is not None
        else True
    )
    assigned_user_id = task.get("assigned_user_id", "")
    fallback_levels = (
        criticality_settings.get("levels", [])
        if criticality_settings is not None
        else []
    )
    task_levels = (project_criticality_map or {}).get(
        task_project_id,
        task.get("_task_criticality_levels", fallback_levels),
    )
    matched_level = next(
        (level for level in task_levels if level["key"] == task.get("urgency", "")),
        None,
    )
    fallback_status_levels = (
        task_status_settings.get("levels", [])
        if task_status_settings is not None
        else []
    )
    task_status_levels = list(
        (project_task_status_map or {}).get(
            task_project_id,
            task.get("_task_status_levels", fallback_status_levels),
        )
    )
    matched_status = next(
        (level for level in task_status_levels if level["key"] == task.get("status")),
        None,
    )
    if matched_status is None:
        matched_status = {
            "key": task.get("status", "na"),
            "label": f"Legacy: {task.get('status', 'na')}",
            "color": "neutral",
        }
        task_status_levels.append(matched_status)
    return {
        **task,
        "mapped_preset": mapped_preset,
        "suggested_preset": suggested_preset,
        "mapping_active": (
            list_document.get("mapping_enabled", True)
            and task.get("mapping_enabled", True)
            and mapped_preset is not None
        ),
        "pending_completion": task.get(
            "pending_completion",
            list_document.get("pending_completions", {}).get(task["id"]),
        ),
        "list_mapping_enabled": list_document.get("mapping_enabled", True),
        "status_buttons_enabled": list_document.get("status_buttons_enabled", True),
        "notes_enabled": list_document.get("notes_enabled", False),
        "link_enabled": list_document.get("link_enabled", False),
        "tags_enabled": list_document.get("tags_enabled", False),
        "attributes_enabled": list_document.get("attributes_enabled", False),
        "blinders_allowed": blinders_allowed,
        "assignment_allowed": assignment_allowed,
        "criticality_allowed": criticality_allowed,
        "task_status_allowed": task_status_allowed,
        "task_status_levels": task_status_levels,
        "task_status_label": matched_status["label"],
        "task_status_color": matched_status["color"],
        "assigned_user_id": assigned_user_id,
        "assigned_user_name": (
            (users_by_id or {}).get(assigned_user_id, "Unassigned")
            if assigned_user_id
            else "Unassigned"
        ),
        "task_store_user_name": (users_by_id or {}).get(
            task.get("_task_store_user_id", task.get("owner_user_id", "")),
            "",
        ),
        "criticality_levels": task_levels,
        "criticality_color": matched_level["color"] if matched_level else "neutral",
        "criticality_is_legacy": matched_level is None,
        "safe_link": _is_safe_http_link(task.get("link", "")),
        "project_name": project_names.get(
            task_project_id,
            task.get("_task_project_name", "Default"),
        ),
    }


@lists_bp.get("/lists")
def lists_index():
    return redirect("/assets")


def _parsed_filter_payload() -> tuple[str, str, str]:
    filter_field = request.form.get("filter_field", "tag").strip()
    if filter_field == "attribute":
        filter_field = request.form.get("filter_attribute", "").strip()
    filter_value = request.form.get("filter_value", "").strip()
    if filter_field == "project_id":
        filter_value = request.form.get("filter_project", "").strip()
    elif filter_field == "assigned_user_id":
        filter_value = (
            request.form.get("filter_assigned_user", "").strip() or filter_value
        )
    elif filter_field == "urgency":
        filter_value = (
            request.form.get("filter_urgency", "").strip() or filter_value
        )
    return (
        filter_field,
        request.form.get("filter_operator", "contains").strip().lower(),
        filter_value,
    )


@lists_bp.post("/lists")
def create_list_route():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before creating a list")
    try:
        filter_field, filter_operator, filter_value = _parsed_filter_payload()
        if filter_field == "project_id":
            get_project(data_dir, user_id, filter_value)
        todo_list = create_list(
            data_dir,
            user_id,
            request.form.get("name", ""),
            filter_field=filter_field,
            filter_operator=filter_operator,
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
    tags: str | None = None,
    attributes: str | None = None,
    project_id: str = "",
    assigned_user_id: str | None = None,
    urgency: str | None = None,
    schedule_action: str = "",
    schedule_at: str = "",
    recurrence_kind: str = "interval",
    interval_days: str = "1",
    weekdays: list[str] | None = None,
    day_of_month: str = "1",
) -> tuple[str, str | None]:
    natural_schedule = parse_natural_task_schedule(task_name)
    if natural_schedule:
        task_name = natural_schedule["task_name"]
        if not schedule_action:
            schedule_action = natural_schedule["schedule_action"]
            schedule_at = natural_schedule["schedule_at"]
            recurrence_kind = natural_schedule.get("recurrence_kind", recurrence_kind)
            interval_days = str(
                natural_schedule.get("interval_days", interval_days)
            )
            weekdays = [
                str(day) for day in natural_schedule.get("weekdays", weekdays or [])
            ]
            day_of_month = str(
                natural_schedule.get("day_of_month", day_of_month)
            )
        elif not schedule_at:
            schedule_at = natural_schedule["schedule_at"]
    todo_list = get_list(data_dir, user_id, list_id)
    presets = (
        list_presets(data_dir)
        if todo_list.get("mapping_enabled", True)
        else []
    )
    min_score = get_instance_settings(data_dir)["matcher_min_score"]
    suggested_preset = suggest_preset(task_name, presets, minimum_score=min_score)
    task_project_id = project_id or None
    if suggested_preset:
        task_project_id = suggested_preset.get("project_id") or get_default_project_id(
            data_dir, user_id
        )
    task_options = {
        "urgency": urgency,
        "tags": tags,
        "attributes": attributes,
        "project_id": task_project_id,
        "assigned_user_id": assigned_user_id,
        "preset_id": suggested_preset["id"] if suggested_preset else "",
    }
    if not schedule_action:
        undo_action_id = str(uuid4())
        add_task(
            data_dir,
            user_id,
            list_id,
            task_name,
            undo_action_id=undo_action_id,
            **task_options,
        )
        return "", undo_action_id
    if schedule_action == "once" and not schedule_at:
        undo_action_id = str(uuid4())
        add_task(
            data_dir,
            user_id,
            list_id,
            task_name,
            undo_action_id=undo_action_id,
            **task_options,
        )
        return "", undo_action_id
    scheduled_at = parse_schedule_at(schedule_at)
    if schedule_action == "once":
        undo_action_id = str(uuid4())
        add_task(
            data_dir,
            user_id,
            list_id,
            task_name,
            available_at=scheduled_at,
            undo_action_id=undo_action_id,
            **task_options,
        )
        return "once", undo_action_id
    if schedule_action != "recurring":
        raise TaskScheduleError("Choose whether this task should appear once or repeat")
    pattern = normalize_recurrence_pattern(
        recurrence_kind,
        start_at=scheduled_at,
        interval_days=interval_days,
        weekdays=weekdays,
        day_of_month=day_of_month,
    )
    create_recurring_task_schedule(
        data_dir,
        user_id,
        list_id,
        task_name,
        start_at=scheduled_at,
        pattern=pattern,
        **task_options,
    )
    return "recurring", None


def _natural_schedule_preview(match: dict[str, Any]) -> str:
    scheduled = datetime.strptime(match["schedule_at"], "%Y-%m-%dT%H:%M")
    scheduled_label = scheduled.strftime("%A, %b %d at %I:%M %p").replace(" 0", " ")
    if match["schedule_action"] == "once":
        detail = f"Will appear {scheduled_label}."
    else:
        kind = match["recurrence_kind"]
        if kind == "interval":
            days = match["interval_days"]
            cadence = "Every day" if days == 1 else f"Every {days} days"
        elif kind == "daily":
            cadence = "Every day"
        elif kind == "weekly":
            labels = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
            weekdays = match["weekdays"]
            cadence = "Every " + ", ".join(labels[day] for day in weekdays)
        else:
            cadence = f"Monthly on day {match['day_of_month']}"
        detail = f"{cadence}; first task {scheduled_label}."
    return (
        f"{detail} Matched date/time text will be removed from the task title. "
        f"Task title: {match['task_name']}"
    )


@lists_bp.post("/lists/schedule-preview")
def preview_task_schedule():
    payload = request.get_json(silent=True)
    task_name = payload.get("task_name", "") if isinstance(payload, dict) else ""
    if not isinstance(task_name, str) or len(task_name) > 200:
        abort(400, "Enter a task name up to 200 characters")
    match = parse_natural_task_schedule(task_name)
    if match is None:
        return jsonify({"matched": False})
    return jsonify({"matched": True, "message": _natural_schedule_preview(match)})


def _task_action_redirect(
    location: str,
    schedule_action: str,
    undo_action_id: str | None,
) -> str:
    query: list[str] = []
    if schedule_action in {"once", "recurring"}:
        query.append(f"scheduled={schedule_action}")
    if undo_action_id:
        query.extend(
            [
                "task_action=created",
                f"task_undo={undo_action_id}",
            ]
        )
    if not query:
        return location
    separator = "&" if "?" in location else "?"
    return f"{location}{separator}{'&'.join(query)}"


def _task_undo_redirect(location: str, action_id: str, action: str) -> str:
    separator = "&" if "?" in location else "?"
    return f"{location}{separator}task_action={action}&task_undo={action_id}"


def _render_time_based_tasks(error: str | None = None, status: int = 200):
    data_dir, user_id = _context()
    success_messages = {
        "one-time-added": "One-time task scheduled.",
        "one-time-updated": "Scheduled task updated.",
        "one-time-deleted": "Scheduled task removed.",
        "recurring-added": "Recurring task schedule added.",
        "recurring-updated": "Recurring task schedule updated.",
        "recurring-deleted": (
            "Recurring schedule removed. Previously generated tasks were kept."
        ),
    }
    schedule_data = (
        list_time_based_tasks(data_dir, user_id)
        if user_id is not None
        else {
            "scheduled_tasks": [],
            "generated_tasks": [],
            "recurring_schedules": [],
        }
    )
    scheduled_tasks = [
        {
            **task,
            "schedule_label": datetime.fromtimestamp(task["available_at"]).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "schedule_input": datetime.fromtimestamp(task["available_at"]).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "is_upcoming": task["available_at"] > datetime.now().timestamp(),
        }
        for task in schedule_data["scheduled_tasks"]
    ]
    active_schedule_ids = {
        schedule["id"]
        for schedule in schedule_data["recurring_schedules"]
        if schedule["active"]
    }
    generated_tasks = [
        {
            **task,
            "recurring_schedule_active": (
                task["recurring_schedule_id"] in active_schedule_ids
            ),
            "scheduled_at_label": (
                datetime.fromtimestamp(task["available_at"]).strftime("%Y-%m-%d %H:%M")
                if "available_at" in task
                else "Scheduled time unavailable"
            ),
        }
        for task in schedule_data["generated_tasks"]
    ]
    recurring_schedules = [
        {
            **schedule,
            "next_run_label": datetime.fromtimestamp(schedule["next_run_at"]).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "next_run_input": datetime.fromtimestamp(schedule["next_run_at"]).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "pattern_description": _recurrence_description(schedule["pattern"]),
        }
        for schedule in schedule_data["recurring_schedules"]
    ]
    return render_template(
        "time_based_tasks.html",
        active_user_id=user_id,
        projects=list_projects(data_dir, user_id) if user_id else [],
        default_project_id=get_default_project_id(data_dir, user_id) if user_id else "",
        scheduled_tasks=scheduled_tasks,
        generated_tasks=generated_tasks,
        recurring_schedules=recurring_schedules,
        error=error,
        success=success_messages.get(request.args.get("success")),
    ), status


def _recurrence_description(pattern: dict[str, Any]) -> str:
    kind = pattern["kind"]
    if kind == "interval":
        return f"Every {pattern['interval_days']} day(s) at {pattern['time']}"
    if kind == "daily":
        return f"Every day at {pattern['time']}"
    if kind == "weekly":
        day_names = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        selected = ", ".join(day_names[day] for day in pattern["weekdays"])
        return f"Weekly on {selected} at {pattern['time']}"
    return f"Monthly on day {pattern['day_of_month']} at {pattern['time']}"


@lists_bp.get("/time-based-tasks")
def time_based_tasks_page():
    return _render_time_based_tasks()


@lists_bp.post("/time-based-tasks/add")
def add_time_based_task():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before adding a time-based task")
    try:
        action = request.form.get("schedule_action", "")
        if action not in {"once", "recurring"}:
            raise TaskScheduleError("Choose whether the task should occur once or repeat")
        _create_task_for_list(
            data_dir,
            user_id,
            ALL_TASKS_ID,
            request.form.get("task_name", ""),
            project_id=request.form.get("project_id", ""),
            schedule_action=action,
            schedule_at=request.form.get("schedule_at", ""),
            recurrence_kind=request.form.get("recurrence_kind", "interval"),
            interval_days=request.form.get("interval_days", "1"),
            weekdays=request.form.getlist("weekdays"),
            day_of_month=request.form.get("day_of_month", "1"),
        )
    except (TodoListError, TaskScheduleError) as error:
        return _render_time_based_tasks(str(error), 400)
    return redirect(
        "/time-based-tasks?success="
        + ("recurring-added" if action == "recurring" else "one-time-added")
    )


@lists_bp.post("/time-based-tasks/one-time/<task_id>/edit")
def edit_one_time_task(task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        update_one_time_scheduled_task(
            data_dir,
            user_id,
            task_id,
            task_name=request.form.get("task_name", ""),
            available_at=parse_schedule_at(request.form.get("schedule_at", "")),
        )
    except (TaskNotFoundError, TodoListError, TaskScheduleError) as error:
        return _render_time_based_tasks(str(error), 400)
    return redirect("/time-based-tasks?success=one-time-updated")


@lists_bp.post("/time-based-tasks/one-time/<task_id>/delete")
def delete_one_time_task(task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        remove_one_time_scheduled_task(data_dir, user_id, task_id)
    except (TaskNotFoundError, TodoListError, TaskScheduleError) as error:
        return _render_time_based_tasks(str(error), 400)
    return redirect("/time-based-tasks?success=one-time-deleted")


@lists_bp.post("/time-based-tasks/recurring/<schedule_id>/edit")
def edit_recurring_task(schedule_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        next_run_at = parse_schedule_at(request.form.get("next_run_at", ""))
        pattern = normalize_recurrence_pattern(
            request.form.get("recurrence_kind", ""),
            start_at=next_run_at,
            interval_days=request.form.get("interval_days", "1"),
            weekdays=request.form.getlist("weekdays"),
            day_of_month=request.form.get("day_of_month", "1"),
        )
        update_recurring_task_schedule(
            data_dir,
            user_id,
            schedule_id,
            task_name=request.form.get("task_name", ""),
            next_run_at=next_run_at,
            pattern=pattern,
        )
    except (TodoListError, TaskScheduleError) as error:
        return _render_time_based_tasks(str(error), 400)
    return redirect("/time-based-tasks?success=recurring-updated")


@lists_bp.post("/time-based-tasks/recurring/<schedule_id>/delete")
def delete_recurring_task(schedule_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        remove_recurring_task_schedule(data_dir, user_id, schedule_id)
    except (TodoListError, TaskScheduleError) as error:
        return _render_time_based_tasks(str(error), 400)
    return redirect("/time-based-tasks?success=recurring-deleted")


@lists_bp.post("/lists/all/tasks")
def create_task_from_all_tasks():
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before adding a task")
    try:
        scheduled_action, undo_action_id = _create_task_for_list(
            data_dir,
            user_id,
            ALL_TASKS_ID,
            request.form.get("task_name", ""),
            tags=request.form.get("tags"),
            attributes=request.form.get("attributes"),
            project_id=request.form.get("project_id", ""),
            assigned_user_id=(
                request.form["assigned_user_id"]
                if "assigned_user_id" in request.form
                else None
            ),
            urgency=request.form.get("urgency") or None,
            schedule_action=request.form.get("schedule_action", ""),
            schedule_at=request.form.get("schedule_at", ""),
            recurrence_kind=request.form.get("recurrence_kind", "interval"),
            interval_days=request.form.get("interval_days", "1"),
            weekdays=request.form.getlist("weekdays"),
            day_of_month=request.form.get("day_of_month", "1"),
        )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except (TodoListError, TaskScheduleError) as error:
        abort(400, str(error))
    return_project_id = request.form.get("return_project_id", "").strip()
    if return_project_id:
        try:
            get_project(data_dir, user_id, return_project_id)
        except ProjectError:
            return_project_id = ""
    location = (
        f"/lists/all?project_id={return_project_id}"
        if return_project_id
        else "/lists/all"
    )
    return redirect(
        _task_action_redirect(location, scheduled_action, undo_action_id)
    )


@lists_bp.post("/lists/<list_id>/tasks")
def create_task_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "Create a user before adding a task")
    try:
        scheduled_action, undo_action_id = _create_task_for_list(
            data_dir,
            user_id,
            list_id,
            request.form.get("task_name", ""),
            tags=request.form.get("tags"),
            attributes=request.form.get("attributes"),
            project_id=request.form.get("project_id", ""),
            assigned_user_id=(
                request.form["assigned_user_id"]
                if "assigned_user_id" in request.form
                else None
            ),
            urgency=request.form.get("urgency") or None,
            schedule_action=request.form.get("schedule_action", ""),
            schedule_at=request.form.get("schedule_at", ""),
            recurrence_kind=request.form.get("recurrence_kind", "interval"),
            interval_days=request.form.get("interval_days", "1"),
            weekdays=request.form.getlist("weekdays"),
            day_of_month=request.form.get("day_of_month", "1"),
        )
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except (TodoListError, TaskScheduleError) as error:
        abort(400, str(error))
    if list_id == ALL_TASKS_ID:
        location = _all_tasks_return_location(
            data_dir,
            user_id,
            request.form.get("return_project_id", "").strip(),
        )
    else:
        location = f"/lists/{list_id}"
    return redirect(
        _task_action_redirect(location, scheduled_action, undo_action_id)
    )


@lists_bp.post("/lists/<list_id>/schedules/<schedule_id>/stop")
def stop_recurring_schedule_route(list_id: str, schedule_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        task_owner_id = find_recurring_schedule_owner(data_dir, schedule_id)
        stop_recurring_task_schedule(
            data_dir,
            task_owner_id,
            schedule_id,
        )
    except TaskScheduleError as error:
        abort(404, str(error))
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    return_project_id = request.form.get("return_project_id", "").strip()
    if list_id == ALL_TASKS_ID:
        return redirect(_all_tasks_return_location(data_dir, user_id, return_project_id))
    return redirect(f"/lists/{list_id}")


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/status")
def update_task_status_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        task_owner_id, task = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        status_settings = get_instance_settings(data_dir)["task_status"]
        if not is_scoped_feature_enabled_for_task(
            status_settings,
            list_id=list_id,
            task_project_id=task.get("project_id", ""),
            filter_project_id=request.form.get("return_project_id", "").strip(),
        ):
            abort(400, "Task Status is disabled for this list or Project")
        requested_status = (
            request.form.get("status_button") or request.form.get("status", "")
        ).strip().lower()
        if requested_status not in {"completed", "rejected"}:
            undo_action_id = (
                str(uuid4()) if requested_status != task.get("status") else None
            )
            result = update_task(
                data_dir,
                task_owner_id,
                ALL_TASKS_ID,
                task_id,
                undo_action_id=undo_action_id,
                actor_user_id=user_id,
                status=requested_status,
            )
            result["pending_completion"] = None
            result["pending_action"] = None
            result["task_undo_action_id"] = undo_action_id
        else:
            undo_window_seconds = get_instance_settings(data_dir)["undo_window_seconds"]
            result = set_task_status(
                data_dir,
                user_id,
                ALL_TASKS_ID,
                task_id,
                requested_status,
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
            task_undo_action_id=result.get("task_undo_action_id"),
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


def _update_task_scoped_feature(
    list_id: str,
    task_id: str,
    *,
    feature: str,
    disabled_label: str,
    changes: dict[str, Any],
):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    feature_settings = get_scoped_feature_settings(data_dir, feature)
    if not feature_settings["enabled"]:
        abort(400, f"{disabled_label} is disabled")
    return_project_id = request.form.get("return_project_id", "").strip()
    return_to_blinders = request.form.get("return_to_blinders") == "true"
    undo_action_id = str(uuid4())
    try:
        task_owner_id, task = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        if return_to_blinders:
            if task.get("project_id", "") in feature_settings["disabled_project_ids"]:
                abort(400, f"{disabled_label} is disabled for this project")
        elif not is_scoped_feature_enabled_for_task(
            feature_settings,
            list_id=list_id,
            task_project_id=task.get("project_id", ""),
            filter_project_id=return_project_id,
        ):
            abort(400, f"{disabled_label} is disabled for this list or project")
        update_task(
            data_dir,
            task_owner_id,
            ALL_TASKS_ID,
            task_id,
            undo_action_id=undo_action_id,
            actor_user_id=user_id,
            **changes,
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    location = (
        _all_tasks_return_location(data_dir, user_id, return_project_id)
        if list_id == ALL_TASKS_ID
        else f"/lists/{list_id}"
    )
    if return_to_blinders:
        location = "/blinders"
    return redirect(_task_undo_redirect(location, undo_action_id, "edited"))


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/blinders")
def update_task_blinders_route(list_id: str, task_id: str):
    value = request.form.get("blinders", "false").strip().lower()
    if value not in {"true", "false"}:
        abort(400, "Blinders must be true or false")
    return _update_task_scoped_feature(
        list_id,
        task_id,
        feature="blinders",
        disabled_label="Blinders",
        changes={"blinders": value == "true"},
    )


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/assignment")
def update_task_assignment_route(list_id: str, task_id: str):
    return _update_task_scoped_feature(
        list_id,
        task_id,
        feature="task_assignment",
        disabled_label="User assignment",
        changes={"assigned_user_id": request.form.get("assigned_user_id", "")},
    )


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/criticality")
def update_task_criticality_route(list_id: str, task_id: str):
    return _update_task_scoped_feature(
        list_id,
        task_id,
        feature="task_criticality",
        disabled_label="Task criticality",
        changes={"urgency": request.form.get("urgency", "")},
    )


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
        todo_list = get_list_across_users(data_dir, user_id, list_id)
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
                        task["_task_store_user_id"],
                        ALL_TASKS_ID,
                        task["id"],
                        actor_user_id=user_id,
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
    if setting == "task_users":
        scope = request.form.get("task_user_scope", "selected")
        if scope not in {"all", "selected"}:
            abort(400, "Task user scope must be all or selected")
        task_user_ids = request.form.getlist("task_user_ids")
        valid_user_ids = {user["id"] for user in list_users(data_dir)}
        if any(user_id_value not in valid_user_ids for user_id_value in task_user_ids):
            abort(400, "One or more selected users do not exist")
        cleaned_user_ids = list(dict.fromkeys(task_user_ids))
        try:
            if list_id == ALL_TASKS_ID:
                set_all_tasks_task_users(
                    data_dir,
                    user_id,
                    filter_enabled=scope == "selected",
                    user_ids=cleaned_user_ids,
                )
            else:
                get_list(data_dir, user_id, list_id)
                update_list_document(
                    data_dir,
                    user_id,
                    list_id,
                    lambda document: {
                        **document,
                        "task_user_filter_enabled": scope == "selected",
                        "task_user_ids": cleaned_user_ids,
                    },
                )
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except ValueError as error:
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
            allowed_keys = {
                level["key"]
                for level in get_effective_criticality_levels(
                    data_dir, user_id, raw_value
                )
            }
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {
                    **document,
                    "default_project_id": raw_value,
                    **(
                        {"default_urgency": ""}
                        if document.get("default_urgency", "") not in allowed_keys
                        else {}
                    ),
                },
            )
        except ProjectError as error:
            abort(400, str(error))
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
        return redirect(_safe_return_to(f"/lists/{list_id}"))
    if setting == "default_assigned_user_id":
        if list_id == ALL_TASKS_ID:
            abort(400, "A default assignee can only be set on a saved List")
        try:
            cleaned_assignee = _require_assigned_user(data_dir, raw_value)
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {
                    **document,
                    "default_assigned_user_id": cleaned_assignee,
                },
            )
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
        return redirect(_safe_return_to(f"/lists/{list_id}"))
    if setting == "default_urgency":
        if list_id == ALL_TASKS_ID:
            abort(400, "A default criticality can only be set on a saved List")
        try:
            todo_list = get_list(data_dir, user_id, list_id)
            normalized_level = raw_value.lower()
            if normalized_level:
                list_project_id = todo_list.get("default_project_id") or (
                    todo_list.get("filter", {}).get("value", "")
                    if todo_list.get("filter", {}).get("field") == "project_id"
                    else get_default_project_id(data_dir, user_id)
                )
                allowed_keys = {
                    level["key"]
                    for level in get_effective_criticality_levels(
                        data_dir, user_id, list_project_id
                    )
                }
                if normalized_level not in allowed_keys:
                    abort(400, "Selected criticality level is not available for this list")
            update_list_document(
                data_dir,
                user_id,
                list_id,
                lambda document: {
                    **document,
                    "default_urgency": normalized_level,
                },
            )
        except TodoListNotFoundError as error:
            abort(404, str(error))
        except TodoListError as error:
            abort(400, str(error))
        return redirect(_safe_return_to(f"/lists/{list_id}"))

    value = raw_value.lower()
    if setting in _LIST_SCOPED_FEATURE_SETTINGS:
        if value not in {"true", "false"}:
            abort(400, "List setting must be true or false")
        feature = _LIST_SCOPED_FEATURE_SETTINGS[setting]
        return_project_id = request.form.get("return_project_id", "").strip()
        if list_id == ALL_TASKS_ID and return_project_id:
            try:
                get_project(data_dir, user_id, return_project_id)
            except ProjectError as error:
                abort(400, str(error))
            set_scoped_feature_scope_enabled(
                data_dir,
                feature,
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
        set_scoped_feature_scope_enabled(
            data_dir,
            feature,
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
    action = request.form.get("filter_action", "save").strip().lower()
    filter_rule = None
    filter_index = None
    if action == "mode":
        filter_mode = request.form.get("filter_mode", "").strip().lower()
        if filter_mode not in {"all", "any"}:
            abort(400, "Filter mode must be all or any")
    elif action == "remove":
        try:
            filter_index = int(request.form.get("filter_index", ""))
        except ValueError:
            abort(400, "Filter index must be an integer")
    elif action in {"add", "save"}:
        field, operator, value = _parsed_filter_payload()
        if field == "project_id":
            try:
                get_project(data_dir, user_id, value)
            except ProjectError as error:
                abort(400, str(error))
        elif field == "assigned_user_id":
            try:
                _require_assigned_user(data_dir, value)
            except TodoListError as error:
                abort(400, str(error))
        filter_rule = {"field": field, "operator": operator, "value": value}
        if action == "save":
            try:
                filter_index = int(request.form.get("filter_index", "0"))
            except ValueError:
                abort(400, "Filter index must be an integer")
    else:
        abort(400, "Unknown filter action")

    try:
        def update_filters(document: dict[str, Any]) -> dict[str, Any]:
            filters = list(document.get("filters", []))
            if action == "mode":
                document["filter_mode"] = filter_mode
            elif action == "remove":
                if filter_index is None or not 0 <= filter_index < len(filters):
                    raise TodoListError("No filter exists at that position")
                filters.pop(filter_index)
            elif action == "add":
                if len(filters) >= 20:
                    raise TodoListError("A list cannot have more than 20 filters")
                filters.append(filter_rule)
            else:
                if filter_index is None or filter_index < 0:
                    raise TodoListError("Filter index must not be negative")
                if filter_index == len(filters):
                    filters.append(filter_rule)
                elif filter_index < len(filters):
                    filters[filter_index] = filter_rule
                else:
                    raise TodoListError("No filter exists at that position")

            document["filters"] = filters
            document["filter"] = filters[0] if filters else {}
            if action in {"add", "save"}:
                if field == "project_id":
                    document["default_project_id"] = value
                elif field == "assigned_user_id":
                    document["default_assigned_user_id"] = value
                elif field == "urgency":
                    document["default_urgency"] = value.lower()
            return document

        update_list_document(data_dir, user_id, list_id, update_filters)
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
    undo_action_id = str(uuid4())
    try:
        task_owner_id, _ = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        update_task(
            data_dir,
            task_owner_id,
            ALL_TASKS_ID,
            task_id,
            undo_action_id=undo_action_id,
            actor_user_id=user_id,
            **changes,
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    location = (
        _all_tasks_return_location(
            data_dir,
            user_id,
            request.form.get("return_project_id", "").strip(),
        )
        if list_id == ALL_TASKS_ID
        else f"/lists/{list_id}"
    )
    if request.form.get("return_to_blinders") == "true":
        location = "/blinders"
    return redirect(_task_undo_redirect(location, undo_action_id, "edited"))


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
    undo_action_id = str(uuid4())
    try:
        task_owner_id, _ = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        update_task(
            data_dir,
            task_owner_id,
            ALL_TASKS_ID,
            task_id,
            undo_action_id=undo_action_id,
            actor_user_id=user_id,
            **changes,
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    location = (
        _all_tasks_return_location(
            data_dir,
            user_id,
            request.form.get("return_project_id", "").strip(),
        )
        if request.form.get("from_all_tasks") == "true"
        else f"/lists/{list_id}"
    )
    if request.form.get("return_to_blinders") == "true":
        location = "/blinders"
    return redirect(_task_undo_redirect(location, undo_action_id, "edited"))


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/delete")
def delete_task_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    undo_action_id = str(uuid4())
    return_project_id = request.form.get("return_project_id", "").strip()
    try:
        task_owner_id, _ = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        remove_task(
            data_dir,
            task_owner_id,
            ALL_TASKS_ID,
            task_id,
            undo_action_id=undo_action_id,
            actor_user_id=user_id,
        )
    except (TodoListNotFoundError, TaskNotFoundError) as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))
    location = (
        _all_tasks_return_location(data_dir, user_id, return_project_id)
        if list_id == ALL_TASKS_ID
        else f"/lists/{list_id}"
    )
    if request.form.get("return_to_blinders") == "true":
        location = "/blinders"
    return redirect(_task_undo_redirect(location, undo_action_id, "deleted"))


@lists_bp.post("/lists/<list_id>/tasks/undo")
def undo_task_change_route(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    action_id = request.form.get("undo_action_id", "")
    try:
        get_list_across_users(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    except TodoListError as error:
        abort(400, str(error))

    candidate_user_ids = [profile["id"] for profile in list_users(data_dir)]
    undo_result = None
    for task_owner_id in candidate_user_ids:
        try:
            undo_result = undo_task_change(data_dir, task_owner_id, action_id)
            break
        except TaskUndoNotFoundError:
            continue
        except TodoListError as error:
            abort(400, str(error))
    if undo_result is None:
        abort(404, "No matching task change is available to undo")

    return_project_id = request.form.get("return_project_id", "").strip()
    location = (
        _all_tasks_return_location(data_dir, user_id, return_project_id)
        if list_id == ALL_TASKS_ID
        else f"/lists/{list_id}"
    )
    if request.form.get("return_to_blinders") == "true":
        location = "/blinders"
    return redirect(location)


@lists_bp.post("/lists/<list_id>/tasks/<task_id>/undo")
def undo_task_completion_route(list_id: str, task_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(400, "No active user")
    try:
        task_owner_id, _ = _task_from_shared_view(
            data_dir,
            user_id,
            list_id,
            task_id,
        )
        undo_task_completion(
            data_dir,
            task_owner_id,
            ALL_TASKS_ID,
            task_id,
        )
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


def _project_criticality_map(
    data_dir: str,
    user_id: str | None,
    projects: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    if user_id is None:
        return {}
    return {
        project["id"]: get_effective_criticality_levels(
            data_dir, user_id, project["id"]
        )
        for project in projects
    }


def _project_task_status_map(
    data_dir: str,
    user_id: str | None,
    projects: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    if user_id is None:
        return {}
    return {
        project["id"]: get_effective_task_status_levels(
            data_dir, user_id, project["id"]
        )
        for project in projects
    }


@lists_bp.get("/blinders")
def blinders_view():
    data_dir, user_id = _context()
    blinders_settings = get_blinders_settings(data_dir)
    if not blinders_settings["enabled"]:
        abort(404, "Blinders is disabled")
    finalize_expired_completions(data_dir)
    projects = list_projects(data_dir, user_id) if user_id else []
    project_criticality = _project_criticality_map(data_dir, user_id, projects)
    project_task_status = _project_task_status_map(data_dir, user_id, projects)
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
    assignment_settings = instance_settings["task_assignment"]
    criticality_settings = instance_settings["task_criticality"]
    task_status_settings = instance_settings["task_status"]
    users_by_id = {user["id"]: user["display_name"] for user in list_users(data_dir)}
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
        assignment_instance_enabled=assignment_settings["enabled"],
        view_assignment_enabled=(
            assignment_settings["enabled"]
            and ALL_TASKS_ID not in assignment_settings["disabled_list_ids"]
        ),
        criticality_instance_enabled=criticality_settings["enabled"],
        view_criticality_enabled=(
            criticality_settings["enabled"]
            and ALL_TASKS_ID not in criticality_settings["disabled_list_ids"]
        ),
        task_status_instance_enabled=task_status_settings["enabled"],
        view_task_status_enabled=(
            task_status_settings["enabled"]
            and ALL_TASKS_ID not in task_status_settings["disabled_list_ids"]
        ),
        list_criticality_levels=criticality_settings["levels"],
        list_task_status_levels=task_status_settings["levels"],
        filter_criticality_levels=list_known_criticality_levels(data_dir, user_id),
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
                    blinders_settings=blinders_settings,
                    assignment_settings=assignment_settings,
                    criticality_settings=criticality_settings,
                    project_criticality_map=project_criticality,
                    task_status_settings=task_status_settings,
                    project_task_status_map=project_task_status,
                    users_by_id=users_by_id,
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


def _view_scoped_flag(
    feature_settings: dict[str, Any],
    *,
    list_id: str,
    filter_project_id: str = "",
    is_project_view: bool = False,
) -> bool:
    if not feature_settings["enabled"]:
        return False
    if is_project_view and filter_project_id:
        return filter_project_id not in feature_settings["disabled_project_ids"]
    return list_id not in feature_settings["disabled_list_ids"]


def _all_tasks_view_context(
    data_dir: str,
    user_id: str | None,
    filter_project_id: str,
) -> dict[str, Any]:
    instance_settings = get_instance_settings(data_dir)
    blinders_settings = instance_settings["blinders"]
    assignment_settings = instance_settings["task_assignment"]
    criticality_settings = instance_settings["task_criticality"]
    task_status_settings = instance_settings["task_status"]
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
    is_project_view = selected_project is not None
    project_criticality = _project_criticality_map(data_dir, user_id, projects)
    project_task_status = _project_task_status_map(data_dir, user_id, projects)
    list_criticality_levels = project_criticality.get(
        selected_project_id,
        criticality_settings["levels"],
    )
    list_task_status_levels = project_task_status.get(
        selected_project_id,
        task_status_settings["levels"],
    )
    return {
        "is_all_tasks": True,
        "blinders_instance_enabled": blinders_settings["enabled"],
        "view_blinders_enabled": _view_scoped_flag(
            blinders_settings,
            list_id=ALL_TASKS_ID,
            filter_project_id=filter_project_id,
            is_project_view=is_project_view,
        ),
        "assignment_instance_enabled": assignment_settings["enabled"],
        "view_assignment_enabled": _view_scoped_flag(
            assignment_settings,
            list_id=ALL_TASKS_ID,
            filter_project_id=filter_project_id,
            is_project_view=is_project_view,
        ),
        "criticality_instance_enabled": criticality_settings["enabled"],
        "view_criticality_enabled": _view_scoped_flag(
            criticality_settings,
            list_id=ALL_TASKS_ID,
            filter_project_id=filter_project_id,
            is_project_view=is_project_view,
        ),
        "task_status_instance_enabled": task_status_settings["enabled"],
        "view_task_status_enabled": _view_scoped_flag(
            task_status_settings,
            list_id=ALL_TASKS_ID,
            filter_project_id=filter_project_id,
            is_project_view=is_project_view,
        ),
        "list_criticality_levels": list_criticality_levels,
        "list_task_status_levels": list_task_status_levels,
        "filter_criticality_levels": list_known_criticality_levels(data_dir, user_id),
        "project_criticality_map": project_criticality,
        "project_task_status_map": project_task_status,
        "list_id": ALL_TASKS_ID,
        "list_name": selected_project["name"] if selected_project else "All Tasks",
        "is_project_view": is_project_view,
        "list_hidden_in_nav": visibility["hidden_all_tasks"],
        "projects": projects,
        "users": list_users(data_dir),
        "current_user_id": user_id,
        "selected_project_id": selected_project_id,
        "selected_assigned_user_id": "",
        "selected_urgency": "",
        "selected_default_tags": "",
        "selected_default_attributes": "",
        "task_user_filter_enabled": task_document.get(
            "task_user_filter_enabled", False
        ),
        "task_user_ids": task_document.get("task_user_ids", [user_id] if user_id else []),
        "mapping_enabled": task_document.get("mapping_enabled", True),
        "status_buttons_enabled": task_document.get("status_buttons_enabled", True),
        "notes_enabled": task_document.get("notes_enabled", False),
        "link_enabled": task_document.get("link_enabled", False),
        "tags_enabled": task_document.get("tags_enabled", False),
        "attributes_enabled": task_document.get("attributes_enabled", False),
        "task_document": task_document,
        "blinders_settings": blinders_settings,
        "assignment_settings": assignment_settings,
        "criticality_settings": criticality_settings,
        "task_status_settings": task_status_settings,
        "instance_settings": instance_settings,
    }


@lists_bp.get("/lists/all/settings")
def all_tasks_settings_page():
    data_dir, user_id = _context()
    filter_project_id = request.args.get("project_id", "").strip()
    ctx = _all_tasks_view_context(data_dir, user_id, filter_project_id)
    default_return = (
        f"/lists/all?project_id={filter_project_id}"
        if ctx["is_project_view"]
        else "/lists/all"
    )
    return_to = _safe_return_target(request.args.get("return_to", ""), default_return)
    return render_template(
        "list_settings.html",
        **ctx,
        return_to=return_to,
    )


@lists_bp.get("/lists/<list_id>/settings")
def list_settings_page(list_id: str):
    data_dir, user_id = _context()
    if user_id is None:
        abort(404)
    instance_settings = get_instance_settings(data_dir)
    blinders_settings = instance_settings["blinders"]
    assignment_settings = instance_settings["task_assignment"]
    criticality_settings = instance_settings["task_criticality"]
    task_status_settings = instance_settings["task_status"]
    visibility = get_profile_settings(data_dir, user_id)
    try:
        todo_list = get_list(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    projects = list_projects(data_dir, user_id)
    project_filter = next(
        (
            rule
            for rule in todo_list.get("filters", [])
            if rule.get("field") == "project_id"
        ),
        {},
    )
    selected_project_id = (
        todo_list.get("default_project_id")
        or project_filter.get("value", "")
        or get_default_project_id(data_dir, user_id)
    )
    list_criticality_levels = get_effective_criticality_levels(
        data_dir, user_id, selected_project_id
    )
    return render_template(
        "list_settings.html",
        is_all_tasks=False,
        is_project_view=False,
        blinders_instance_enabled=blinders_settings["enabled"],
        view_blinders_enabled=_view_scoped_flag(blinders_settings, list_id=list_id),
        assignment_instance_enabled=assignment_settings["enabled"],
        view_assignment_enabled=_view_scoped_flag(assignment_settings, list_id=list_id),
        criticality_instance_enabled=criticality_settings["enabled"],
        view_criticality_enabled=_view_scoped_flag(criticality_settings, list_id=list_id),
        task_status_instance_enabled=task_status_settings["enabled"],
        view_task_status_enabled=_view_scoped_flag(
            task_status_settings, list_id=list_id
        ),
        list_criticality_levels=list_criticality_levels,
        list_task_status_levels=get_effective_task_status_levels(
            data_dir, user_id, selected_project_id
        ),
        filter_criticality_levels=list_known_criticality_levels(data_dir, user_id),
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
        list_filters=todo_list.get("filters", []),
        filter_mode=todo_list.get("filter_mode", "all"),
        projects=projects,
        users=list_users(data_dir),
        current_user_id=user_id,
        task_user_filter_enabled=todo_list.get("task_user_filter_enabled", False),
        task_user_ids=todo_list.get("task_user_ids", []),
        selected_project_id=selected_project_id,
        selected_assigned_user_id=todo_list.get("default_assigned_user_id", ""),
        selected_urgency=todo_list.get("default_urgency", ""),
        selected_default_tags=", ".join(todo_list.get("default_tags", [])),
        selected_default_attributes="\n".join(
            f"{key}={value}"
            for key, value in todo_list.get("default_attributes", {}).items()
        ),
        return_to=_safe_return_target(
            request.args.get("return_to", ""),
            f"/lists/{todo_list['id']}",
        ),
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
    users_by_id = {user["id"]: user["display_name"] for user in list_users(data_dir)}
    ordered_tasks = (
        list_tasks_across_users(data_dir, user_id, ALL_TASKS_ID)
        if user_id
        else ctx["task_document"]["tasks"]
    )
    all_tasks = [
        {
            **_display_task(
                task,
                ctx["task_document"],
                presets,
                project_names,
                blinders_settings=ctx["blinders_settings"],
                assignment_settings=ctx["assignment_settings"],
                criticality_settings=ctx["criticality_settings"],
                project_criticality_map=ctx["project_criticality_map"],
                task_status_settings=ctx["task_status_settings"],
                project_task_status_map=ctx["project_task_status_map"],
                users_by_id=users_by_id,
                filter_project_id=filter_project_id,
                min_match_score=min_score,
            ),
            "list_id": ALL_TASKS_ID,
        }
        for task in ordered_tasks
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
    instance_settings = get_instance_settings(data_dir)
    blinders_settings = instance_settings["blinders"]
    assignment_settings = instance_settings["task_assignment"]
    criticality_settings = instance_settings["task_criticality"]
    task_status_settings = instance_settings["task_status"]
    visibility = get_profile_settings(data_dir, user_id)
    try:
        todo_list = get_list_across_users(data_dir, user_id, list_id)
    except TodoListNotFoundError as error:
        abort(404, str(error))
    presets = list_presets(data_dir)
    min_score = instance_settings["matcher_min_score"]
    projects = list_projects(data_dir, user_id)
    project_names = {project["id"]: project["name"] for project in projects}
    project_criticality = _project_criticality_map(data_dir, user_id, projects)
    project_task_status = _project_task_status_map(data_dir, user_id, projects)
    users_by_id = {user["id"]: user["display_name"] for user in list_users(data_dir)}
    selected_project_id = todo_list.get("default_project_id") or (
        todo_list.get("filter", {}).get("value", "")
        if todo_list.get("filter", {}).get("field") == "project_id"
        else get_default_project_id(data_dir, user_id)
    )
    list_criticality_levels = project_criticality.get(
        selected_project_id, criticality_settings["levels"]
    )
    return render_template(
        "list.html",
        is_all_tasks=False,
        blinders_instance_enabled=blinders_settings["enabled"],
        view_blinders_enabled=_view_scoped_flag(blinders_settings, list_id=list_id),
        assignment_instance_enabled=assignment_settings["enabled"],
        view_assignment_enabled=_view_scoped_flag(assignment_settings, list_id=list_id),
        criticality_instance_enabled=criticality_settings["enabled"],
        view_criticality_enabled=_view_scoped_flag(criticality_settings, list_id=list_id),
        task_status_instance_enabled=task_status_settings["enabled"],
        view_task_status_enabled=_view_scoped_flag(
            task_status_settings, list_id=list_id
        ),
        list_criticality_levels=list_criticality_levels,
        list_task_status_levels=project_task_status.get(
            selected_project_id,
            task_status_settings["levels"],
        ),
        filter_criticality_levels=list_known_criticality_levels(data_dir, user_id),
        project_criticality_map=project_criticality,
        users=list_users(data_dir),
        current_user_id=user_id,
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
        list_filters=todo_list.get("filters", []),
        filter_mode=todo_list.get("filter_mode", "all"),
        projects=projects,
        selected_project_id=selected_project_id,
        selected_assigned_user_id=todo_list.get("default_assigned_user_id", ""),
        selected_urgency=todo_list.get("default_urgency", ""),
        selected_default_tags=", ".join(todo_list.get("default_tags", [])),
        selected_default_attributes="\n".join(
            f"{key}={value}"
            for key, value in todo_list.get("default_attributes", {}).items()
        ),
        tasks=[
            _display_task(
                task,
                todo_list,
                presets,
                project_names,
                blinders_settings=blinders_settings,
                assignment_settings=assignment_settings,
                criticality_settings=criticality_settings,
                project_criticality_map=project_criticality,
                task_status_settings=task_status_settings,
                project_task_status_map=project_task_status,
                users_by_id=users_by_id,
                min_match_score=min_score,
            )
            for task in list_tasks_across_users(
                data_dir,
                user_id,
                list_id,
                view_document=todo_list,
            )
        ],
        complete_sound_enabled=instance_settings["complete_sound_enabled"],
        undo_window_seconds=instance_settings["undo_window_seconds"],
        presets=presets,
    )
