"""Per-user workspace navigation and visibility helpers."""

import ipaddress
import math
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from codex.services.criticality import (
    CriticalityError,
    default_criticality_levels,
    normalize_criticality_levels,
)
from codex.services.task_status import (
    TaskStatusError,
    default_task_status_levels,
    normalize_task_status_levels,
)
from codex.services.users import UserNotFoundError, list_users
from codex.storage.json_store import read_json, update_json


class InstanceSettingsError(ValueError):
    """Raised when an instance-wide setting update is invalid."""


THEME_PRESETS: dict[str, dict[str, str]] = {
    "legacy": {
        "background": "#f4f6f8",
        "surface": "#ffffff",
        "text": "#18212b",
        "muted": "#697789",
        "primary": "#2468d3",
        "accent": "#9dc1ff",
        "nav": "#18212b",
        "nav_text": "#ffffff",
        "border": "#d9e0e7",
    },
    "coastal": {
        "background": "#eef7f8",
        "surface": "#ffffff",
        "text": "#16343a",
        "muted": "#58757a",
        "primary": "#087f8c",
        "accent": "#55c2cb",
        "nav": "#164e63",
        "nav_text": "#ffffff",
        "border": "#bed8dc",
    },
    "forest": {
        "background": "#f1f5ed",
        "surface": "#fffefa",
        "text": "#243226",
        "muted": "#667565",
        "primary": "#477a48",
        "accent": "#a8c77a",
        "nav": "#2f4a32",
        "nav_text": "#ffffff",
        "border": "#cad8c4",
    },
    "sunset": {
        "background": "#fbf4ef",
        "surface": "#fffaf7",
        "text": "#432e32",
        "muted": "#80666a",
        "primary": "#b84a3a",
        "accent": "#efaa74",
        "nav": "#5b3742",
        "nav_text": "#fffaf7",
        "border": "#dec9c0",
    },
    "midnight": {
        "background": "#111827",
        "surface": "#1f2937",
        "text": "#f3f4f6",
        "muted": "#aab4c3",
        "primary": "#60a5fa",
        "accent": "#93c5fd",
        "nav": "#0b1220",
        "nav_text": "#f8fafc",
        "border": "#374151",
    },
}

THEME_FONT_STACKS: dict[str, str] = {
    "system": 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    "humanist": 'Candara, "Trebuchet MS", "Segoe UI", sans-serif',
    "rounded": 'Avenir, "Century Gothic", "Trebuchet MS", sans-serif',
    "serif": 'Georgia, "Times New Roman", serif',
    "mono": '"SFMono-Regular", Consolas, "Liberation Mono", monospace',
}

THEME_PRESET_FONTS = {
    "coastal": "humanist",
    "forest": "rounded",
    "sunset": "serif",
    "midnight": "mono",
}
THEME_BUTTON_STYLES = {"rounded", "square", "pill"}
THEME_BORDER_STYLES = {"solid", "dashed", "dotted", "none"}
THEME_BORDER_STRENGTHS = {"thin", "medium", "strong"}


