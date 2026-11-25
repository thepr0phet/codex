"""Settings and preset routes."""

import tempfile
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
from codex.services.dashboards import list_dashboards
from codex.services.presets import (
    PresetError,
    PresetNotFoundError,
    create_folder,
    create_preset,
    delete_folder,
    list_folders,
    list_presets,
    remove_preset,
    rename_folder,
    update_preset,
)
from codex.services.projects import get_default_project_id, list_projects
from codex.services.todo_lists import ALL_TASKS_ID, get_list, list_lists
from codex.services.users import UserNotFoundError, list_users
from codex.services.workspace import (
    InstanceSettingsError,
    get_active_user_id,
    get_blinders_settings,
    get_instance_settings,
    get_profile_settings,
    set_ip_user_mapping,
    update_access_settings,
    update_blinders_settings,
    update_matching_feedback_settings,
    update_sanity_check_settings,
    update_setup_complete,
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
    "lists-dashboards",
    "blinders",
    "presets",
    "matching",
    "sanity-check",
    "access",
    "backups",
}


def _active_section(requested: str | None = None) -> str:
    candidate = (requested or request.args.get("section", "general")).strip()
    return candidate if candidate in SETTINGS_SECTIONS else "general"


def _list_settings_items(
    data_dir: str,
    user_id: str | None,
    *,
    blinders_settings: dict[str, Any],
    visibility: dict[str, Any],
    projects: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if user_id is None:
        return []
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
            "mapping_enabled": all_doc.get("mapping_enabled", True),
            "status_buttons_enabled": all_doc.get("status_buttons_enabled", True),
            "notes_enabled": all_doc.get("notes_enabled", False),
            "link_enabled": all_doc.get("link_enabled", False),
            "tags_enabled": all_doc.get("tags_enabled", False),
            "attributes_enabled": all_doc.get("attributes_enabled", False),
            "list_filter": {},
            "selected_project_id": default_project_id,
        }
    ]
    for todo_list in list_lists(data_dir, user_id):
        filter_rule = todo_list.get("filter", {})
        selected_project_id = todo_list.get("default_project_id") or (
            filter_rule.get("value", "")
            if filter_rule.get("field") == "project_id"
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
                "mapping_enabled": todo_list.get("mapping_enabled", True),
                "status_buttons_enabled": todo_list.get("status_buttons_enabled", True),
                "notes_enabled": todo_list.get("notes_enabled", False),
                "link_enabled": todo_list.get("link_enabled", False),
                "tags_enabled": todo_list.get("tags_enabled", False),
                "attributes_enabled": todo_list.get("attributes_enabled", False),
                "list_filter": filter_rule,
                "selected_project_id": selected_project_id,
            }
        )
    return items


def _settings_context(data_dir: str, *, active_section: str = "general") -> dict:
    presets = list_presets(data_dir)
    folders = list_folders(data_dir)
    user_id = get_active_user_id(data_dir, request.remote_addr)
    instance_settings = get_instance_settings(data_dir)
    blinders_settings = instance_settings["blinders"]
    visibility = get_profile_settings(data_dir, user_id)
    user_lists = list_lists(data_dir, user_id) if user_id else []
    user_projects = list_projects(data_dir, user_id) if user_id else []
    user_dashboards = list_dashboards(data_dir, user_id) if user_id else []
    users = list_users(data_dir)
    users_by_id = {user["id"]: user["display_name"] for user in users}
    list_items = _list_settings_items(
        data_dir,
        user_id,
        blinders_settings=blinders_settings,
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
    return {
        "active_section": active_section,
        "presets": presets,
        "folders": folders,
        "folder_counts": {
            folder: sum(preset["section"] == folder for preset in presets)
            for folder in folders
        },
        "blinders_settings": blinders_settings,
        "instance_settings": instance_settings,
        "allowed_ips_text": "\n".join(instance_settings["allowed_ips"]),
        "users_by_id": users_by_id,
        "user_lists": user_lists,
        "user_projects": user_projects,
        "projects": user_projects,
        "list_settings_items": list_items,
        "dashboard_settings_items": dashboard_items,
        "has_active_user": user_id is not None,
        "data_dir_path": str(data_dir),
        "bind_host": current_app.config.get("BIND_HOST", "127.0.0.1"),
        "presets_schema_version": read_json(f"{data_dir}/presets.json").get(
            "schema_version", 4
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
        success = "Blinders settings saved."
    elif saved == "access":
        section = "access"
        success = "Access settings saved. Restart the server to apply host binding changes."
    elif saved == "sanity-check":
        section = "sanity-check"
        success = "Sanity check settings saved."
    elif saved == "matching":
        section = "matching"
        success = "Matching, completion, and feedback settings saved."
    elif saved == "setup":
        section = "general"
        success = "Setup status updated."
    elif saved == "ip-users":
        section = "general"
        success = "IP-to-user mapping updated."
    return render_template(
        "settings.html",
        **_settings_context(data_dir, active_section=section),
        success=success,
    )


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


@settings_bp.post("/settings/blinders")
def save_blinders_settings():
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
    update_blinders_settings(
        data_dir,
        enabled=enabled,
        allowed_list_ids=allowed_list_ids,
        managed_list_ids=managed_list_ids,
        allowed_project_ids=allowed_project_ids,
        managed_project_ids=managed_project_ids,
    )
    return redirect("/settings?section=blinders&blinders=saved")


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


@settings_bp.post("/settings/access")
def save_access_settings():
    data_dir = request.environ["DATA_DIR"]
    raw_ips = request.form.get("allowed_ips", "")
    allowed_ips = raw_ips.replace(",", "\n").splitlines()
    try:
        updated = update_access_settings(
            data_dir,
            access_mode=request.form.get("access_mode", "host_only"),
            allowed_ips=allowed_ips,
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


@settings_bp.post("/settings/presets")
def add_preset():
    data_dir = request.environ["DATA_DIR"]
    try:
        create_preset(
            data_dir,
            request.form.get("name", ""),
            mode=request.form.get("mode", "formula"),
            usual_minutes=float(request.form.get("usual_minutes", 1)),
            effort_multiplier=float(request.form.get("effort_multiplier", 1)),
            manual_points=float(request.form.get("manual_points", 0)),
            section=request.form.get("section", "General"),
            variants=_form_variants(),
        )
    except (PresetError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/presets/<preset_id>")
def edit_preset(preset_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        update_preset(
            data_dir,
            preset_id,
            request.form.get("name", ""),
            mode=request.form.get("mode", "formula"),
            usual_minutes=float(request.form.get("usual_minutes", 1)),
            effort_multiplier=float(request.form.get("effort_multiplier", 1)),
            manual_points=float(request.form.get("manual_points", 0)),
            section=request.form.get("section", "General"),
            variants=_form_variants(include_ids=True),
        )
    except (PresetError, ValueError) as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/folders")
def add_folder():
    data_dir = request.environ["DATA_DIR"]
    try:
        create_folder(data_dir, request.form.get("name", ""))
    except PresetError as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/folders/rename")
def edit_folder():
    data_dir = request.environ["DATA_DIR"]
    try:
        rename_folder(
            data_dir,
            request.form.get("folder_name", ""),
            request.form.get("new_name", ""),
        )
    except PresetError as error:
        return _render_settings_error(data_dir, str(error), section="presets")
    return settings_page_redirect()


@settings_bp.post("/settings/folders/delete")
def remove_folder():
    data_dir = request.environ["DATA_DIR"]
    try:
        delete_folder(data_dir, request.form.get("folder_name", ""))
    except PresetError as error:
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
