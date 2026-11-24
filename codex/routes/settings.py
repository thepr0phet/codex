"""Settings and preset routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.presets import (
    PresetError,
    PresetNotFoundError,
    calculate_preset_points,
    create_preset,
    list_presets,
    remove_preset,
)


settings_bp = Blueprint("settings", __name__)


@settings_bp.get("/settings")
def settings_page():
    data_dir = request.environ["DATA_DIR"]
    presets = list_presets(data_dir)
    return render_template("settings.html", presets=presets)


@settings_bp.post("/settings/presets")
def add_preset():
    data_dir = request.environ["DATA_DIR"]
    try:
        variants = []
        variant_names = request.form.getlist("variant_name")
        variant_multipliers = request.form.getlist("variant_multiplier")
        for name, multiplier in zip(variant_names, variant_multipliers):
            if name.strip():
                variants.append({"name": name, "multiplier": float(multiplier or 1)})

        create_preset(
            data_dir,
            request.form.get("name", ""),
            mode=request.form.get("mode", "formula"),
            base_value=float(request.form.get("base_value", 1)),
            effort_multiplier=float(request.form.get("effort_multiplier", 1)),
            manual_points=float(request.form.get("manual_points", 0)),
            section=request.form.get("section", "General"),
            variants=variants,
        )
    except (PresetError, ValueError) as error:
        return render_template(
            "settings.html",
            presets=list_presets(data_dir),
            error=str(error),
        ), 400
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
