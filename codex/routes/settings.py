"""Settings and preset routes."""

from flask import Blueprint, abort, redirect, render_template, request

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


settings_bp = Blueprint("settings", __name__)


@settings_bp.get("/settings")
def settings_page():
    data_dir = request.environ["DATA_DIR"]
    presets = list_presets(data_dir)
    return render_template(
        "settings.html",
        presets=presets,
        folders=list_folders(data_dir),
        folder_counts={
            folder: sum(preset["section"] == folder for preset in presets)
            for folder in list_folders(data_dir)
        },
    )


def _render_settings_error(data_dir: str, message: str, status: int = 400):
    presets = list_presets(data_dir)
    folders = list_folders(data_dir)
    return render_template(
        "settings.html",
        presets=presets,
        folders=folders,
        folder_counts={
            folder: sum(preset["section"] == folder for preset in presets)
            for folder in folders
        },
        error=message,
    ), status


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
            base_value=float(request.form.get("base_value", 1)),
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
            base_value=float(request.form.get("base_value", 1)),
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