def _valid_theme_color(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 7 and value.startswith("#") and all(
        char in "0123456789abcdefABCDEF" for char in value[1:]
    )


def normalize_theme_settings(settings: dict[str, Any]) -> dict[str, Any]:
    preset = settings.get("preset", "legacy")
    if not isinstance(preset, str) or preset not in (*THEME_PRESETS.keys(), "custom"):
        preset = "legacy"
    custom = settings.get("custom", {})
    if not isinstance(custom, dict):
        custom = {}
    custom_normalized = {}
    legacy_custom = THEME_PRESETS["legacy"]
    for key, fallback in legacy_custom.items():
        value = custom.get(key, fallback)
        custom_normalized[key] = value if _valid_theme_color(value) else fallback

    font = settings.get("font", "system")
    if not isinstance(font, str) or font not in THEME_FONT_STACKS:
        font = "system"
    button = settings.get("button_style", "rounded")
    if not isinstance(button, str) or button not in THEME_BUTTON_STYLES:
        button = "rounded"
    border_style = settings.get("border_style", "solid")
    if not isinstance(border_style, str) or border_style not in THEME_BORDER_STYLES:
        border_style = "solid"
    if preset != "custom" and border_style == "none":
        border_style = "solid"
    border_strength = settings.get("border_strength", "thin")
    if not isinstance(border_strength, str) or border_strength not in THEME_BORDER_STRENGTHS:
        border_strength = "thin"
    border_color = (
        custom_normalized["border"]
        if preset == "custom"
        else THEME_PRESETS[preset]["border"]
    )
    return {
        "preset": preset,
        "custom": custom_normalized,
        "font": font,
        "button_style": button,
        "border_style": border_style,
        "border_color": border_color,
        "border_strength": border_strength,
    }


def _normalize_saved_themes(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    saved_themes = []
    seen_ids = set()
    seen_names = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        theme_id = item.get("id")
        name = item.get("name")
        theme_data = item.get("theme")
        if (
            not isinstance(theme_id, str)
            or not isinstance(name, str)
            or not isinstance(theme_data, dict)
        ):
            continue
        try:
            if str(UUID(theme_id)) != theme_id:
                continue
        except ValueError:
            continue
        name = name.strip()
        normalized_name = name.casefold()
        if (
            not name
            or len(name) > 40
            or normalized_name in seen_names
            or theme_id in seen_ids
            or any(ord(char) < 32 for char in name)
        ):
            continue
        theme = normalize_theme_settings(theme_data)
        theme["preset"] = "custom"
        theme.pop("saved_theme_id", None)
        saved_themes.append({"id": theme_id, "name": name, "theme": theme})
        seen_ids.add(theme_id)
        seen_names.add(normalized_name)
    return saved_themes


def get_profile_saved_themes(
    data_dir: str | Path,
    user_id: str | None,
) -> list[dict[str, Any]]:
    if user_id is None:
        return []
    settings = read_json(Path(data_dir) / "users" / user_id / "settings.json")
    return _normalize_saved_themes(settings.get("saved_themes"))


def get_profile_theme(data_dir: str | Path, user_id: str | None) -> dict[str, Any]:
    if user_id is None:
        return normalize_theme_settings({"preset": "legacy"})
    settings = read_json(Path(data_dir) / "users" / user_id / "settings.json")
    raw = settings.get("theme", {})
    if not isinstance(raw, dict):
        raw = {}
    saved_theme_id = raw.get("saved_theme_id")
    if isinstance(saved_theme_id, str):
        saved_theme = next(
            (
                item for item in _normalize_saved_themes(settings.get("saved_themes"))
                if item["id"] == saved_theme_id
            ),
            None,
        )
        if saved_theme:
            theme = dict(saved_theme["theme"])
            theme["saved_theme_id"] = saved_theme_id
            return theme
    return normalize_theme_settings(raw)


def set_profile_theme(
    data_dir: str | Path,
    user_id: str,
    *,
    preset: str,
    custom: dict[str, str],
    font: str,
    button_style: str,
    border_style: str,
    border_strength: str,
    saved_theme_id: str | None = None,
    save_as_name: str | None = None,
) -> dict[str, Any]:
    if not isinstance(preset, str) or preset not in (*THEME_PRESETS.keys(), "custom"):
        raise ValueError("Unknown theme preset")
    if not isinstance(font, str) or font not in THEME_FONT_STACKS:
        raise ValueError("Unknown font stack")
    if not isinstance(button_style, str) or button_style not in THEME_BUTTON_STYLES:
        raise ValueError("Unknown button style")
    if not isinstance(border_style, str) or border_style not in THEME_BORDER_STYLES:
        raise ValueError("Unknown border style")
    if preset != "custom" and border_style == "none":
        raise ValueError("Border style None is only available for the Custom theme")
    if not isinstance(border_strength, str) or border_strength not in THEME_BORDER_STRENGTHS:
        raise ValueError("Unknown border strength")
    if not isinstance(custom, dict):
        raise ValueError("Custom theme settings are invalid")
    for key, value in custom.items():
        if key not in THEME_PRESETS["legacy"] or not _valid_theme_color(value):
            raise ValueError("Custom theme colors must be valid six-digit hex colors")
    theme = normalize_theme_settings({
        "preset": preset,
        "custom": custom,
        "font": font,
        "button_style": button_style,
        "border_style": border_style,
        "border_strength": border_strength,
    })
    if saved_theme_id is not None and (
        not isinstance(saved_theme_id, str)
        or not saved_theme_id
        or preset != "custom"
    ):
        raise ValueError("The selected saved theme is invalid")
    if save_as_name is not None:
        if preset != "custom" or not isinstance(save_as_name, str):
            raise ValueError("Only a Custom theme can be saved with a name")
        save_as_name = save_as_name.strip()
        if (
            not save_as_name
            or len(save_as_name) > 40
            or any(ord(char) < 32 for char in save_as_name)
        ):
            raise ValueError("Theme names must be 1–40 characters")
        if save_as_name.casefold() in {name.casefold() for name in THEME_PRESETS}:
            raise ValueError("Saved theme names cannot use a built-in theme name")
    new_saved_theme_id = str(uuid4()) if save_as_name is not None else None
    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        saved_themes = _normalize_saved_themes(settings.get("saved_themes"))
        active_theme_id = saved_theme_id or new_saved_theme_id
        if save_as_name is not None:
            if any(
                item["name"].casefold() == save_as_name.casefold()
                for item in saved_themes
            ):
                raise ValueError("A saved theme with that name already exists")
            saved_themes.append({
                "id": new_saved_theme_id,
                "name": save_as_name,
                "theme": theme,
            })
        elif saved_theme_id is not None:
            saved_theme = next(
                (item for item in saved_themes if item["id"] == saved_theme_id),
                None,
            )
            if saved_theme is None:
                raise ValueError("The selected saved theme no longer exists")
            saved_theme["theme"] = theme
        settings["saved_themes"] = saved_themes
        current_theme = dict(theme)
        if active_theme_id:
            current_theme["saved_theme_id"] = active_theme_id
        settings["theme"] = current_theme
        return settings

    update_json(path, update)
    if save_as_name is not None:
        theme["saved_theme_id"] = new_saved_theme_id
    elif saved_theme_id is not None:
        theme["saved_theme_id"] = saved_theme_id
    return theme


def delete_profile_saved_theme(
    data_dir: str | Path,
    user_id: str,
    theme_id: str,
) -> None:
    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        saved_themes = _normalize_saved_themes(settings.get("saved_themes"))
        remaining_themes = [
            item for item in saved_themes if item["id"] != theme_id
        ]
        if len(remaining_themes) == len(saved_themes):
            raise ValueError("The selected saved theme no longer exists")
        settings["saved_themes"] = remaining_themes
        current_theme = settings.get("theme")
        if (
            isinstance(current_theme, dict)
            and current_theme.get("saved_theme_id") == theme_id
        ):
            current_theme.pop("saved_theme_id", None)
        return settings

    update_json(path, update)


def get_active_user_id(data_dir: str | Path, remote_addr: str | None = None) -> str | None:
    users = list_users(data_dir)
    if remote_addr:
        settings = read_json(Path(data_dir) / "settings.json")
        user_id = settings.get("ip_users", {}).get(remote_addr)
        if any(user["id"] == user_id for user in users):
            return user_id
    return users[0]["id"] if users else None


def get_profile_settings(data_dir: str | Path, user_id: str | None) -> dict[str, Any]:
    if user_id is None:
        return {
            "hidden_lists": [],
            "hidden_dashboards": [],
            "top_nav_divider_enabled": False,
            "top_nav_order": [],
            "show_assets_in_top_bar": True,
            "show_log_points_in_top_bar": True,
            "show_time_based_tasks_in_top_bar": False,
            "show_point_balances_in_top_bar": False,
            "show_settings_in_top_bar": True,
            "hidden_all_tasks": False,
            "all_tasks_mapping_enabled": True,
            "all_tasks_status_buttons_enabled": True,
            "all_tasks_notes_enabled": False,
            "all_tasks_link_enabled": False,
            "all_tasks_tags_enabled": False,
            "all_tasks_attributes_enabled": False,
            "all_tasks_task_user_filter_enabled": False,
            "all_tasks_task_user_ids": [],
            "theme": normalize_theme_settings({"preset": "legacy"}),
        }
    path = Path(data_dir) / "users" / user_id / "settings.json"
    settings = read_json(path)
    return {
        "hidden_lists": list(settings.get("hidden_lists", [])),
        "hidden_dashboards": list(settings.get("hidden_dashboards", [])),
        "top_nav_divider_enabled": bool(settings.get("top_nav_divider_enabled", False)),
        "top_nav_order": [
            item for item in settings.get("top_nav_order", [])
            if isinstance(item, str)
        ],
        "show_assets_in_top_bar": bool(
            settings.get("show_assets_in_top_bar", False)
        ),
        "show_log_points_in_top_bar": bool(
            settings.get("show_log_points_in_top_bar", False)
        ),
        "show_time_based_tasks_in_top_bar": bool(
            settings.get("show_time_based_tasks_in_top_bar", False)
        ),
        "show_point_balances_in_top_bar": bool(
            settings.get("show_point_balances_in_top_bar", False)
        ),
        "show_settings_in_top_bar": bool(
            settings.get("show_settings_in_top_bar", False)
        ),
        "hidden_all_tasks": bool(settings.get("hidden_all_tasks", False)),
        "all_tasks_mapping_enabled": bool(
            settings.get("all_tasks_mapping_enabled", True)
        ),
        "all_tasks_status_buttons_enabled": bool(
            settings.get("all_tasks_status_buttons_enabled", True)
        ),
        "all_tasks_notes_enabled": bool(
            settings.get("all_tasks_notes_enabled", False)
        ),
        "all_tasks_link_enabled": bool(
            settings.get("all_tasks_link_enabled", False)
        ),
        "all_tasks_tags_enabled": bool(settings.get("all_tasks_tags_enabled", False)),
        "all_tasks_attributes_enabled": bool(
            settings.get("all_tasks_attributes_enabled", False)
        ),
        "all_tasks_task_user_filter_enabled": bool(
            settings.get("all_tasks_task_user_filter_enabled", False)
        ),
        "all_tasks_task_user_ids": [
            item
            for item in settings.get("all_tasks_task_user_ids", [])
            if isinstance(item, str)
        ],
        "theme": get_profile_theme(data_dir, user_id),
    }


def set_profile_navigation(
    data_dir: str | Path,
    user_id: str,
    *,
    divider_enabled: bool,
    item_order: list[str],
    valid_item_order: list[str],
    show_assets_in_top_bar: bool,
    show_log_points_in_top_bar: bool,
    show_time_based_tasks_in_top_bar: bool,
    show_point_balances_in_top_bar: bool,
    show_settings_in_top_bar: bool,
) -> None:
    if type(divider_enabled) is not bool:
        raise ValueError("Navigation divider setting must be a boolean")
    if any(
        type(value) is not bool
        for value in (
            show_assets_in_top_bar,
            show_log_points_in_top_bar,
            show_time_based_tasks_in_top_bar,
            show_point_balances_in_top_bar,
            show_settings_in_top_bar,
        )
    ):
        raise ValueError("Navigation link settings must be booleans")
    valid_ids = set(valid_item_order)
    submitted: list[str] = []
    for item_id in item_order:
        if isinstance(item_id, str) and item_id in valid_ids and item_id not in submitted:
            submitted.append(item_id)

    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        existing = settings.get("top_nav_order", [])
        if not isinstance(existing, list):
            existing = []
        existing = [item for item in existing if isinstance(item, str)]
        order = list(submitted)
        order.extend(
            item_id
            for item_id in existing
            if item_id in valid_ids and item_id not in order
        )
        order.extend(item_id for item_id in valid_item_order if item_id not in order)
        settings["top_nav_divider_enabled"] = divider_enabled
        settings["top_nav_order"] = order
        settings["show_assets_in_top_bar"] = show_assets_in_top_bar
        settings["show_log_points_in_top_bar"] = show_log_points_in_top_bar
        settings["show_time_based_tasks_in_top_bar"] = (
            show_time_based_tasks_in_top_bar
        )
        settings["show_point_balances_in_top_bar"] = show_point_balances_in_top_bar
        settings["show_settings_in_top_bar"] = show_settings_in_top_bar
        return settings

    update_json(path, update)


def set_profile_visibility(
    data_dir: str | Path,
    user_id: str,
    *,
    kind: str,
    item_id: str,
    hidden: bool,
) -> None:
    if kind not in {"lists", "dashboards"}:
        raise ValueError("kind must be lists or dashboards")

    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        key = f"hidden_{kind}"
        hidden_items = set(settings.get(key, []))
        if hidden:
            hidden_items.add(item_id)
        else:
            hidden_items.discard(item_id)
        settings[key] = sorted(hidden_items)
        return settings

    update_json(path, update)


def set_all_tasks_visibility(
    data_dir: str | Path,
    user_id: str,
    hidden: bool,
) -> None:
    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        settings["hidden_all_tasks"] = hidden
        return settings

    update_json(path, update)


def set_all_tasks_view_setting(
    data_dir: str | Path,
    user_id: str,
    *,
    setting: str,
    enabled: bool,
) -> None:
    if setting not in {
        "mapping_enabled",
        "status_buttons_enabled",
        "notes_enabled",
        "link_enabled",
        "tags_enabled",
        "attributes_enabled",
    }:
        raise ValueError("Unsupported All Tasks setting")
    if type(enabled) is not bool:
        raise ValueError("All Tasks setting must be a boolean")

    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        settings[f"all_tasks_{setting}"] = enabled
        return settings

    update_json(path, update)


def set_all_tasks_task_users(
    data_dir: str | Path,
    user_id: str,
    *,
    filter_enabled: bool,
    user_ids: list[str],
) -> None:
    if type(filter_enabled) is not bool:
        raise ValueError("Task user filter must be a boolean")
    valid_user_ids = {user["id"] for user in list_users(data_dir)}
    cleaned_user_ids = list(dict.fromkeys(
        selected_id
        for selected_id in user_ids
        if isinstance(selected_id, str) and selected_id in valid_user_ids
    ))
    if len(cleaned_user_ids) != len(user_ids):
        raise ValueError("One or more selected users do not exist")

    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        settings["all_tasks_task_user_filter_enabled"] = filter_enabled
        settings["all_tasks_task_user_ids"] = cleaned_user_ids
        return settings

    update_json(path, update)


SCOPED_FEATURES: dict[str, bool] = {
    "blinders": True,
    "task_assignment": True,
    "task_criticality": False,
    "task_status": True,
}


def _validate_scoped_feature(feature: str) -> bool:
    if feature not in SCOPED_FEATURES:
        raise ValueError(f"Unknown scoped feature: {feature}")
    return SCOPED_FEATURES[feature]


def _normalize_scoped_feature_settings(
    raw: Any,
    *,
    default_enabled: bool,
    feature: str = "",
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        result: dict[str, Any] = {
            "enabled": default_enabled,
            "disabled_list_ids": [],
            "disabled_project_ids": [],
        }
        if feature == "task_criticality":
            result["levels"] = default_criticality_levels()
        if feature == "task_status":
            result["levels"] = default_task_status_levels()
        return result
    result = {
        "enabled": bool(raw.get("enabled", default_enabled)),
        "disabled_list_ids": sorted(
            {
                item
                for item in raw.get("disabled_list_ids", [])
                if isinstance(item, str) and item
            }
        ),
        "disabled_project_ids": sorted(
            {
                item
                for item in raw.get("disabled_project_ids", [])
                if isinstance(item, str) and item
            }
        ),
    }
    if feature == "task_criticality":
        raw_levels = raw.get("levels")
        result["levels"] = (
            normalize_criticality_levels(raw_levels)
            if raw_levels is not None
            else default_criticality_levels()
        )
    if feature == "task_status":
        raw_levels = raw.get("levels")
        result["levels"] = (
            normalize_task_status_levels(raw_levels)
            if raw_levels is not None
            else default_task_status_levels()
        )
    return result


def get_scoped_feature_settings(data_dir: str | Path, feature: str) -> dict[str, Any]:
    """Return instance-wide availability and disabled list/project IDs for a scoped feature."""
    default_enabled = _validate_scoped_feature(feature)
    settings = read_json(Path(data_dir) / "settings.json")
    return _normalize_scoped_feature_settings(
        settings.get(feature),
        default_enabled=default_enabled,
        feature=feature,
    )


def update_scoped_feature_settings(
    data_dir: str | Path,
    feature: str,
    *,
    enabled: bool,
    allowed_list_ids: set[str] | None = None,
    managed_list_ids: set[str] | None = None,
    allowed_project_ids: set[str] | None = None,
    managed_project_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Atomically update instance availability and per-list/project exclusions for a feature."""
    default_enabled = _validate_scoped_feature(feature)
    if type(enabled) is not bool:
        raise ValueError(f"{feature} enabled setting must be a boolean")

    path = Path(data_dir) / "settings.json"
    result: dict[str, Any] = {}

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_scoped_feature_settings(
            settings.get(feature),
            default_enabled=default_enabled,
            feature=feature,
        )
        disabled_lists = set(current["disabled_list_ids"])
        if managed_list_ids is not None:
            allowed_lists = (allowed_list_ids or set()) & managed_list_ids
            disabled_lists -= managed_list_ids
            disabled_lists |= managed_list_ids - allowed_lists

        disabled_projects = set(current["disabled_project_ids"])
        if managed_project_ids is not None:
            allowed_projects = (allowed_project_ids or set()) & managed_project_ids
            disabled_projects -= managed_project_ids
            disabled_projects |= managed_project_ids - allowed_projects

        updated: dict[str, Any] = {
            **current,
            "enabled": enabled,
            "disabled_list_ids": sorted(disabled_lists),
            "disabled_project_ids": sorted(disabled_projects),
        }
        settings[feature] = updated
        result.update(updated)
        return settings

    update_json(path, apply, document_type="settings")
    return result


def set_scoped_feature_scope_enabled(
    data_dir: str | Path,
    feature: str,
    *,
    scope: str,
    target_id: str,
    enabled: bool,
) -> dict[str, Any]:
    """Enable or disable a scoped feature for a single list or project."""
    default_enabled = _validate_scoped_feature(feature)
    if scope not in {"list", "project"}:
        raise ValueError("Feature scope must be list or project")
    if not isinstance(target_id, str) or not target_id.strip():
        raise ValueError("Feature target_id must not be empty")
    if type(enabled) is not bool:
        raise ValueError("Feature enabled setting must be a boolean")

    key = "disabled_list_ids" if scope == "list" else "disabled_project_ids"
    path = Path(data_dir) / "settings.json"
    result: dict[str, Any] = {}

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_scoped_feature_settings(
            settings.get(feature),
            default_enabled=default_enabled,
            feature=feature,
        )
        items = set(current[key])
        if enabled:
            items.discard(target_id)
        else:
            items.add(target_id)
        current[key] = sorted(items)
        settings[feature] = current
        result.update(current)
        return settings

    update_json(path, apply, document_type="settings")
    return result


def update_default_criticality_levels(
    data_dir: str | Path,
    levels: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Validate and persist the instance-wide default criticality levels."""
    try:
        normalized = normalize_criticality_levels(levels)
    except CriticalityError as error:
        raise InstanceSettingsError(str(error)) from error

    path = Path(data_dir) / "settings.json"
    saved: list[dict[str, str]] = []

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_scoped_feature_settings(
            settings.get("task_criticality"),
            default_enabled=False,
            feature="task_criticality",
        )
        current["levels"] = normalized
        settings["task_criticality"] = current
        saved.extend(normalized)
        return settings

    update_json(path, apply, document_type="settings")
    return saved


def update_default_task_status_levels(
    data_dir: str | Path,
    levels: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Validate and persist instance-wide intermediate Task Status levels."""
    try:
        normalized = normalize_task_status_levels(levels)
    except TaskStatusError as error:
        raise InstanceSettingsError(str(error)) from error

    path = Path(data_dir) / "settings.json"
    saved: list[dict[str, str]] = []

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_scoped_feature_settings(
            settings.get("task_status"),
            default_enabled=True,
            feature="task_status",
        )
        current["levels"] = normalized
        settings["task_status"] = current
        saved.extend(normalized)
        return settings

    update_json(path, apply, document_type="settings")
    return saved


def is_scoped_feature_enabled_for_task(
    feature_settings: dict[str, Any],
    *,
    list_id: str,
    task_project_id: str,
    filter_project_id: str = "",
) -> bool:
    """Return whether a task row may display or update a scoped feature in the active view."""
    if not feature_settings.get("enabled", False):
        return False
    disabled_lists = set(feature_settings.get("disabled_list_ids", []))
    disabled_projects = set(feature_settings.get("disabled_project_ids", []))
    if list_id in disabled_lists:
        return False
    if task_project_id and task_project_id in disabled_projects:
        return False
    if filter_project_id and filter_project_id in disabled_projects:
        return False
    return True


def get_blinders_settings(data_dir: str | Path) -> dict[str, Any]:
    """Return instance-wide Blinders availability and disabled list/project IDs."""
    return get_scoped_feature_settings(data_dir, "blinders")


def update_blinders_settings(
    data_dir: str | Path,
    *,
    enabled: bool,
    allowed_list_ids: set[str] | None = None,
    managed_list_ids: set[str] | None = None,
    allowed_project_ids: set[str] | None = None,
    managed_project_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Atomically update instance Blinders enablement and per-list/project exclusions."""
    return update_scoped_feature_settings(
        data_dir,
        "blinders",
        enabled=enabled,
        allowed_list_ids=allowed_list_ids,
        managed_list_ids=managed_list_ids,
        allowed_project_ids=allowed_project_ids,
        managed_project_ids=managed_project_ids,
    )


def set_blinders_scope_enabled(
    data_dir: str | Path,
    *,
    scope: str,
    target_id: str,
    enabled: bool,
) -> dict[str, Any]:
    """Enable or disable Blinders for a single list or project."""
    return set_scoped_feature_scope_enabled(
        data_dir,
        "blinders",
        scope=scope,
        target_id=target_id,
        enabled=enabled,
    )


def is_blinders_enabled_for_task(
    blinders_settings: dict[str, Any],
    *,
    list_id: str,
    task_project_id: str,
    filter_project_id: str = "",
) -> bool:
    """Return whether a task row may display or toggle Blinders in the active view."""
    return is_scoped_feature_enabled_for_task(
        blinders_settings,
        list_id=list_id,
        task_project_id=task_project_id,
        filter_project_id=filter_project_id,
    )


def _normalize_sanity_check(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"enabled": False, "threshold": 60, "name": "sanity check"}
    threshold = raw.get("threshold", 60)
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold < 0:
        threshold = 60
    name = raw.get("name", "sanity check")
    if not isinstance(name, str) or not name.strip():
        name = "sanity check"
    return {
        "enabled": bool(raw.get("enabled", False)),
        "threshold": threshold,
        "name": name.strip(),
    }


def get_instance_settings(data_dir: str | Path) -> dict[str, Any]:
    """Return normalized instance-wide settings from data/settings.json."""
    settings = read_json(Path(data_dir) / "settings.json")
    undo_window = settings.get("undo_window_seconds", 3.0)
    matcher_min_score = settings.get("matcher_min_score", 0.4)
    log_delay = settings.get("log_animation_delay_ms", 750)
    return {
        "schema_version": settings.get("schema_version", 1),
        "setup_complete": bool(settings.get("setup_complete", False)),
        "access_mode": settings.get("access_mode", "internal"),
        "allowed_ips": list(settings.get("allowed_ips", [])),
        "service_port": settings.get("service_port", 5000),
        "ip_users": dict(settings.get("ip_users", {})),
        "sanity_check": _normalize_sanity_check(settings.get("sanity_check")),
        "blinders": _normalize_scoped_feature_settings(
            settings.get("blinders"),
            default_enabled=True,
        ),
        "task_assignment": _normalize_scoped_feature_settings(
            settings.get("task_assignment"),
            default_enabled=True,
        ),
        "task_criticality": _normalize_scoped_feature_settings(
            settings.get("task_criticality"),
            default_enabled=False,
            feature="task_criticality",
        ),
        "task_status": _normalize_scoped_feature_settings(
            settings.get("task_status"),
            default_enabled=True,
            feature="task_status",
        ),
        "undo_window_seconds": float(undo_window)
        if type(undo_window) in (int, float) and math.isfinite(undo_window)
        else 3.0,
        "matcher_min_score": float(matcher_min_score)
        if type(matcher_min_score) in (int, float) and math.isfinite(matcher_min_score)
        else 0.4,
        "log_animation_delay_ms": int(log_delay)
        if type(log_delay) is int
        else 750,
        "log_sound_enabled": bool(settings.get("log_sound_enabled", True)),
        "complete_sound_enabled": bool(settings.get("complete_sound_enabled", True)),
    }


def update_access_settings(
    data_dir: str | Path,
    *,
    access_mode: str,
    allowed_ips: list[str],
    service_port: int,
) -> dict[str, Any]:
    """Validate and persist access mode, allowed addresses, and service port."""
    mode = access_mode.strip() if isinstance(access_mode, str) else ""
    if mode not in {"host_only", "allow_list", "internal"}:
        raise InstanceSettingsError(
            "Access mode must be host_only, allow_list, or internal"
        )
    if type(service_port) is not int or not 1 <= service_port <= 65535:
        raise InstanceSettingsError("Service port must be a whole number from 1 to 65535")

    cleaned_ips: list[str] = []
    seen: set[str] = set()
    for raw_entry in allowed_ips:
        if not isinstance(raw_entry, str):
            raise InstanceSettingsError("IP allow list entries must be text")
        entry = raw_entry.strip()
        if not entry:
            continue
        try:
            if "/" in entry:
                ipaddress.ip_network(entry, strict=False)
            else:
                ipaddress.ip_address(entry)
        except ValueError as error:
            raise InstanceSettingsError(
                f"Invalid IP address or CIDR range: {entry}"
            ) from error
        if entry not in seen:
            cleaned_ips.append(entry)
            seen.add(entry)

    path = Path(data_dir) / "settings.json"

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        settings["access_mode"] = mode
        settings["allowed_ips"] = cleaned_ips
        settings["service_port"] = service_port
        return settings

    update_json(path, apply, document_type="settings")
    return get_instance_settings(data_dir)


def update_sanity_check_settings(
    data_dir: str | Path,
    *,
    enabled: bool,
    threshold: float,
    name: str,
) -> dict[str, Any]:
    """Validate and persist sanity check settings."""
    if type(enabled) is not bool:
        raise InstanceSettingsError("Sanity check enabled must be a boolean")
    if isinstance(threshold, bool) or type(threshold) not in (int, float):
        raise InstanceSettingsError("Sanity check threshold must be a number")
    numeric_threshold = float(threshold)
    if not math.isfinite(numeric_threshold) or numeric_threshold <= 0:
        raise InstanceSettingsError("Sanity check threshold must be greater than 0")
    cleaned_name = name.strip() if isinstance(name, str) else ""
    if not cleaned_name:
        raise InstanceSettingsError("Sanity check name must not be empty")
    if len(cleaned_name) > 120:
        raise InstanceSettingsError("Sanity check name cannot exceed 120 characters")

    path = Path(data_dir) / "settings.json"

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        settings["sanity_check"] = {
            "enabled": enabled,
            "threshold": int(numeric_threshold)
            if numeric_threshold.is_integer()
            else round(numeric_threshold, 2),
            "name": cleaned_name,
        }
        return settings

    update_json(path, apply, document_type="settings")
    return get_instance_settings(data_dir)


def update_matching_feedback_settings(
    data_dir: str | Path,
    *,
    undo_window_seconds: float,
    matcher_min_score: float,
    log_animation_delay_ms: int,
    log_sound_enabled: bool,
    complete_sound_enabled: bool,
) -> dict[str, Any]:
    """Validate and persist completion undo, matcher threshold, animation, and sound settings."""
    if (
        isinstance(undo_window_seconds, bool)
        or type(undo_window_seconds) not in (int, float)
        or not math.isfinite(undo_window_seconds)
        or undo_window_seconds < 0
        or undo_window_seconds > 60
    ):
        raise InstanceSettingsError("Undo window must be between 0 and 60 seconds")
    if (
        isinstance(matcher_min_score, bool)
        or type(matcher_min_score) not in (int, float)
        or not math.isfinite(matcher_min_score)
        or matcher_min_score < 0
        or matcher_min_score > 1
    ):
        raise InstanceSettingsError("Matcher minimum score must be between 0 and 1")
    if (
        type(log_animation_delay_ms) is not int
        or log_animation_delay_ms < 0
        or log_animation_delay_ms > 10000
    ):
        raise InstanceSettingsError(
            "Log animation delay must be between 0 and 10000 milliseconds"
        )
    if type(log_sound_enabled) is not bool or type(complete_sound_enabled) is not bool:
        raise InstanceSettingsError("Sound toggles must be booleans")

    path = Path(data_dir) / "settings.json"

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        settings["undo_window_seconds"] = round(float(undo_window_seconds), 2)
        settings["matcher_min_score"] = round(float(matcher_min_score), 3)
        settings["log_animation_delay_ms"] = log_animation_delay_ms
        settings["log_sound_enabled"] = log_sound_enabled
        settings["complete_sound_enabled"] = complete_sound_enabled
        return settings

    update_json(path, apply, document_type="settings")
    return get_instance_settings(data_dir)


def update_setup_complete(data_dir: str | Path, complete: bool) -> bool:
    """Persist the instance setup_complete flag."""
    if type(complete) is not bool:
        raise InstanceSettingsError("Setup complete flag must be a boolean")
    path = Path(data_dir) / "settings.json"

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        settings["setup_complete"] = complete
        return settings

    update_json(path, apply, document_type="settings")
    return complete


def set_ip_user_mapping(
    data_dir: str | Path,
    address: str,
    user_id: str | None = None,
) -> dict[str, str]:
    """Assign or remove an IP-to-user profile mapping in settings.json."""
    cleaned_address = address.strip() if isinstance(address, str) else ""
    if not cleaned_address:
        raise InstanceSettingsError("IP address must not be empty")
    try:
        ipaddress.ip_address(cleaned_address)
    except ValueError as error:
        raise InstanceSettingsError(f"Invalid IP address: {cleaned_address}") from error

    cleaned_user_id = user_id.strip() if isinstance(user_id, str) else ""
    if cleaned_user_id:
        if not any(user["id"] == cleaned_user_id for user in list_users(data_dir)):
            raise UserNotFoundError(f"No user exists with ID {cleaned_user_id!r}")

    path = Path(data_dir) / "settings.json"
    updated_map: dict[str, str] = {}

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        ip_users = dict(settings.get("ip_users", {}))
        if cleaned_user_id:
            ip_users[cleaned_address] = cleaned_user_id
        else:
            ip_users.pop(cleaned_address, None)
        settings["ip_users"] = ip_users
        updated_map.update(ip_users)
        return settings

    update_json(path, apply, document_type="settings")
    return updated_map
