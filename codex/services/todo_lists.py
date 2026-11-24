"""Storage-backed to-do lists and tasks."""

from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from codex.services.users import UserNotFoundError, list_users
from codex.services.workspace import set_profile_visibility
from codex.storage.json_store import (
    create_json_if_absent,
    delete_json,
    list_json_files,
    read_json,
    update_json,
)
from codex.storage.locking import ensure_directory, file_lock


URGENCY_VALUES = ("low", "medium", "high", "critical")
STATUS_VALUES = ("na", "in_progress", "on_hold", "completed", "rejected")
_SECTION_ORDER = {
    "in_progress": 0,
    "na": 1,
    "on_hold": 2,
    "completed": 3,
    "rejected": 4,
}
_URGENCY_ORDER = {value: index for index, value in enumerate(reversed(URGENCY_VALUES))}
_TASK_FIELDS = {"task_name", "urgency", "status", "blinders", "notes", "link"}


class TodoListError(ValueError):
    """Raised when a list or task operation violates the data model."""


class TodoListNotFoundError(TodoListError):
    """Raised when the requested list does not exist."""


class TaskNotFoundError(TodoListError):
    """Raised when the requested task does not exist."""


def _clean_text(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise TodoListError(f"{label} must be text")
    cleaned = value.strip()
    if not cleaned:
        raise TodoListError(f"{label} must not be empty")
    return cleaned


def _normalize_urgency(value: str) -> str:
    if not isinstance(value, str):
        raise TodoListError("Urgency must be text")
    normalized = value.strip().lower()
    if normalized not in URGENCY_VALUES:
        raise TodoListError(f"Urgency must be one of {', '.join(URGENCY_VALUES)}")
    return normalized


def _normalize_status(value: str) -> str:
    if not isinstance(value, str):
        raise TodoListError("Status must be text")
    normalized = value.strip().lower()
    if normalized not in STATUS_VALUES:
        raise TodoListError(f"Status must be one of {', '.join(STATUS_VALUES)}")
    return normalized


def _is_uuid4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def _user_lists_dir(data_dir: Path, user_id: str) -> Path:
    if not _is_uuid4(user_id):
        raise UserNotFoundError(f"No user exists with ID {user_id!r}")
    if not any(user["id"] == user_id for user in list_users(data_dir)):
        raise UserNotFoundError(f"No user exists with ID {user_id!r}")
    directory = data_dir / "users" / user_id / "lists"
    ensure_directory(directory)
    return directory


def _validate_list(document: dict[str, Any], list_id: str, path: Path) -> None:
    if document.get("id") != list_id:
        raise TodoListError(f"List ID does not match its filename: {path}")
    if not isinstance(document.get("name"), str) or not document["name"].strip():
        raise TodoListError(f"Invalid list name in {path}")
    tasks = document.get("tasks")
    if not isinstance(tasks, list) or not all(isinstance(task, dict) for task in tasks):
        raise TodoListError(f"Invalid tasks collection in {path}")

    task_ids: set[str] = set()
    for task in tasks:
        if not _is_uuid4(task.get("id")) or task["id"] in task_ids:
            raise TodoListError(f"Invalid or duplicate task ID in {path}")
        if not isinstance(task.get("task_name"), str) or not task["task_name"].strip():
            raise TodoListError(f"Invalid task name in {path}")
        if task.get("urgency") not in URGENCY_VALUES:
            raise TodoListError(f"Invalid task urgency in {path}")
        if task.get("status") not in STATUS_VALUES:
            raise TodoListError(f"Invalid task status in {path}")
        if type(task.get("blinders")) is not bool:
            raise TodoListError(f"Invalid Blinders value in {path}")
        if not isinstance(task.get("notes"), str) or not isinstance(task.get("link"), str):
            raise TodoListError(f"Invalid task notes or link in {path}")
        task_ids.add(task["id"])


def _read_list(path: Path, list_id: str) -> dict[str, Any]:
    try:
        document = read_json(path, document_type="user_list")
    except FileNotFoundError as error:
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}") from error
    _validate_list(document, list_id, path)
    return document


