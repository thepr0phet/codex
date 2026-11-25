"""Per-user workspace navigation and visibility helpers."""

from pathlib import Path
from typing import Any

from codex.services.users import list_users
from codex.storage.json_store import read_json, update_json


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
            "hidden_all_tasks": False,
            "all_tasks_tags_enabled": False,
            "all_tasks_attributes_enabled": False,
        }
    path = Path(data_dir) / "users" / user_id / "settings.json"
    settings = read_json(path)
    return {
        "hidden_lists": list(settings.get("hidden_lists", [])),
        "hidden_dashboards": list(settings.get("hidden_dashboards", [])),
        "hidden_all_tasks": bool(settings.get("hidden_all_tasks", False)),
        "all_tasks_tags_enabled": bool(settings.get("all_tasks_tags_enabled", False)),
        "all_tasks_attributes_enabled": bool(
            settings.get("all_tasks_attributes_enabled", False)
        ),
    }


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
    if setting not in {"tags_enabled", "attributes_enabled"}:
        raise ValueError("Unsupported All Tasks setting")
    if type(enabled) is not bool:
        raise ValueError("All Tasks setting must be a boolean")

    path = Path(data_dir) / "users" / user_id / "settings.json"

    def update(settings: dict[str, Any]) -> dict[str, Any]:
        settings[f"all_tasks_{setting}"] = enabled
        return settings

    update_json(path, update)


def _normalize_blinders_settings(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {
            "enabled": True,
            "disabled_list_ids": [],
            "disabled_project_ids": [],
        }
    return {
        "enabled": bool(raw.get("enabled", True)),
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


def get_blinders_settings(data_dir: str | Path) -> dict[str, Any]:
    """Return instance-wide Blinders availability and disabled list/project IDs."""
    settings = read_json(Path(data_dir) / "settings.json")
    return _normalize_blinders_settings(settings.get("blinders"))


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
    if type(enabled) is not bool:
        raise ValueError("Blinders enabled setting must be a boolean")

    path = Path(data_dir) / "settings.json"
    result: dict[str, Any] = {}

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_blinders_settings(settings.get("blinders"))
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

        updated = {
            "enabled": enabled,
            "disabled_list_ids": sorted(disabled_lists),
            "disabled_project_ids": sorted(disabled_projects),
        }
        settings["blinders"] = updated
        result.update(updated)
        return settings

    update_json(path, apply)
    return result


def set_blinders_scope_enabled(
    data_dir: str | Path,
    *,
    scope: str,
    target_id: str,
    enabled: bool,
) -> dict[str, Any]:
    """Enable or disable Blinders for a single list or project."""
    if scope not in {"list", "project"}:
        raise ValueError("Blinders scope must be list or project")
    if not isinstance(target_id, str) or not target_id.strip():
        raise ValueError("Blinders target_id must not be empty")
    if type(enabled) is not bool:
        raise ValueError("Blinders enabled setting must be a boolean")

    key = "disabled_list_ids" if scope == "list" else "disabled_project_ids"
    path = Path(data_dir) / "settings.json"
    result: dict[str, Any] = {}

    def apply(settings: dict[str, Any]) -> dict[str, Any]:
        current = _normalize_blinders_settings(settings.get("blinders"))
        items = set(current[key])
        if enabled:
            items.discard(target_id)
        else:
            items.add(target_id)
        current[key] = sorted(items)
        settings["blinders"] = current
        result.update(current)
        return settings

    update_json(path, apply)
    return result


def is_blinders_enabled_for_task(
    blinders_settings: dict[str, Any],
    *,
    list_id: str,
    task_project_id: str,
    filter_project_id: str = "",
) -> bool:
    """Return whether a task row may display or toggle Blinders in the active view."""
    if not blinders_settings.get("enabled", True):
        return False
    disabled_lists = set(blinders_settings.get("disabled_list_ids", []))
    disabled_projects = set(blinders_settings.get("disabled_project_ids", []))
    if list_id in disabled_lists:
        return False
    if task_project_id and task_project_id in disabled_projects:
        return False
    if filter_project_id and filter_project_id in disabled_projects:
        return False
    return True
