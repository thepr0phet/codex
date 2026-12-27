"""Settings and preset routes."""

import tempfile
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    send_file,
)

from codex.access import bind_host_for_settings, load_access_settings
from codex.services.completion import (
    CompletionError,
    delete_task_outcome,
    edit_task_outcome,
    list_task_outcomes,
)
from codex.services.criticality import CRITICALITY_COLORS, CriticalityError
from codex.services.task_status import STATUS_COLORS, TaskStatusError
from codex.services.dashboards import list_dashboards
from codex.services.task_schedules import (
    TaskScheduleError,
    list_time_based_activity,
    remove_one_time_scheduled_task,
    remove_recurring_task_schedule,
)
from codex.services.presets import (
    PresetError,
    PresetNotFoundError,
    create_preset,
    list_presets,
    remove_preset,
    resolve_preset_project_name,
    update_preset,
)
from codex.services.point_balances import (
    PointBalanceError,
    get_point_balances_document,
    list_point_balance_projects,
    update_point_balance_settings,
)
from codex.services.points import (
    PointsError,
    delete_points_entry,
    edit_points_entry,
    list_points_entries,
)
from codex.services.projects import (
    ProjectError,
    get_default_project_id,
    get_effective_criticality_levels,
    get_effective_task_status_levels,
    get_project,
    list_known_criticality_levels,
    list_projects,
    update_project_criticality_levels,
    update_project_task_status_levels,
)
from codex.services.todo_lists import (
    ALL_TASKS_ID,
    TodoListError,
    get_list,
    list_lists,
    remove_task,
)
from codex.services.updates import UpdateError, apply_update, check_for_updates
from codex.services.users import UserNotFoundError, list_users
from codex.services.workspace import (
    InstanceSettingsError,
    get_active_user_id,
    get_blinders_settings,
    get_instance_settings,
    get_profile_settings,
    get_profile_saved_themes,
    set_ip_user_mapping,
    update_access_settings,
    update_default_criticality_levels,
    update_matching_feedback_settings,
    update_sanity_check_settings,
    update_scoped_feature_settings,
    update_default_task_status_levels,
    update_setup_complete,
    set_profile_navigation,
    set_profile_theme,
    delete_profile_saved_theme,
    THEME_PRESETS,
    THEME_FONT_STACKS,
    THEME_BUTTON_STYLES,
    THEME_BORDER_STYLES,
    THEME_BORDER_STRENGTHS,
    THEME_PRESET_FONTS,
)
from codex.storage.backup import (
    BackupError,
    archive_filename,
    create_archive,
    create_backup,
    restore_archive,
)
from codex.storage.json_store import read_json


settings_bp = Blueprint("settings", __name__)

SETTINGS_SECTIONS = {
    "general",
    "themes",
    "lists-dashboards",
    "blinders",
    "task-assignment",
    "task-criticality",
    "task-status",
    "presets",
    "activity",
    "matching",
    "sanity-check",
    "point-balances",
    "access",
    "backups",
    "updates",
}

_SCOPED_FEATURE_SECTIONS: dict[str, dict[str, str]] = {
    "blinders": {
        "feature": "blinders",
        "title": "Blinders",
        "heading": "Instance & scope availability",
        "description": (
            "Enable or disable Blinders across the instance (hides the top-bar tab when off), "
            "or uncheck lists and projects where Blinders should stay hidden."
        ),
        "action": "/settings/blinders",
        "instance_label": "Enable Blinders across instance",
        "lists_legend": "Show Blinders on lists",
        "projects_legend": "Show Blinders on projects",
        "button_label": "Save Blinders settings",
        "saved_message": "Blinders settings saved.",
    },
    "task-assignment": {
        "feature": "task_assignment",
        "title": "User Assignment",
        "heading": "User assignment availability",
        "description": (
            "Enable or disable inline task assignment across the instance (on by default), "
            "or select which lists and projects show assignee controls."
        ),
        "action": "/settings/task-assignment",
        "instance_label": "Enable user assignment across instance",
        "lists_legend": "Show user assignment on lists",
        "projects_legend": "Show user assignment on projects",
        "button_label": "Save user assignment settings",
        "saved_message": "User assignment settings saved.",
    },
    "task-criticality": {
        "feature": "task_criticality",
        "title": "Task Criticality",
        "heading": "Task criticality availability",
        "description": (
            "Enable or disable inline task criticality selectors across the instance (off by default), "
            "or select which lists and projects show criticality."
        ),
        "action": "/settings/task-criticality",
        "instance_label": "Enable task criticality across instance",
        "lists_legend": "Show task criticality on lists",
        "projects_legend": "Show task criticality on projects",
        "button_label": "Save task criticality settings",
        "saved_message": "Task criticality settings saved.",
    },
    "task-status": {
        "feature": "task_status",
        "title": "Task Status",
        "heading": "Task Status availability",
        "description": (
            "Task Status is available across the instance by default. Choose which "
            "lists and projects show status controls."
        ),
        "action": "/settings/task-status",
        "instance_label": "Enable Task Status across instance",
        "lists_legend": "Show Task Status on lists",
        "projects_legend": "Show Task Status on projects",
        "button_label": "Save Task Status settings",
        "saved_message": "Task Status settings saved.",
    },
}