def create_list(
    data_dir: str | Path,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    """Create an empty list for a user."""
    root = Path(data_dir)
    cleaned_name = _clean_text(name, "List name")
    lists_dir = _user_lists_dir(root, user_id)
    result: dict[str, Any] = {}

    with file_lock(lists_dir):
        for path in list_json_files(lists_dir):
            existing = _read_list(path, path.stem)
            if existing["name"].casefold() == cleaned_name.casefold():
                raise TodoListError(f"A list named {cleaned_name!r} already exists")

        while True:
            list_id = str(uuid4())
            document = {
                "schema_version": 1,
                "id": list_id,
                "name": cleaned_name,
                "tasks": [],
            }
            if create_json_if_absent(lists_dir / f"{list_id}.json", document):
                result.update(document)
                return result


def list_lists(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    """Return a user's lists sorted by case-insensitive name."""
    lists_dir = _user_lists_dir(Path(data_dir), user_id)
    documents = [
        _read_list(path, path.stem)
        for path in list_json_files(lists_dir)
    ]
    return sorted(documents, key=lambda document: document["name"].casefold())


def get_list(data_dir: str | Path, user_id: str, list_id: str) -> dict[str, Any]:
    """Return one list by stable ID."""
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    lists_dir = _user_lists_dir(Path(data_dir), user_id)
    return _read_list(lists_dir / f"{list_id}.json", list_id)


def delete_list(data_dir: str | Path, user_id: str, list_id: str) -> None:
    """Delete a user's list and remove its navigation visibility preference."""
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    lists_dir = _user_lists_dir(Path(data_dir), user_id)
    if not delete_json(lists_dir / f"{list_id}.json"):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    set_profile_visibility(
        data_dir,
        user_id,
        kind="lists",
        item_id=list_id,
        hidden=False,
    )


def add_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_name: str,
    *,
    urgency: str = "low",
    status: str = "na",
    blinders: bool = False,
    notes: str = "",
    link: str = "",
) -> dict[str, Any]:
    """Add a task using the approved initial field set and defaults."""
    cleaned_name = _clean_text(task_name, "Task name")
    normalized_urgency = _normalize_urgency(urgency)
    normalized_status = _normalize_status(status)
    if type(blinders) is not bool:
        raise TodoListError("Blinders must be a boolean")
    if not isinstance(notes, str) or not isinstance(link, str):
        raise TodoListError("Notes and link must be text")

    task = {
        "id": str(uuid4()),
        "task_name": cleaned_name,
        "urgency": normalized_urgency,
        "status": normalized_status,
        "blinders": blinders,
        "notes": notes,
        "link": link,
    }

    _update_list(data_dir, user_id, list_id, lambda document: _append_task(document, task))
    return dict(task)


def _append_task(document: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    document["tasks"].append(task)
    return document


def update_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
    **changes: Any,
) -> dict[str, Any]:
    """Update approved task fields without changing its stable ID."""
    unknown_fields = changes.keys() - _TASK_FIELDS
    if unknown_fields:
        raise TodoListError(f"Unsupported task fields: {', '.join(sorted(unknown_fields))}")

    normalized = _normalize_task_changes(changes)
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = _find_task(document, task_id)
        task.update(normalized)
        updated.update(task)
        return document

    _update_list(data_dir, user_id, list_id, apply)
    return updated


def remove_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
) -> dict[str, Any]:
    """Remove and return a task from its list."""
    removed: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = _find_task(document, task_id)
        document["tasks"].remove(task)
        removed.update(task)
        return document

    _update_list(data_dir, user_id, list_id, apply)
    return removed


def list_tasks(data_dir: str | Path, user_id: str, list_id: str) -> list[dict[str, Any]]:
    """Return tasks grouped by status section and sorted by urgency."""
    document = get_list(data_dir, user_id, list_id)
    return sorted(
        document["tasks"],
        key=lambda task: (
            _SECTION_ORDER[task["status"]],
            _URGENCY_ORDER[task["urgency"]],
        ),
    )


def _update_list(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    lists_dir = _user_lists_dir(Path(data_dir), user_id)
    path = lists_dir / f"{list_id}.json"

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        _validate_list(document, list_id, path)
        return updater(document)

    try:
        update_json(path, apply, document_type="user_list")
    except FileNotFoundError as error:
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}") from error


def _find_task(document: dict[str, Any], task_id: str) -> dict[str, Any]:
    if not _is_uuid4(task_id):
        raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
    task = next(
        (entry for entry in document["tasks"] if entry["id"] == task_id),
        None,
    )
    if task is None:
        raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
    return task


def _normalize_task_changes(changes: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(changes)
    if "task_name" in normalized:
        normalized["task_name"] = _clean_text(normalized["task_name"], "Task name")
    if "urgency" in normalized:
        normalized["urgency"] = _normalize_urgency(normalized["urgency"])
    if "status" in normalized:
        normalized["status"] = _normalize_status(normalized["status"])
    if "blinders" in normalized and type(normalized["blinders"]) is not bool:
        raise TodoListError("Blinders must be a boolean")
    for field in ("notes", "link"):
        if field in normalized and not isinstance(normalized[field], str):
            raise TodoListError(f"{field.title()} must be text")
    return normalized
