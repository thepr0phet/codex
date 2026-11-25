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