def _active_section(requested: str | None = None) -> str:
    candidate = (requested or request.args.get("section", "general")).strip()
    return candidate if candidate in SETTINGS_SECTIONS else "general"


def _list_settings_items(
    data_dir: str,
    user_id: str | None,
    *,
    instance_settings: dict[str, Any],
    visibility: dict[str, Any],
    projects: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if user_id is None:
        return []
    blinders_settings = instance_settings["blinders"]
    point_balances_document = get_point_balances_document(data_dir)
    assignment_settings = instance_settings["task_assignment"]
    criticality_settings = instance_settings["task_criticality"]
    task_status_settings = instance_settings["task_status"]
    default_project_id = get_default_project_id(data_dir, user_id)
    all_doc = get_list(data_dir, user_id, ALL_TASKS_ID)
    items: list[dict[str, Any]] = [
        {
            "is_all_tasks": True,
            "is_project_view": False,
            "list_id": ALL_TASKS_ID,
            "list_name": "All Tasks",
            "subtitle": f"{len(all_doc['tasks'])} tasks · Canonical collection",
            "open_url": "/lists/all",
            "list_hidden_in_nav": visibility["hidden_all_tasks"],
            "blinders_instance_enabled": blinders_settings["enabled"],
            "view_blinders_enabled": (
                blinders_settings["enabled"]
                and ALL_TASKS_ID not in blinders_settings["disabled_list_ids"]
            ),
            "assignment_instance_enabled": assignment_settings["enabled"],
            "view_assignment_enabled": (
                assignment_settings["enabled"]
                and ALL_TASKS_ID not in assignment_settings["disabled_list_ids"]
            ),
            "criticality_instance_enabled": criticality_settings["enabled"],
            "view_criticality_enabled": (
                criticality_settings["enabled"]
                and ALL_TASKS_ID not in criticality_settings["disabled_list_ids"]
            ),
            "task_status_instance_enabled": task_status_settings["enabled"],
            "view_task_status_enabled": (
                task_status_settings["enabled"]
                and ALL_TASKS_ID not in task_status_settings["disabled_list_ids"]
                and default_project_id not in task_status_settings["disabled_project_ids"]
            ),
            "mapping_enabled": all_doc.get("mapping_enabled", True),
            "status_buttons_enabled": all_doc.get("status_buttons_enabled", True),
            "notes_enabled": all_doc.get("notes_enabled", False),
            "link_enabled": all_doc.get("link_enabled", False),
            "tags_enabled": all_doc.get("tags_enabled", False),
            "attributes_enabled": all_doc.get("attributes_enabled", False),
            "list_filter": {},
            "list_filters": [],
            "filter_mode": "all",
            "selected_project_id": default_project_id,
            "selected_assigned_user_id": "",
            "selected_urgency": "",
            "list_criticality_levels": criticality_settings["levels"],
            "list_task_status_levels": get_effective_task_status_levels(
                data_dir, user_id, default_project_id
            ),
        }
    ]
    for todo_list in list_lists(data_dir, user_id):
        filter_rules = todo_list.get("filters", [])
        filter_rule = todo_list.get("filter", {})
        project_filter = next(
            (rule for rule in filter_rules if rule.get("field") == "project_id"),
            {},
        )
        selected_project_id = todo_list.get("default_project_id") or (
            project_filter.get("value", "")
            if project_filter
            else default_project_id
        )
        items.append(
            {
                "is_all_tasks": False,
                "is_project_view": False,
                "list_id": todo_list["id"],
                "list_name": todo_list["name"],
                "subtitle": f"{len(todo_list['tasks'])} tasks",
                "open_url": f"/lists/{todo_list['id']}",
                "list_hidden_in_nav": todo_list["id"] in visibility["hidden_lists"],
                "blinders_instance_enabled": blinders_settings["enabled"],
                "view_blinders_enabled": (
                    blinders_settings["enabled"]
                    and todo_list["id"] not in blinders_settings["disabled_list_ids"]
                ),
                "assignment_instance_enabled": assignment_settings["enabled"],
                "view_assignment_enabled": (
                    assignment_settings["enabled"]
                    and todo_list["id"] not in assignment_settings["disabled_list_ids"]
                ),
                "criticality_instance_enabled": criticality_settings["enabled"],
                "view_criticality_enabled": (
                    criticality_settings["enabled"]
                    and todo_list["id"] not in criticality_settings["disabled_list_ids"]
                ),
                "task_status_instance_enabled": task_status_settings["enabled"],
                "view_task_status_enabled": (
                    task_status_settings["enabled"]
                    and todo_list["id"] not in task_status_settings["disabled_list_ids"]
                    and selected_project_id not in task_status_settings["disabled_project_ids"]
                ),
                "mapping_enabled": todo_list.get("mapping_enabled", True),
                "status_buttons_enabled": todo_list.get("status_buttons_enabled", True),
                "notes_enabled": todo_list.get("notes_enabled", False),
                "link_enabled": todo_list.get("link_enabled", False),
                "tags_enabled": todo_list.get("tags_enabled", False),
                "attributes_enabled": todo_list.get("attributes_enabled", False),
                "list_filter": filter_rule,
                "list_filters": filter_rules,
                "filter_mode": todo_list.get("filter_mode", "all"),
                "selected_project_id": selected_project_id,
                "selected_assigned_user_id": todo_list.get("default_assigned_user_id", ""),
                "selected_urgency": todo_list.get("default_urgency", ""),
                "list_criticality_levels": get_effective_criticality_levels(
                    data_dir, user_id, selected_project_id
                ),
                "list_task_status_levels": get_effective_task_status_levels(
                    data_dir, user_id, selected_project_id
                ),
            }
        )
    return items


def _settings_context(data_dir: str, *, active_section: str = "general") -> dict:
    presets = list_presets(data_dir)
    user_id = get_active_user_id(data_dir, request.remote_addr)
    instance_settings = get_instance_settings(data_dir)
    point_balances_document = get_point_balances_document(data_dir)
    blinders_settings = instance_settings["blinders"]
    scoped_feature_meta = _SCOPED_FEATURE_SECTIONS.get(active_section)
    scoped_feature_settings = (
        instance_settings[scoped_feature_meta["feature"]]
        if scoped_feature_meta
        else None
    )
    visibility = get_profile_settings(data_dir, user_id)
    user_lists = list_lists(data_dir, user_id) if user_id else []
    user_projects = list_projects(data_dir, user_id) if user_id else []
    default_project_id = get_default_project_id(data_dir, user_id) if user_id else ""
    user_dashboards = list_dashboards(data_dir, user_id) if user_id else []
    users = list_users(data_dir)
    users_by_id = {user["id"]: user["display_name"] for user in users}
    activity_schedules = (
        list_time_based_activity(data_dir, user_id)
        if active_section == "activity" and user_id
        else {"scheduled_tasks": [], "generated_tasks": [], "recurring_schedules": []}
    )
    list_items = _list_settings_items(
        data_dir,
        user_id,
        instance_settings=instance_settings,
        visibility=visibility,
        projects=user_projects,
    )
    dashboard_items = [
        {
            "dashboard": dashboard,
            "dashboard_hidden_in_nav": dashboard["id"] in visibility["hidden_dashboards"],
        }
        for dashboard in user_dashboards
    ]
    nav_settings_items = []
    if user_id:
        nav_settings_items.extend(
            {
                "key": f"dashboard:{dashboard['id']}",
                "type": "Dashboard",
                "name": dashboard["name"],
            }
            for dashboard in user_dashboards
            if dashboard["id"] not in visibility["hidden_dashboards"]
        )
        if not visibility["hidden_all_tasks"]:
            nav_settings_items.append({
                "key": "list:all",
                "type": "List",
                "name": "All Tasks",
            })
        nav_settings_items.extend(
            {
                "key": f"list:{todo_list['id']}",
                "type": "List",
                "name": todo_list["name"],
            }
            for todo_list in user_lists
            if todo_list["id"] not in visibility["hidden_lists"]
        )
        order_rank = {
            key: index for index, key in enumerate(visibility["top_nav_order"])
        }
        default_rank = {
            item["key"]: index for index, item in enumerate(nav_settings_items)
        }
        nav_settings_items.sort(
            key=lambda item: order_rank.get(
                item["key"],
                len(order_rank) + default_rank[item["key"]],
            )
        )
    default_levels = instance_settings["task_criticality"]["levels"]
    project_criticality_items = [
        {
            "project": project,
            "is_custom": project.get("criticality_levels") is not None,
            "levels": project.get("criticality_levels") or default_levels,
        }
        for project in user_projects
    ]
    default_status_levels = instance_settings["task_status"]["levels"]
    project_task_status_items = [
        {
            "project": project,
            "is_custom": project.get("task_status_levels") is not None,
            "levels": project.get("task_status_levels") or default_status_levels,
        }
        for project in user_projects
    ]
    return {
        "active_section": active_section,
        "theme_settings": visibility["theme"],
        "saved_themes": get_profile_saved_themes(data_dir, user_id),
        "theme_presets": THEME_PRESETS,
        "theme_font_stacks": THEME_FONT_STACKS,
        "theme_preset_fonts": THEME_PRESET_FONTS,
        "theme_button_styles": sorted(THEME_BUTTON_STYLES),
        "theme_border_styles": sorted(THEME_BORDER_STYLES),
        "theme_border_strengths": sorted(THEME_BORDER_STRENGTHS),
        "presets": presets,
        "preset_project_names": {
            preset["id"]: resolve_preset_project_name(preset, user_projects)
            for preset in presets
        },
        "default_project_id": default_project_id,
        "project_ids": {project["id"] for project in user_projects},
        "blinders_settings": blinders_settings,
        "point_balances_document": point_balances_document,
        "point_balance_projects": list_point_balance_projects(data_dir),
        "scoped_feature_meta": scoped_feature_meta,
        "scoped_feature_settings": scoped_feature_settings,
        "criticality_colors": CRITICALITY_COLORS,
        "task_status_colors": STATUS_COLORS,
        "default_criticality_levels": default_levels,
        "default_task_status_levels": default_status_levels,
        "filter_criticality_levels": list_known_criticality_levels(data_dir, user_id),
        "project_criticality_items": project_criticality_items,
        "project_task_status_items": project_task_status_items,
        "instance_settings": instance_settings,
        "allowed_ips_text": "\n".join(instance_settings["allowed_ips"]),
        "users": users,
        "users_by_id": users_by_id,
        "user_lists": user_lists,
        "user_projects": user_projects,
        "current_user_id": user_id,
        "activity_points_entries": (
            [
                row for row in list_points_entries(data_dir)
                if row["user_id"] == user_id
            ]
            if active_section == "activity" and user_id is not None
            else []
        ),
        "activity_task_outcomes": (
            [
                row for row in list_task_outcomes(data_dir)
                if row["user_id"] == user_id
            ]
            if active_section == "activity" and user_id is not None
            else []
        ),
        "activity_scheduled_tasks": activity_schedules["scheduled_tasks"],
        "activity_generated_tasks": activity_schedules["generated_tasks"],
        "activity_recurring_schedules": activity_schedules["recurring_schedules"],
        "projects": user_projects,
        "list_settings_items": list_items,
        "dashboard_settings_items": dashboard_items,
        "nav_settings_items": nav_settings_items,
        "top_nav_divider_enabled": visibility["top_nav_divider_enabled"],
        "show_assets_in_top_bar": visibility["show_assets_in_top_bar"],
        "show_log_points_in_top_bar": visibility["show_log_points_in_top_bar"],
        "show_time_based_tasks_in_top_bar": visibility[
            "show_time_based_tasks_in_top_bar"
        ],
        "show_point_balances_in_top_bar": visibility[
            "show_point_balances_in_top_bar"
        ],
        "show_settings_in_top_bar": visibility["show_settings_in_top_bar"],
        "has_active_user": user_id is not None,
        "data_dir_path": str(data_dir),
        "update_supported": (Path(current_app.root_path).parent / ".git").exists(),
        "bind_host": current_app.config.get("BIND_HOST", "127.0.0.1"),
        "presets_schema_version": read_json(f"{data_dir}/presets.json").get(
            "schema_version", 5
        ),
    }


def _render_settings_error(
    data_dir: str,
    message: str,
    status: int = 400,
    *,
    section: str = "general",
):
    return (
        render_template(
            "settings.html",
            **_settings_context(data_dir, active_section=section),
            error=message,
        ),
        status,
    )


@settings_bp.get("/settings")
def settings_page():
    data_dir = request.environ["DATA_DIR"]
    section = _active_section()
    success = None
    saved = request.args.get("saved")
    if request.args.get("backup") == "created":
        section = "backups"
        success = "Backup created in data/backups."
    elif request.args.get("restore") == "complete":
        section = "backups"
        success = "Data restored. Restart the server to apply any network binding changes."
    elif request.args.get("blinders") == "saved" or saved == "blinders":
        section = "blinders"
        success = _SCOPED_FEATURE_SECTIONS["blinders"]["saved_message"]
    elif saved in _SCOPED_FEATURE_SECTIONS:
        section = saved
        success = _SCOPED_FEATURE_SECTIONS[saved]["saved_message"]
    elif saved == "criticality-levels":
        section = "task-criticality"
        success = "Default criticality levels saved."
    elif saved == "project-criticality":
        section = "task-criticality"
        success = "Project criticality levels updated."
    elif saved == "access":
        section = "access"
        success = "Access settings saved. Restart the server to apply host binding changes."
    elif saved == "sanity-check":
        section = "sanity-check"
        success = "Sanity check settings saved."
    elif saved == "point-balances":
        section = "point-balances"
        success = "Point Balance settings saved."
    elif saved == "activity":
        section = "activity"
        success = "Activity history updated."
    elif saved == "matching":
        section = "matching"
        success = "Matching, completion, and feedback settings saved."
    elif saved == "setup":
        section = "general"
        success = "Setup status updated."
    elif saved == "ip-users":
        section = "general"
        success = "IP-to-user mapping updated."
    elif saved == "navigation":
        section = "lists-dashboards"
        success = "Top bar layout saved."
    elif saved == "theme":
        section = "themes"
        success = "Theme settings saved."
    elif saved == "theme-deleted":
        section = "themes"
        success = "Saved theme deleted."
    return render_template(
        "settings.html",
        **_settings_context(data_dir, active_section=section),
        success=success,
    )


@settings_bp.post("/settings/navigation")
def save_navigation_settings():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "Create a user before configuring navigation")
    dashboards = list_dashboards(data_dir, user_id)
    todo_lists = list_lists(data_dir, user_id)
    valid_order = [f"dashboard:{item['id']}" for item in dashboards]
    valid_order.append("list:all")
    valid_order.extend(f"list:{item['id']}" for item in todo_lists)
    try:
        set_profile_navigation(
            data_dir,
            user_id,
            divider_enabled=request.form.get("top_nav_divider_enabled") == "true",
            item_order=request.form.getlist("nav_item_order"),
            valid_item_order=valid_order,
            show_assets_in_top_bar=(
                request.form.get("show_assets_in_top_bar") == "true"
            ),
            show_log_points_in_top_bar=(
                request.form.get("show_log_points_in_top_bar") == "true"
            ),
            show_time_based_tasks_in_top_bar=(
                request.form.get("show_time_based_tasks_in_top_bar") == "true"
            ),
            show_point_balances_in_top_bar=(
                request.form.get("show_point_balances_in_top_bar") == "true"
            ),
            show_settings_in_top_bar=(
                request.form.get("show_settings_in_top_bar") == "true"
            ),
        )
    except ValueError as error:
        return _render_settings_error(
            data_dir,
            str(error),
            section="lists-dashboards",
        )
    return redirect("/settings?section=lists-dashboards&saved=navigation")


