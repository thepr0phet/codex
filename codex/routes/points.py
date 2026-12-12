"""Points logging routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.points import (
    PointsError,
    delete_points_entry,
    edit_points_entry,
    list_points_entries,
    log_points_entry,
)
from codex.services.presets import (
    PresetError,
    calculate_preset_points,
    group_presets_by_project,
    list_presets,
)
from codex.services.projects import list_projects
from codex.services.task_schedules import list_time_based_activity
from codex.services.workspace import get_active_user_id, get_instance_settings


points_bp = Blueprint("points", __name__)


def _data():
    return request.environ["DATA_DIR"]


def _user_id():
    return get_active_user_id(_data(), request.remote_addr)


def _render_points(error: str | None = None, status: int = 200):
    user_id = _user_id()
    instance_settings = get_instance_settings(_data())
    presets = list_presets(_data())
    projects = list_projects(_data(), user_id) if user_id else []
    entries = [
        row
        for row in list_points_entries(_data())
        if row["user_id"] == user_id
    ] if user_id else []
    activity_schedules = (
        list_time_based_activity(_data(), user_id)
        if user_id
        else {"scheduled_tasks": [], "generated_tasks": [], "recurring_schedules": []}
    )
    return render_template(
        "points.html",
        presets=presets,
        preset_groups=group_presets_by_project(presets, projects),
        entries=entries,
        user_id=user_id,
        activity_scheduled_tasks=activity_schedules["scheduled_tasks"],
        activity_generated_tasks=activity_schedules["generated_tasks"],
        activity_recurring_schedules=activity_schedules["recurring_schedules"],
        log_sound_enabled=instance_settings["log_sound_enabled"],
        log_animation_delay_ms=instance_settings["log_animation_delay_ms"],
        error=error,
    ), status


@points_bp.get("/points")
def points_page():
    return _render_points()


@points_bp.post("/points")
def add_points():
    user_id = _user_id()
    if user_id is None:
        abort(400, "Create a user before logging points")

    try:
        preset_id = request.form.get("preset_id", "")
        time_value = request.form.get("time_spent_minutes", "").strip()
        minutes = float(time_value) if time_value else None
        if minutes is not None and minutes < 0:
            raise PointsError("Time spent must be a non-negative number")

        preset = next(
            (item for item in list_presets(_data()) if item["id"] == preset_id),
            None,
        ) if preset_id else None
        if preset_id and preset is None:
            raise PresetError("Selected preset does not exist")

        if preset:
            variant_id = request.form.get("variant_id", "")
            variant = next(
                (item for item in preset["variants"] if item["id"] == variant_id),
                None,
            ) if variant_id else None
            if variant_id and variant is None:
                raise PresetError("Selected variant does not exist")
            manual_value = request.form.get("manual_points", "").strip()
            points = calculate_preset_points(
                preset,
                variant_id=variant_id or None,
                time_spent_minutes=minutes,
                manual_points=float(manual_value) if manual_value else None,
            )
            task_name = request.form.get("task_name", "").strip() or preset["name"]
            source = "preset"
            variant_name = variant["name"] if variant else ""
        else:
            task_name = request.form.get("task_name", "")
            points = request.form.get("manual_points", "")
            source = "manual"
            variant_name = ""

        entry = log_points_entry(
            _data(),
            user_id=user_id,
            task_name=task_name,
            points=points,
            source=source,
            preset_id=preset["id"] if preset else "",
            variant=variant_name,
            time_spent_minutes=(
                time_value
                if time_value
                else (
                    preset["usual_minutes"]
                    if preset and preset["mode"] == "formula"
                    else ""
                )
            ),
        )
    except (PointsError, PresetError, ValueError) as error:
        return _render_points(str(error), 400)
    return redirect(f"/points?logged={entry['entry_id']}")


@points_bp.post("/points/<entry_id>/edit")
def update_points(entry_id: str):
    user_id = _user_id()
    if user_id is None:
        abort(400, "No active user")
    try:
        edit_points_entry(
            _data(),
            entry_id,
            user_id=user_id,
            task_name=request.form.get("task_name", ""),
            points=request.form.get("points", ""),
            time_spent_minutes=request.form.get("time_spent_minutes", ""),
        )
    except PointsError as error:
        abort(400, str(error))
    return redirect("/points")


@points_bp.post("/points/<entry_id>/delete")
def remove_points(entry_id: str):
    user_id = _user_id()
    if user_id is None:
        abort(400, "No active user")
    try:
        delete_points_entry(_data(), entry_id, user_id=user_id)
    except PointsError as error:
        abort(400, str(error))
    return redirect("/points")
