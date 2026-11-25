"""Settings and preset routes."""

import tempfile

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
from codex.services.presets import (
    PresetError,
    PresetNotFoundError,
    create_folder,
    create_preset,
    delete_folder,
    list_presets,
    list_folders,
    rename_folder,
    remove_preset,
    update_preset,
)
from codex.services.projects import list_projects
from codex.services.todo_lists import list_lists
from codex.services.workspace import (
    get_active_user_id,
    get_blinders_settings,
    update_blinders_settings,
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


def _settings_context(data_dir: str) -> dict:
    presets = list_presets(data_dir)
    folders = list_folders(data_dir)
    user_id = get_active_user_id(data_dir, request.remote_addr)
    return {
        "presets": presets,
        "folders": folders,
        "folder_counts": {
            folder: sum(preset["section"] == folder for preset in presets)
            for folder in folders
        },
        "blinders_settings": get_blinders_settings(data_dir),
        "user_lists": list_lists(data_dir, user_id) if user_id else [],
        "user_projects": list_projects(data_dir, user_id) if user_id else [],
        "has_active_user": user_id is not None,
    }


@settings_bp.get("/settings")
def settings_page():
    data_dir = request.environ["DATA_DIR"]
    success = None
    if request.args.get("backup") == "created":
        success = "Backup created in data/backups."
    elif request.args.get("restore") == "complete":
        success = "Data restored. Restart the server to apply any network binding changes."
    elif request.args.get("blinders") == "saved":
        success = "Blinders settings saved."
    return render_template(
        "settings.html",
        **_settings_context(data_dir),
        success=success,
    )


def _render_settings_error(data_dir: str, message: str, status: int = 400):
    return render_template(
        "settings.html",
        **_settings_context(data_dir),
        error=message,
    ), status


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
    return redirect("/settings?blinders=saved")


@settings_bp.post("/settings/backup")
def backup_instance():
    data_dir = request.environ["DATA_DIR"]
    try:
        create_backup(data_dir)
    except (BackupError, OSError) as error:
        return _render_settings_error(data_dir, f"Could not create backup: {error}", 500)
    return redirect("/settings?backup=created")


@settings_bp.get("/settings/export")
def export_instance():
    data_dir = request.environ["DATA_DIR"]
    archive = tempfile.TemporaryFile()
    try:
        create_archive(data_dir, archive)
    except (BackupError, OSError) as error:
        archive.close()
        return _render_settings_error(data_dir, f"Could not export data: {error}", 500)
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
        return _render_settings_error(data_dir, "Choose a ZIP archive to restore.")
    try:
        restore_archive(data_dir, archive.stream)
    except (BackupError, OSError) as error:
        return _render_settings_error(data_dir, f"Could not restore data: {error}")

    access_settings = load_access_settings(data_dir)
    current_app.config["ACCESS_MODE"] = access_settings["access_mode"]
    current_app.config["ALLOWED_IPS"] = access_settings["allowed_ips"]
    current_app.config["BIND_HOST"] = bind_host_for_settings(access_settings)
    users = read_json(f"{data_dir}/users.json", document_type="users")
    current_app.config["SETUP_REQUIRED"] = (
        not access_settings["setup_complete"] or not users["users"]
    )
    return redirect("/settings?restore=complete")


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
        return _render_settings_error(data_dir, str(error))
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
        return _render_settings_error(data_dir, str(error))
    return settings_page_redirect()


@settings_bp.post("/settings/folders")
def add_folder():
    data_dir = request.environ["DATA_DIR"]
    try:
        create_folder(data_dir, request.form.get("name", ""))
    except PresetError as error:
        return _render_settings_error(data_dir, str(error))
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
        return _render_settings_error(data_dir, str(error))
    return settings_page_redirect()


@settings_bp.post("/settings/folders/delete")
def remove_folder():
    data_dir = request.environ["DATA_DIR"]
    try:
        delete_folder(data_dir, request.form.get("folder_name", ""))
    except PresetError as error:
        return _render_settings_error(data_dir, str(error))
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
    return redirect("/settings")