@settings_bp.post("/settings/theme")
def save_theme_settings():
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "Create a user before configuring themes")
    theme_action = request.form.get("theme_action", "save")
    theme_selection = request.form.get("theme_preset", "legacy")
    saved_theme_id = None
    preset = theme_selection
    if theme_selection.startswith("saved:"):
        saved_theme_id = theme_selection.removeprefix("saved:")
        preset = "custom"
    if theme_action == "delete":
        if saved_theme_id is None:
            return _render_settings_error(
                data_dir,
                "Select a saved custom theme to delete",
                section="themes",
            )
        try:
            delete_profile_saved_theme(data_dir, user_id, saved_theme_id)
        except ValueError as error:
            return _render_settings_error(data_dir, str(error), section="themes")
        return redirect(
            "/settings?section=themes&saved=theme-deleted",
            code=303,
        )
    if theme_action not in {"save", "save_as"}:
        return _render_settings_error(
            data_dir,
            "Unknown theme action",
            section="themes",
        )
    custom = {
        key: request.form.get(f"custom_{key}", "")
        for key in THEME_PRESETS["legacy"]
    }
    try:
        set_profile_theme(
            data_dir,
            user_id,
            preset=preset,
            custom=custom,
            font=request.form.get("theme_font", "system"),
            button_style=request.form.get("theme_button_style", "rounded"),
            border_style=request.form.get("theme_border_style", "solid"),
            border_strength=request.form.get("theme_border_strength", "thin"),
            saved_theme_id=(
                saved_theme_id if theme_action == "save" else None
            ),
            save_as_name=(
                request.form.get("theme_name")
                if theme_action == "save_as"
                else None
            ),
        )
    except ValueError as error:
        return _render_settings_error(data_dir, str(error), section="themes")
    return redirect("/settings?section=themes&saved=theme", code=303)


