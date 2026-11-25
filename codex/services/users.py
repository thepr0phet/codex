"""User identity and profile data operations."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from codex.bootstrap import bootstrap_data
from codex.storage.json_store import (
    create_json_if_absent,
    read_json,
    update_json,
)
from codex.storage.locking import create_directory_if_absent, ensure_directory


class UserError(ValueError):
    """Raised when a user operation violates an identity rule."""


class UserNotFoundError(UserError):
    """Raised when a requested user ID does not exist."""


def _clean_display_name(display_name: str) -> str:
    if not isinstance(display_name, str):
        raise UserError("Display name must be text")
    cleaned = display_name.strip()
    if not cleaned:
        raise UserError("Display name must not be empty")
    return cleaned


def _ensure_profile(data_dir: Path, user_id: str) -> None:
    profile_dir = data_dir / "users" / user_id
    ensure_directory(profile_dir / "lists")
    create_json_if_absent(
        profile_dir / "settings.json",
        {"schema_version": 1},
    )
    create_json_if_absent(
        profile_dir / "dashboards.json",
        {"schema_version": 1},
    )
    create_json_if_absent(
        profile_dir / "projects.json",
        {
            "schema_version": 1,
            "projects": [
                {
                    "id": str(uuid4()),
                    "name": "Default",
                    "is_default": True,
                }
            ],
        },
    )


def list_users(data_dir: str | Path) -> list[dict[str, Any]]:
    """Return all users in their stored order."""
    root = Path(data_dir)
    bootstrap_data(root)
    document = read_json(root / "users.json", document_type="users")
    return [dict(user) for user in document["users"]]


def create_user(data_dir: str | Path, display_name: str) -> dict[str, str]:
    """Create a user with a stable UUIDv4 and an initial profile folder."""
    root = Path(data_dir)
    cleaned_name = _clean_display_name(display_name)
    bootstrap_data(root)
    normalized_name = cleaned_name.casefold()
    created: dict[str, str] = {}

    def add_user(document: dict[str, Any]) -> dict[str, Any]:
        if any(
            user["display_name"].casefold() == normalized_name
            for user in document["users"]
        ):
            raise UserError(f"A user named {cleaned_name!r} already exists")

        user_id = str(uuid4())
        while not create_directory_if_absent(root / "users" / user_id):
            user_id = str(uuid4())
        user = {"id": user_id, "display_name": cleaned_name}
        _ensure_profile(root, user_id)
        document["users"].append(user)
        created.update(user)
        return document

    update_json(root / "users.json", add_user, document_type="users")
    return created


def rename_user(
    data_dir: str | Path,
    user_id: str,
    display_name: str,
) -> dict[str, str]:
    """Change a user's display name without changing their stable ID."""
    root = Path(data_dir)
    cleaned_name = _clean_display_name(display_name)
    normalized_name = cleaned_name.casefold()
    bootstrap_data(root)
    renamed: dict[str, str] = {}

    def update_user(document: dict[str, Any]) -> dict[str, Any]:
        user = next(
            (entry for entry in document["users"] if entry["id"] == user_id),
            None,
        )
        if user is None:
            raise UserNotFoundError(f"No user exists with ID {user_id!r}")

        if any(
            entry["id"] != user_id
            and entry["display_name"].casefold() == normalized_name
            for entry in document["users"]
        ):
            raise UserError(f"A user named {cleaned_name!r} already exists")

        user["display_name"] = cleaned_name
        renamed.update(user)
        return document

    update_json(root / "users.json", update_user, document_type="users")
    return renamed


def set_ip_user(data_dir: str | Path, address: str, user_id: str) -> None:
    root = Path(data_dir)
    bootstrap_data(root)
    if not any(user["id"] == user_id for user in list_users(root)):
        raise UserNotFoundError(f"No user exists with ID {user_id!r}")
    settings_path = root / "settings.json"

    def update_settings(settings: dict[str, Any]) -> dict[str, Any]:
        ip_users = dict(settings.get("ip_users", {}))
        ip_users[address] = user_id
        settings["ip_users"] = ip_users
        return settings

    update_json(settings_path, update_settings, document_type="settings")