def _active_activity_user(data_dir: str) -> str:
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        abort(400, "Create a user before managing activity history")
    return user_id


def _activity_return_redirect():
    if request.form.get("return_to") == "/points":
        return redirect("/points")
    return redirect("/settings?section=activity&saved=activity")


@settings_bp.post("/settings/activity/points/<entry_id>/edit")
def edit_activity_points(entry_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        edit_points_entry(
            data_dir,
            entry_id,
            user_id=_active_activity_user(data_dir),
            task_name=request.form.get("task_name", ""),
            points=request.form.get("points", ""),
            time_spent_minutes=request.form.get("time_spent_minutes", ""),
        )
    except PointsError as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/activity/points/<entry_id>/delete")
def delete_activity_points(entry_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        delete_points_entry(
            data_dir,
            entry_id,
            user_id=_active_activity_user(data_dir),
        )
    except PointsError as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/activity/outcomes/<entry_id>/edit")
def edit_activity_outcome(entry_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        edit_task_outcome(
            data_dir,
            entry_id,
            user_id=_active_activity_user(data_dir),
            task_name=request.form.get("task_name", ""),
            outcome=request.form.get("outcome", ""),
            points=request.form.get("points", ""),
        )
    except CompletionError as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/activity/outcomes/<entry_id>/delete")
def delete_activity_outcome(entry_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        delete_task_outcome(
            data_dir,
            entry_id,
            user_id=_active_activity_user(data_dir),
        )
    except CompletionError as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return redirect("/settings?section=activity&saved=activity")


@settings_bp.post("/settings/activity/scheduled-tasks/<task_id>/delete")
def delete_activity_scheduled_task(task_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        remove_one_time_scheduled_task(
            data_dir,
            _active_activity_user(data_dir),
            task_id,
        )
    except (TaskScheduleError, TodoListError) as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/activity/generated-tasks/<task_id>/delete")
def delete_activity_generated_task(task_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        user_id = _active_activity_user(data_dir)
        generated_ids = {
            task["id"]
            for task in list_time_based_activity(data_dir, user_id)["generated_tasks"]
        }
        if task_id not in generated_ids:
            abort(404, "No recurring task occurrence exists with that ID")
        remove_task(data_dir, user_id, ALL_TASKS_ID, task_id)
    except (TaskScheduleError, TodoListError) as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/activity/schedules/<schedule_id>/delete")
def delete_activity_schedule(schedule_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        remove_recurring_task_schedule(
            data_dir,
            _active_activity_user(data_dir),
            schedule_id,
        )
    except (TaskScheduleError, TodoListError) as error:
        return _render_settings_error(data_dir, str(error), section="activity")
    return _activity_return_redirect()


@settings_bp.post("/settings/general/setup")
def save_setup_complete():
    data_dir = request.environ["DATA_DIR"]
    complete = request.form.get("setup_complete") == "true"
    update_setup_complete(data_dir, complete)
    users = read_json(f"{data_dir}/users.json", document_type="users")
    current_app.config["SETUP_REQUIRED"] = not complete or not users["users"]
    return redirect("/settings?section=general&saved=setup")


@settings_bp.post("/settings/general/ip-users")
def save_ip_user_mapping():
    data_dir = request.environ["DATA_DIR"]
    address = request.form.get("ip_address", "")
    user_id = request.form.get("user_id", "")
    try:
        set_ip_user_mapping(data_dir, address, user_id or None)
    except (InstanceSettingsError, UserNotFoundError) as error:
        return _render_settings_error(data_dir, str(error), section="general")
    return redirect("/settings?section=general&saved=ip-users")


def _save_scoped_feature_section(section_slug: str):
    meta = _SCOPED_FEATURE_SECTIONS[section_slug]
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    enabled = request.form.get("enabled") == "true"
    managed_list_ids: set[str] | None = None
    allowed_list_ids: set[str] | None = None
    managed_project_ids: set[str] | None = None
    allowed_project_ids: set[str] | None = None
    if user_id is not None:
        managed_list_ids = {"all", *(item["id"] for item in list_lists(data_dir, user_id))}
        allowed_list_ids = set(request.form.getlist("allowed_list_ids")) & managed_list_ids
        managed_project_ids = {item["id"] for item in list_projects(data_dir, user_id)}
        allowed_project_ids = set(request.form.getlist("allowed_project_ids")) & managed_project_ids
    update_scoped_feature_settings(
        data_dir,
        meta["feature"],
        enabled=enabled,
        allowed_list_ids=allowed_list_ids,
        managed_list_ids=managed_list_ids,
        allowed_project_ids=allowed_project_ids,
        managed_project_ids=managed_project_ids,
    )
    return redirect(f"/settings?section={section_slug}&saved={section_slug}")


@settings_bp.post("/settings/blinders")
def save_blinders_settings():
    return _save_scoped_feature_section("blinders")


@settings_bp.post("/settings/task-assignment")
def save_task_assignment_settings():
    return _save_scoped_feature_section("task-assignment")


@settings_bp.post("/settings/task-criticality")
def save_task_criticality_settings():
    return _save_scoped_feature_section("task-criticality")


@settings_bp.post("/settings/task-status")
def save_task_status_settings():
    return _save_scoped_feature_section("task-status")


def _form_criticality_levels() -> list[dict[str, str]]:
    keys = request.form.getlist("level_key")
    labels = request.form.getlist("level_label")
    colors = request.form.getlist("level_color")
    levels: list[dict[str, str]] = []
    for index, label in enumerate(labels):
        levels.append(
            {
                "key": keys[index] if index < len(keys) else "",
                "label": label,
                "color": colors[index] if index < len(colors) else "neutral",
            }
        )
    return levels


def _form_task_status_levels() -> list[dict[str, str]]:
    keys = request.form.getlist("status_key")
    labels = request.form.getlist("status_label")
    colors = request.form.getlist("status_color")
    levels: list[dict[str, str]] = []
    for index, label in enumerate(labels):
        levels.append(
            {
                "key": keys[index] if index < len(keys) else "",
                "label": label,
                "color": colors[index] if index < len(colors) else "neutral",
            }
        )
    return levels


@settings_bp.post("/settings/task-status/levels")
def save_default_task_status_levels_route():
    data_dir = request.environ["DATA_DIR"]
    try:
        update_default_task_status_levels(data_dir, _form_task_status_levels())
    except (InstanceSettingsError, TaskStatusError) as error:
        return _render_settings_error(data_dir, str(error), section="task-status")
    return redirect("/settings?section=task-status&saved=status-levels")


@settings_bp.post("/settings/task-status/projects/<project_id>")
def save_project_task_status_levels_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        return _render_settings_error(
            data_dir,
            "Create a user profile before configuring project Task Status.",
            section="task-status",
        )
    mode = request.form.get("mode", "custom")
    levels = None if mode == "inherit" else _form_task_status_levels()
    try:
        update_project_task_status_levels(data_dir, user_id, project_id, levels)
    except (ProjectError, TaskStatusError) as error:
        return _render_settings_error(data_dir, str(error), section="task-status")
    return redirect("/settings?section=task-status&saved=project-status")


@settings_bp.post("/settings/task-criticality/levels")
def save_default_criticality_levels_route():
    data_dir = request.environ["DATA_DIR"]
    try:
        update_default_criticality_levels(data_dir, _form_criticality_levels())
    except (InstanceSettingsError, CriticalityError) as error:
        return _render_settings_error(data_dir, str(error), section="task-criticality")
    return redirect("/settings?section=task-criticality&saved=criticality-levels")


@settings_bp.post("/settings/task-criticality/projects/<project_id>")
def save_project_criticality_levels_route(project_id: str):
    data_dir = request.environ["DATA_DIR"]
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        return _render_settings_error(
            data_dir,
            "Create a user profile before configuring project criticality.",
            section="task-criticality",
        )
    mode = request.form.get("mode", "custom")
    levels = None if mode == "inherit" else _form_criticality_levels()
    try:
        update_project_criticality_levels(data_dir, user_id, project_id, levels)
    except (ProjectError, CriticalityError) as error:
        return _render_settings_error(data_dir, str(error), section="task-criticality")
    return redirect("/settings?section=task-criticality&saved=project-criticality")


@settings_bp.post("/settings/matching")
def save_matching_settings():
    data_dir = request.environ["DATA_DIR"]
    try:
        undo_window = float(request.form.get("undo_window_seconds", 3.0))
        min_score = float(request.form.get("matcher_min_score", 0.4))
        delay_ms = int(request.form.get("log_animation_delay_ms", 750))
        update_matching_feedback_settings(
            data_dir,
            undo_window_seconds=undo_window,
            matcher_min_score=min_score,
            log_animation_delay_ms=delay_ms,
            log_sound_enabled=request.form.get("log_sound_enabled") == "true",
            complete_sound_enabled=request.form.get("complete_sound_enabled") == "true",
        )
    except (InstanceSettingsError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="matching")
    return redirect("/settings?section=matching&saved=matching")


@settings_bp.post("/settings/sanity-check")
def save_sanity_check_settings():
    data_dir = request.environ["DATA_DIR"]
    try:
        threshold = float(request.form.get("threshold", 60))
        update_sanity_check_settings(
            data_dir,
            enabled=request.form.get("enabled") == "true",
            threshold=threshold,
            name=request.form.get("name", ""),
        )
    except (InstanceSettingsError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="sanity-check")
    return redirect("/settings?section=sanity-check&saved=sanity-check")


@settings_bp.post("/settings/point-balances")
def save_point_balance_settings():
    data_dir = request.environ["DATA_DIR"]
    item_ids = request.form.getlist("item_ids")
    item_names = request.form.getlist("item_names")
    item_costs = request.form.getlist("item_costs")
    enabled_indices = set(request.form.getlist("item_enabled_indices"))
    if not len(item_ids) == len(item_names) == len(item_costs):
        return _render_settings_error(
            data_dir,
            "Point Balance item settings are incomplete.",
            section="point-balances",
        )
    if any(not value.isdigit() or int(value) >= len(item_ids) for value in enabled_indices):
        return _render_settings_error(
            data_dir,
            "Point Balance item availability is invalid.",
            section="point-balances",
        )
    items = [
        {
            "id": item_id,
            "name": item_name,
            "cost": item_cost,
            "enabled": str(index) in enabled_indices,
        }
        for index, (item_id, item_name, item_cost) in enumerate(
            zip(item_ids, item_names, item_costs)
        )
    ]
    try:
        update_point_balance_settings(
            data_dir,
            enabled=request.form.get("enabled") == "true",
            hide_from_top_bar=request.form.get("hide_from_top_bar") == "true",
            user_scope=request.form.get("user_scope", ""),
            user_ids=request.form.getlist("user_ids"),
            balance_mode=request.form.get("balance_mode", ""),
            project_scope=request.form.get("project_scope", ""),
            project_ids=request.form.getlist("project_ids"),
            items=items,
        )
    except (PointBalanceError, ValueError) as error:
        return _render_settings_error(
            data_dir,
            str(error),
            section="point-balances",
        )
    return redirect("/settings?section=point-balances&saved=point-balances")


@settings_bp.post("/settings/access")
def save_access_settings():
    data_dir = request.environ["DATA_DIR"]
    raw_ips = request.form.get("allowed_ips", "")
    allowed_ips = raw_ips.replace(",", "\n").splitlines()
    raw_port = request.form.get(
        "service_port",
        str(get_instance_settings(data_dir)["service_port"]),
    )
    try:
        service_port = int(raw_port)
    except (TypeError, ValueError):
        return _render_settings_error(
            data_dir,
            "Service port must be a whole number from 1 to 65535.",
            section="access",
        )
    try:
        updated = update_access_settings(
            data_dir,
            access_mode=request.form.get("access_mode", "internal"),
            allowed_ips=allowed_ips,
            service_port=service_port,
        )
    except InstanceSettingsError as error:
        return _render_settings_error(data_dir, str(error), section="access")

    current_app.config["ACCESS_MODE"] = updated["access_mode"]
    current_app.config["ALLOWED_IPS"] = updated["allowed_ips"]
    current_app.config["BIND_HOST"] = bind_host_for_settings(updated)
    return redirect("/settings?section=access&saved=access")


@settings_bp.post("/settings/backup")
def backup_instance():
    data_dir = request.environ["DATA_DIR"]
    try:
        create_backup(data_dir)
    except (BackupError, OSError) as error:
        return _render_settings_error(
            data_dir, f"Could not create backup: {error}", 500, section="backups"
        )
    return redirect("/settings?section=backups&backup=created")


@settings_bp.get("/settings/export")
def export_instance():
    data_dir = request.environ["DATA_DIR"]
    archive = tempfile.TemporaryFile()
    try:
        create_archive(data_dir, archive)
    except (BackupError, OSError) as error:
        archive.close()
        return _render_settings_error(
            data_dir, f"Could not export data: {error}", 500, section="backups"
        )
    archive.seek(0)
    return send_file(
        archive,
        mimetype="application/zip",
        as_attachment=True,
        download_name=archive_filename("codex-export"),
    )


@settings_bp.post("/settings/restore")
def restore_instance():
    data_dir = request.environ["DATA_DIR"]
    archive = request.files.get("archive")
    if archive is None or not archive.filename:
        return _render_settings_error(
            data_dir, "Choose a ZIP archive to restore.", section="backups"
        )
    try:
        restore_archive(data_dir, archive.stream)
    except (BackupError, OSError) as error:
        return _render_settings_error(
            data_dir, f"Could not restore data: {error}", section="backups"
        )

    access_settings = load_access_settings(data_dir)
    current_app.config["ACCESS_MODE"] = access_settings["access_mode"]
    current_app.config["ALLOWED_IPS"] = access_settings["allowed_ips"]
    current_app.config["BIND_HOST"] = bind_host_for_settings(access_settings)
    users = read_json(f"{data_dir}/users.json", document_type="users")
    current_app.config["SETUP_REQUIRED"] = (
        not access_settings["setup_complete"] or not users["users"]
    )
    return redirect("/settings?section=backups&restore=complete")


def _render_update_result(
    data_dir: str,
    *,
    success: str | None = None,
    error: str | None = None,
    update_status: Any = None,
):
    return render_template(
        "settings.html",
        **_settings_context(data_dir, active_section="updates"),
        success=success,
        error=error,
        update_status=update_status,
    )


@settings_bp.post("/settings/updates/check")
def check_updates_route():
    data_dir = request.environ["DATA_DIR"]
    repo_dir = Path(current_app.root_path).parent
    try:
        status = check_for_updates(repo_dir)
    except UpdateError as error:
        return _render_update_result(data_dir, error=str(error)), 400

    if status.update_available:
        message = f"Update {status.latest_commit[:12]} is available."
        if not status.working_tree_clean:
            message += " Local code changes must be resolved before installing."
    else:
        message = f"CODEX is up to date at {status.current_commit[:12]}."
    return _render_update_result(data_dir, success=message, update_status=status)


@settings_bp.post("/settings/updates/apply")
def apply_updates_route():
    data_dir = request.environ["DATA_DIR"]
    repo_dir = Path(current_app.root_path).parent
    try:
        result = apply_update(repo_dir, data_dir)
    except UpdateError as error:
        return _render_update_result(data_dir, error=str(error)), 400

    if result is None:
        return _render_update_result(data_dir, success="CODEX is already up to date.")
    return _render_update_result(
        data_dir,
        success=(
            f"Updated to {result.commit[:12]}. Verified data backup: "
            f"{result.backup_path}. Restart the script-mode app to load the update."
        ),
    )


def _form_variants(*, include_ids: bool = False):
    names = request.form.getlist("variant_name")
    multipliers = request.form.getlist("variant_multiplier")
    ids = request.form.getlist("variant_id") if include_ids else []
    variants = []
    for index, (name, multiplier) in enumerate(zip(names, multipliers)):
        if not name.strip():
            continue
        variant = {"name": name, "multiplier": float(multiplier or 1)}
        if include_ids and index < len(ids) and ids[index]:
            variant["id"] = ids[index]
        variants.append(variant)
    return variants


def _validated_preset_project_id(data_dir: str, raw_project_id: str) -> str:
    cleaned = raw_project_id.strip()
    if not cleaned:
        return ""
    user_id = get_active_user_id(data_dir, request.remote_addr)
    if user_id is None:
        raise PresetError("Create a user before assigning a non-default project")
    get_project(data_dir, user_id, cleaned)
    return cleaned


@settings_bp.post("/settings/presets")
def add_preset():
    data_dir = request.environ["DATA_DIR"]
    try:
        project_id = _validated_preset_project_id(
            data_dir, request.form.get("project_id", "")
        )
        create_preset(
            data_dir,
            request.form.get("name", ""),
            mode=request.form.get("mode", "formula"),
            usual_minutes=float(request.form.get("usual_minutes", 1)),
            effort_multiplier=float(request.form.get("effort_multiplier", 1)),
            manual_points=float(request.form.get("manual_points", 0)),
            project_id=project_id,
            variants=_form_variants(),
        )
    except (PresetError, ProjectError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/presets/<preset_id>")
def edit_preset(preset_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        project_id = _validated_preset_project_id(
            data_dir, request.form.get("project_id", "")
        )
        update_preset(
            data_dir,
            preset_id,
            request.form.get("name", ""),
            mode=request.form.get("mode", "formula"),
            usual_minutes=float(request.form.get("usual_minutes", 1)),
            effort_multiplier=float(request.form.get("effort_multiplier", 1)),
            manual_points=float(request.form.get("manual_points", 0)),
            project_id=project_id,
            variants=_form_variants(include_ids=True),
        )
    except (PresetError, ProjectError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/presets/<preset_id>/delete")
def delete_preset(preset_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        remove_preset(data_dir, preset_id)
    except PresetNotFoundError as error:
        abort(404, str(error))
    return settings_page_redirect()


def settings_page_redirect():
    return redirect("/settings?section=presets")
