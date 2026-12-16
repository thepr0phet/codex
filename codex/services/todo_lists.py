"""Storage-backed to-do lists and tasks."""

from collections.abc import Callable
from copy import deepcopy
import math
from pathlib import Path
import re
import time
from typing import Any
from uuid import UUID, uuid4

from codex.services.criticality import (
    criticality_rank_map,
    default_level_key,
)
from codex.services.users import UserNotFoundError, list_users
from codex.services.projects import (
    ProjectError,
    get_default_project_id,
    get_effective_criticality_levels,
    get_effective_task_status_levels,
    get_project,
)
from codex.services.task_status import is_valid_task_status_key
from codex.services.workspace import get_profile_settings, set_profile_visibility
from codex.storage.json_store import (
    atomic_write_json,
    create_json_if_absent,
    delete_json,
    list_json_files,
    read_json,
    update_json,
)
from codex.storage.locking import ensure_directory, file_lock


URGENCY_VALUES = ("low", "medium", "high", "critical")
ALL_TASKS_ID = "all"
FILTER_OPERATORS = ("equals", "contains")
FILTER_MATCH_MODES = ("all", "any")
BUILTIN_FILTER_FIELDS = {
    "tag",
    "task_name",
    "status",
    "urgency",
    "blinders",
    "notes",
    "link",
    "preset_id",
    "project_id",
    "assigned_user_id",
}
_URGENCY_ORDER = {value: index for index, value in enumerate(reversed(URGENCY_VALUES))}
_TASK_FIELDS = {
    "task_name",
    "urgency",
    "status",
    "blinders",
    "notes",
    "link",
    "tags",
    "attributes",
    "preset_id",
    "project_id",
    "assigned_user_id",
    "mapping_enabled",
}


class TodoListError(ValueError):
    """Raised when a list or task operation violates the data model."""


class TodoListNotFoundError(TodoListError):
    """Raised when the requested list does not exist."""


class TaskNotFoundError(TodoListError):
    """Raised when the requested task does not exist."""


class TaskUndoNotFoundError(TodoListError):
    """Raised when no matching task change can be undone."""


def _require_project(data_dir: str | Path, user_id: str, project_id: str) -> None:
    try:
        get_project(data_dir, user_id, project_id)
    except ProjectError as error:
        raise TodoListError(str(error)) from error


def _require_assigned_user(data_dir: str | Path, assigned_user_id: str) -> str:
    if not isinstance(assigned_user_id, str):
        raise TodoListError("Assigned user ID must be text")
    cleaned = assigned_user_id.strip()
    if not cleaned:
        return ""
    if not _is_uuid4(cleaned) or not any(
        user["id"] == cleaned for user in list_users(data_dir)
    ):
        raise TodoListError(f"No user exists with ID {cleaned!r}")
    return cleaned


def _clean_text(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise TodoListError(f"{label} must be text")
    cleaned = value.strip()
    if not cleaned:
        raise TodoListError(f"{label} must not be empty")
    return cleaned


def _normalize_urgency(value: str) -> str:
    if not isinstance(value, str):
        raise TodoListError("Criticality must be text")
    normalized = value.strip().lower()
    if not normalized or len(normalized) > 60:
        raise TodoListError("Criticality level must not be empty")
    return normalized


def _require_criticality_for_project(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    level_key: str,
) -> str:
    normalized = _normalize_urgency(level_key)
    levels = get_effective_criticality_levels(data_dir, user_id, project_id)
    valid_keys = {level["key"] for level in levels}
    if normalized not in valid_keys:
        raise TodoListError(
            f"Criticality must be one of {', '.join(level['label'] for level in levels)}"
        )
    return normalized


def _normalize_status(value: str) -> str:
    if not isinstance(value, str):
        raise TodoListError("Status must be text")
    normalized = value.strip().lower()
    if not is_valid_task_status_key(normalized):
        raise TodoListError("Status must be a valid Task Status key")
    return normalized


def _status_filter_key(value: str) -> str:
    normalized = value.strip().casefold()
    if normalized == "n/a":
        return "na"
    if is_valid_task_status_key(normalized):
        return normalized
    return re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")[:60]


def _require_task_status_for_project(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    status_key: str,
) -> str:
    normalized = _normalize_status(status_key)
    levels = get_effective_task_status_levels(data_dir, user_id, project_id)
    if normalized not in {level["key"] for level in levels}:
        raise TodoListError("Selected Task Status is not available for this Project")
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
    if "mapping_enabled" in document and type(document["mapping_enabled"]) is not bool:
        raise TodoListError(f"Invalid mapping_enabled value in {path}")
    for setting in (
        "status_buttons_enabled",
        "notes_enabled",
        "link_enabled",
        "tags_enabled",
        "attributes_enabled",
    ):
        if setting in document and type(document[setting]) is not bool:
            raise TodoListError(f"Invalid {setting} value in {path}")
    if "default_project_id" in document and not _is_uuid4(
        document["default_project_id"]
    ):
        raise TodoListError(f"Invalid default project in {path}")
    if "default_assigned_user_id" in document and (
        not isinstance(document["default_assigned_user_id"], str)
        or (
            document["default_assigned_user_id"] != ""
            and not _is_uuid4(document["default_assigned_user_id"])
        )
    ):
        raise TodoListError(f"Invalid default assigned user in {path}")
    if "default_urgency" in document and not isinstance(
        document["default_urgency"], str
    ):
        raise TodoListError(f"Invalid default criticality in {path}")
    if "default_tags" in document:
        default_tags = document["default_tags"]
        if not isinstance(default_tags, list):
            raise TodoListError(f"Invalid default tags in {path}")
        try:
            normalized_tags = _normalize_tags(default_tags)
        except TodoListError as error:
            raise TodoListError(f"Invalid default tags in {path}") from error
        if normalized_tags != default_tags:
            raise TodoListError(f"Invalid default tags in {path}")
    if "default_attributes" in document:
        default_attributes = document["default_attributes"]
        if not isinstance(default_attributes, dict):
            raise TodoListError(f"Invalid default attributes in {path}")
        try:
            normalized_attributes = _normalize_attributes(default_attributes)
        except TodoListError as error:
            raise TodoListError(f"Invalid default attributes in {path}") from error
        if (
            normalized_attributes != default_attributes
            or any(
                any(character in key for character in "=\r\n")
                or any(character in value for character in "\r\n")
                for key, value in default_attributes.items()
            )
        ):
            raise TodoListError(f"Invalid default attributes in {path}")
    tasks = document.get("tasks", [])
    if not isinstance(tasks, list) or not all(isinstance(task, dict) for task in tasks):
        raise TodoListError(f"Invalid tasks collection in {path}")

    task_ids: set[str] = set()
    for task in tasks:
        if not _is_uuid4(task.get("id")) or task["id"] in task_ids:
            raise TodoListError(f"Invalid or duplicate task ID in {path}")
        if not isinstance(task.get("task_name"), str) or not task["task_name"].strip():
            raise TodoListError(f"Invalid task name in {path}")
        if not isinstance(task.get("urgency"), str) or not task["urgency"].strip():
            raise TodoListError(f"Invalid task urgency in {path}")
        if not is_valid_task_status_key(task.get("status")):
            raise TodoListError(f"Invalid task status in {path}")
        if type(task.get("blinders")) is not bool:
            raise TodoListError(f"Invalid Blinders value in {path}")
        if not isinstance(task.get("notes"), str) or not isinstance(task.get("link"), str):
            raise TodoListError(f"Invalid task notes or link in {path}")
        if "tags" in task and (
            not isinstance(task["tags"], list)
            or not all(isinstance(tag, str) and tag.strip() for tag in task["tags"])
        ):
            raise TodoListError(f"Invalid task tags in {path}")
        if "attributes" in task and (
            not isinstance(task["attributes"], dict)
            or not all(
                isinstance(key, str)
                and key.strip()
                and isinstance(value, str)
                for key, value in task["attributes"].items()
            )
        ):
            raise TodoListError(f"Invalid task attributes in {path}")
        if "preset_id" in task and not isinstance(task["preset_id"], str):
            raise TodoListError(f"Invalid task preset ID in {path}")
        if (
            "mapping_enabled" in task
            and type(task["mapping_enabled"]) is not bool
        ):
            raise TodoListError(f"Invalid task mapping setting in {path}")
        task_ids.add(task["id"])
    pending = document.get("pending_completions", {})
    if not isinstance(pending, dict):
        raise TodoListError(f"Invalid pending completions in {path}")
    for task_id, completion in pending.items():
        if (
            task_id not in task_ids
            or not isinstance(completion, dict)
            or not _is_uuid4(completion.get("entry_id"))
            or not is_valid_task_status_key(completion.get("previous_status"))
            or completion.get("outcome", "completed")
            not in {"completed", "rejected"}
            or type(completion.get("expires_at")) not in (int, float)
            or not math.isfinite(completion["expires_at"])
            or not isinstance(completion.get("variant_id", ""), str)
            or type(completion.get("points", 0)) not in (int, float)
            or not math.isfinite(completion.get("points", 0))
            or completion.get("points", 0) < 0
        ):
            raise TodoListError(f"Invalid pending completion in {path}")
    if "filters" in document:
        filters = document["filters"]
        if not isinstance(filters, list) or len(filters) > 20:
            raise TodoListError(f"Invalid list filters in {path}")
        for filter_rule in filters:
            _validate_filter(filter_rule, path)
    if document.get("filter_mode", "all") not in FILTER_MATCH_MODES:
        raise TodoListError(f"Invalid list filter mode in {path}")
    filter_rule = document.get("filter")
    if filter_rule not in (None, {}):
        _validate_filter(filter_rule, path)


def _list_filter_rules(document: dict[str, Any]) -> list[dict[str, str]]:
    filters = document.get("filters")
    if filters is not None:
        return filters
    legacy_filter = document.get("filter")
    return [legacy_filter] if legacy_filter else []


def _normalize_list_filters(document: dict[str, Any]) -> dict[str, Any]:
    filters = [dict(rule) for rule in _list_filter_rules(document)]
    document["filters"] = filters
    document["filter_mode"] = document.get("filter_mode", "all")
    document["filter"] = filters[0] if filters else {}
    return document


def _read_list(path: Path, list_id: str) -> dict[str, Any]:
    try:
        document = read_json(path, document_type="user_list")
    except FileNotFoundError as error:
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}") from error
    _validate_list(document, list_id, path)
    return _normalize_list_filters(document)


def _validate_filter(filter_rule: Any, path: Path) -> None:
    if (
        not isinstance(filter_rule, dict)
        or not isinstance(filter_rule.get("field"), str)
        or not filter_rule["field"].strip()
        or filter_rule["field"] != filter_rule["field"].strip()
        or len(filter_rule["field"]) > 90
        or (
            filter_rule["field"].startswith("attribute:")
            and not filter_rule["field"][10:].strip()
        )
        or filter_rule.get("operator") not in FILTER_OPERATORS
        or not isinstance(filter_rule.get("value"), str)
        or not filter_rule["value"].strip()
        or filter_rule["value"] != filter_rule["value"].strip()
        or len(filter_rule["value"]) > 200
    ):
        raise TodoListError(f"Invalid list filter in {path}")


def _normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        if len(value) > 1000:
            raise TodoListError("Tags cannot exceed 1000 characters")
        source = value.split(",")
    elif isinstance(value, list) and all(isinstance(tag, str) for tag in value):
        source = value
    else:
        raise TodoListError("Tags must be comma-separated text")

    tags: list[str] = []
    seen: set[str] = set()
    for raw_tag in source:
        tag = raw_tag.strip()
        if not tag:
            continue
        if len(tag) > 80:
            raise TodoListError("Tags cannot exceed 80 characters")
        key = tag.casefold()
        if key not in seen:
            tags.append(tag)
            seen.add(key)
    if len(tags) > 50:
        raise TodoListError("A task cannot have more than 50 tags")
    return tags


def _normalize_attributes(value: Any) -> dict[str, str]:
    if isinstance(value, str):
        pairs: list[tuple[str, str]] = []
        for line in value.splitlines():
            if not line.strip():
                continue
            if "=" not in line:
                raise TodoListError("Attributes must use one key=value pair per line")
            pairs.append(tuple(line.split("=", 1)))
        source = pairs
    elif isinstance(value, dict) and all(
        isinstance(key, str) and isinstance(item, str)
        for key, item in value.items()
    ):
        source = list(value.items())
    else:
        raise TodoListError("Attributes must be key=value text or a text mapping")

    attributes: dict[str, str] = {}
    seen: set[str] = set()
    for raw_key, raw_value in source:
        key = raw_key.strip()
        item = raw_value.strip()
        if not key:
            raise TodoListError("Attribute names must not be empty")
        if len(key) > 80 or len(item) > 500:
            raise TodoListError("Attribute names or values are too long")
        normalized_key = key.casefold()
        if normalized_key in seen:
            raise TodoListError(f"Duplicate attribute {key!r}")
        attributes[key] = item
        seen.add(normalized_key)
    if len(attributes) > 50:
        raise TodoListError("A task cannot have more than 50 attributes")
    return attributes


def _task_matches_filter(task: dict[str, Any], filter_rule: dict[str, str]) -> bool:
    field = filter_rule["field"]
    expected = filter_rule["value"]
    operator = filter_rule["operator"]
    if field == "tag":
        return any(tag.casefold() == expected.casefold() for tag in task.get("tags", []))

    core_values = {
        "task_name": task.get("task_name", ""),
        "urgency": task.get("urgency", ""),
        "status": task.get("status", ""),
        "blinders": str(task.get("blinders", "")).lower(),
        "notes": task.get("notes", ""),
        "link": task.get("link", ""),
        "preset_id": task.get("preset_id", ""),
        "project_id": task.get("project_id", ""),
        "assigned_user_id": task.get("assigned_user_id", ""),
    }
    if field.startswith("attribute:"):
        attribute_field = field[10:]
        attributes = task.get("attributes", {})
        actual = next(
            (
                value
                for key, value in attributes.items()
                if key.casefold() == attribute_field.casefold()
            ),
            "",
        )
    elif field in core_values:
        actual = str(core_values[field])
    else:
        attributes = task.get("attributes", {})
        actual = next(
            (
                value
                for key, value in attributes.items()
                if key.casefold() == field.casefold()
            ),
            "",
        )
    if field == "status":
        actual = _status_filter_key(actual)
        expected = _status_filter_key(expected)
        if not expected:
            return False
    else:
        actual = actual.casefold()
        expected = expected.casefold()
    if operator == "equals":
        return actual == expected
    return expected in actual


def _task_matches_filters(
    task: dict[str, Any],
    filters: list[dict[str, str]],
    filter_mode: str,
) -> bool:
    if not filters:
        return True
    results = (_task_matches_filter(task, rule) for rule in filters)
    return all(results) if filter_mode == "all" else any(results)


def _task_view(
    document: dict[str, Any],
    tasks_document: dict[str, Any],
    list_id: str,
) -> dict[str, Any]:
    filters = _list_filter_rules(document)
    filter_mode = document.get("filter_mode", "all")
    all_pending = tasks_document["pending_completions"]
    active_schedule_ids = {
        schedule["id"]
        for schedule in tasks_document.get("recurring_schedules", [])
        if schedule["active"]
    }
    now = time.time()

    def task_is_visible(task: dict[str, Any]) -> bool:
        if task.get("available_at", 0) > now:
            return False
        matching_task = {
            **task,
            "status": all_pending.get(task["id"], {}).get(
                "previous_status",
                task["status"],
            )
            if task["id"] in all_pending
            else task["status"],
        }
        return _task_matches_filters(matching_task, filters, filter_mode)

    tasks = [
        {
            **task,
            "recurring_schedule_active": (
                task.get("recurring_schedule_id") in active_schedule_ids
            ),
        }
        for task in tasks_document["tasks"]
        if task_is_visible(task)
    ]
    task_ids = {task["id"] for task in tasks}
    pending = {
        task_id: dict(action)
        for task_id, action in all_pending.items()
        if task_id in task_ids
    }
    for task in tasks:
        if task["id"] in pending:
            task["pending_completion"] = pending[task["id"]]
    view = {
        **document,
        "tasks": tasks,
        "pending_completions": pending,
        "id": list_id,
    }
    if list_id == ALL_TASKS_ID:
        view["blinders_undo_task_ids"] = list(
            tasks_document.get("blinders_undo_task_ids", [])
        )
    view.setdefault("tags_enabled", False)
    view.setdefault("attributes_enabled", False)
    return view


def _ensure_profile_task_model(data_dir: Path, user_id: str) -> None:
    lists_dir = _user_lists_dir(data_dir, user_id)
    profile_dir = lists_dir.parent
    tasks_path = profile_dir / "tasks.json"
    marker_path = profile_dir / "task-model.json"

    with file_lock(profile_dir / "task-model"):
        default_project_id = get_default_project_id(data_dir, user_id)
        if marker_path.exists():
            marker = read_json(marker_path)
            if marker.get("ready") is not True:
                raise TodoListError(f"Invalid task model marker in {marker_path}")
            if not tasks_path.is_file():
                raise TodoListError(f"Missing canonical task store in {profile_dir}")
            tasks_document = read_json(tasks_path)
            _validate_tasks_document(tasks_document, tasks_path)
            if tasks_document["schema_version"] < 6:
                def migrate_tasks(document: dict[str, Any]) -> dict[str, Any]:
                    if document["schema_version"] == 1:
                        for task in document["tasks"]:
                            task.setdefault("project_id", default_project_id)
                        document["schema_version"] = 2
                    if document["schema_version"] < 3:
                        document.setdefault("blinders_undo_task_ids", [])
                        document["schema_version"] = 3
                    for task in document["tasks"]:
                        task.setdefault("assigned_user_id", "")
                    document.setdefault("recurring_schedules", [])
                    document.setdefault("task_undo", None)
                    document["schema_version"] = 6
                    _validate_tasks_document(document, tasks_path)
                    return document

                update_json(tasks_path, migrate_tasks)
            return

        list_documents = [
            _read_list(path, path.stem)
            for path in list_json_files(lists_dir)
        ]
        if tasks_path.exists():
            tasks_document = read_json(tasks_path)
            _validate_tasks_document(tasks_document, tasks_path)
        else:
            tasks_document = {
                "schema_version": 2,
                "tasks": [],
                "pending_completions": {},
                "blinders_undo_task_ids": [],
            }

        tasks_by_id = {task["id"]: dict(task) for task in tasks_document["tasks"]}
        for task in tasks_by_id.values():
            task.setdefault("project_id", default_project_id)
            task.setdefault("assigned_user_id", "")
        pending = dict(tasks_document["pending_completions"])
        for todo_list in list_documents:
            name = todo_list["name"]
            for old_task in todo_list.get("tasks", []):
                task = dict(old_task)
                task["tags"] = _normalize_tags([*task.get("tags", []), name])
                task.setdefault("attributes", {})
                task.setdefault("project_id", default_project_id)
                task.setdefault("assigned_user_id", "")
                existing = tasks_by_id.get(task["id"])
                if existing:
                    old_tags = existing.get("tags", [])
                    existing_core = {key: value for key, value in existing.items() if key != "tags"}
                    task_core = {key: value for key, value in task.items() if key != "tags"}
                    if existing_core != task_core:
                        raise TodoListError(
                            f"Conflicting copies of task {task['id']} during migration"
                        )
                    existing["tags"] = _normalize_tags([*old_tags, *task["tags"]])
                else:
                    tasks_by_id[task["id"]] = task
            for task_id, action in todo_list.get("pending_completions", {}).items():
                existing_action = pending.get(task_id)
                if existing_action is not None and existing_action != action:
                    raise TodoListError(
                        f"Conflicting pending actions for task {task_id} during migration"
                    )
                pending[task_id] = action

        tasks_document = {
            "schema_version": 6,
            "tasks": list(tasks_by_id.values()),
            "pending_completions": pending,
            "blinders_undo_task_ids": list(
                tasks_document.get("blinders_undo_task_ids", [])
            ),
            "recurring_schedules": list(
                tasks_document.get("recurring_schedules", [])
            ),
            "task_undo": None,
        }
        _validate_tasks_document(tasks_document, tasks_path)
        atomic_write_json(tasks_path, tasks_document)

        for path, todo_list in zip(list_json_files(lists_dir), list_documents):
            def migrate_list(document: dict[str, Any]) -> dict[str, Any]:
                document.setdefault(
                    "filter",
                    {
                        "field": "tag",
                        "operator": "contains",
                        "value": document["name"],
                    },
                )
                document.pop("tasks", None)
                document.pop("pending_completions", None)
                return document

            update_json(path, migrate_list, document_type="user_list")

        atomic_write_json(marker_path, {"schema_version": 1, "ready": True})


def _ensure_shared_task_migration_backup(
    data_dir: Path,
    backup_name: Any = None,
) -> str:
    from codex.storage.backup import BackupError, create_backup, verify_archive

    if backup_name is not None:
        if (
            not isinstance(backup_name, str)
            or not backup_name
            or Path(backup_name).name != backup_name
        ):
            raise TodoListError("Invalid shared task migration backup reference")
        backup_path = data_dir / "backups" / backup_name
        if not backup_path.is_file():
            raise TodoListError(
                f"Shared task migration backup is missing: {backup_path}"
            )
        try:
            verify_archive(backup_path)
        except BackupError as error:
            raise TodoListError(
                f"Shared task migration backup could not be verified: {error}"
            ) from error
        return backup_name

    try:
        return create_backup(data_dir).name
    except (BackupError, OSError) as error:
        raise TodoListError(
            f"Could not create a verified backup before migrating shared tasks: {error}"
        ) from error


def _ensure_shared_task_model(data_dir: Path) -> None:
    marker_path = data_dir / "shared-task-model.json"
    shared_path = data_dir / "tasks.json"

    with file_lock(data_dir / "shared-task-model"):
        marker_exists = marker_path.exists()
        marker: dict[str, Any] | None = None
        if marker_exists:
            marker = read_json(marker_path)
            if marker.get("schema_version") != 1 or type(marker.get("ready")) is not bool:
                raise TodoListError(f"Invalid shared task model marker in {marker_path}")
            if marker["ready"]:
                if not shared_path.is_file():
                    raise TodoListError(f"Missing shared task store in {data_dir}")
                shared_document = read_json(shared_path)
                _validate_tasks_document(shared_document, shared_path)
                if shared_document["schema_version"] < 7:
                    raise TodoListError(f"Invalid shared task store in {shared_path}")
                return
        elif shared_path.exists():
            raise TodoListError(
                f"Shared task store exists without a migration marker: {shared_path}"
            )

        users = list_users(data_dir)
        if not users:
            raise TodoListError("Cannot migrate shared tasks without any profiles")
        backup_name = _ensure_shared_task_migration_backup(
            data_dir,
            marker.get("backup_name") if marker else None,
        )
        if not marker_exists or marker.get("backup_name") != backup_name:
            atomic_write_json(
                marker_path,
                {
                    "schema_version": 1,
                    "ready": False,
                    "backup_name": backup_name,
                },
            )

        tasks_by_id: dict[str, dict[str, Any]] = {}
        pending: dict[str, dict[str, Any]] = {}
        schedules_by_id: dict[str, dict[str, Any]] = {}
        blinders_undo_ids: set[str] = set()
        task_undo: dict[str, dict[str, Any]] = {}
        for user in users:
            user_id = user["id"]
            _ensure_profile_task_model(data_dir, user_id)
            profile_tasks_path = _user_lists_dir(data_dir, user_id).parent / "tasks.json"
            profile_document = read_json(profile_tasks_path)
            _validate_tasks_document(profile_document, profile_tasks_path)

            for source_task in profile_document["tasks"]:
                task = deepcopy(source_task)
                task.setdefault("owner_user_id", user_id)
                if task["id"] in tasks_by_id:
                    raise TodoListError(
                        f"Conflicting copies of task {task['id']} across profiles"
                    )
                tasks_by_id[task["id"]] = task

            for task_id, source_action in profile_document["pending_completions"].items():
                action = deepcopy(source_action)
                action.setdefault("actor_user_id", user_id)
                if task_id in pending and pending[task_id] != action:
                    raise TodoListError(
                        f"Conflicting pending actions for task {task_id} across profiles"
                    )
                pending[task_id] = action

            for source_schedule in profile_document.get("recurring_schedules", []):
                schedule = deepcopy(source_schedule)
                schedule.setdefault("owner_user_id", user_id)
                schedule["task_template"].setdefault("owner_user_id", user_id)
                if schedule["id"] in schedules_by_id:
                    raise TodoListError(
                        f"Conflicting recurring schedules with ID {schedule['id']} across profiles"
                    )
                schedules_by_id[schedule["id"]] = schedule

            blinders_undo_ids.update(
                profile_document.get("blinders_undo_task_ids", [])
            )
            previous_undo = profile_document.get("task_undo")
            if isinstance(previous_undo, dict) and previous_undo.get("action_id"):
                undo = deepcopy(previous_undo)
                for key in ("before", "after"):
                    snapshot = undo.get(key)
                    if isinstance(snapshot, dict):
                        snapshot.setdefault("owner_user_id", user_id)
                for key in ("before_pending", "after_pending"):
                    snapshot = undo.get(key)
                    if isinstance(snapshot, dict):
                        snapshot.setdefault("actor_user_id", user_id)
                task_undo[user_id] = undo

        shared_document = {
            "schema_version": 7,
            "tasks": list(tasks_by_id.values()),
            "pending_completions": pending,
            "blinders_undo_task_ids": sorted(blinders_undo_ids),
            "recurring_schedules": list(schedules_by_id.values()),
            "task_undo": task_undo,
        }
        _validate_tasks_document(shared_document, shared_path)
        atomic_write_json(shared_path, shared_document)
        atomic_write_json(
            marker_path,
            {
                "schema_version": 1,
                "ready": True,
                "backup_name": backup_name,
            },
        )


def _ensure_task_model(data_dir: Path, user_id: str) -> None:
    _ensure_shared_task_model(data_dir)
    _ensure_profile_task_model(data_dir, user_id)


def _validate_tasks_document(document: dict[str, Any], path: Path) -> None:
    version = document.get("schema_version")
    if type(version) is not int or version not in {1, 2, 3, 4, 5, 6, 7}:
        raise TodoListError(f"Invalid canonical task store in {path}")
    tasks = document.get("tasks")
    pending = document.get("pending_completions", {})
    if not isinstance(tasks, list) or not isinstance(pending, dict):
        raise TodoListError(f"Invalid canonical task store in {path}")
    schedules = document.get("recurring_schedules", [])
    if version >= 5 and not isinstance(schedules, list):
        raise TodoListError(f"Invalid recurring task schedules in {path}")
    blinders_undo_task_ids = document.get("blinders_undo_task_ids", [])
    if version >= 3 and (
        not isinstance(blinders_undo_task_ids, list)
        or not all(_is_uuid4(task_id) for task_id in blinders_undo_task_ids)
        or len(blinders_undo_task_ids) != len(set(blinders_undo_task_ids))
    ):
        raise TodoListError(f"Invalid Blinders undo snapshot in {path}")
    task_ids: set[str] = set()
    for task in tasks:
        if not isinstance(task, dict):
            raise TodoListError(f"Invalid task in {path}")
        _validate_task(task, task_ids, path)
        if version >= 2 and not _is_uuid4(task.get("project_id")):
            raise TodoListError(f"Invalid task project in {path}")
        if version >= 7 and not _is_uuid4(task.get("owner_user_id")):
            raise TodoListError(f"Invalid task owner in {path}")
    schedule_ids: set[str] = set()
    for schedule in schedules:
        if (
            not isinstance(schedule, dict)
            or not _is_uuid4(schedule.get("id"))
            or schedule["id"] in schedule_ids
            or type(schedule.get("active")) is not bool
            or type(schedule.get("next_run_at")) not in (int, float)
            or not math.isfinite(schedule["next_run_at"])
            or not isinstance(schedule.get("task_template"), dict)
            or not isinstance(schedule.get("pattern"), dict)
        ):
            raise TodoListError(f"Invalid recurring task schedule in {path}")
        if version >= 7 and not _is_uuid4(schedule.get("owner_user_id")):
            raise TodoListError(f"Invalid recurring task owner in {path}")
        template = dict(schedule["task_template"])
        if not _is_uuid4(template.get("project_id")):
            raise TodoListError(f"Invalid recurring task project in {path}")
        if version >= 7 and not _is_uuid4(template.get("owner_user_id")):
            raise TodoListError(f"Invalid recurring task template owner in {path}")
        template["id"] = str(uuid4())
        _validate_task(template, set(), path)
        pattern = schedule["pattern"]
        kind = pattern.get("kind")
        if (
            not isinstance(kind, str)
            or kind not in {"interval", "daily", "weekly", "monthly"}
            or not isinstance(pattern.get("time"), str)
            or re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", pattern["time"]) is None
        ):
            raise TodoListError(f"Invalid recurring task pattern in {path}")
        if kind == "interval" and (
            type(pattern.get("interval_days")) is not int
            or not 1 <= pattern["interval_days"] <= 365
        ):
            raise TodoListError(f"Invalid recurring task interval in {path}")
        if kind == "weekly" and (
            not isinstance(pattern.get("weekdays"), list)
            or not pattern["weekdays"]
            or any(
                type(day) is not int or not 0 <= day <= 6
                for day in pattern["weekdays"]
            )
            or len(pattern["weekdays"]) != len(set(pattern["weekdays"]))
        ):
            raise TodoListError(f"Invalid recurring task weekdays in {path}")
        if kind == "monthly" and (
            type(pattern.get("day_of_month")) is not int
            or not 1 <= pattern["day_of_month"] <= 31
        ):
            raise TodoListError(f"Invalid recurring task month day in {path}")
        schedule_ids.add(schedule["id"])
    for task_id, action in pending.items():
        if task_id not in task_ids or not _is_valid_pending_action(action):
            raise TodoListError(f"Invalid pending task action in {path}")
        if version >= 7 and not _is_uuid4(action.get("actor_user_id")):
            raise TodoListError(f"Invalid pending task actor in {path}")
    task_undo = document.get("task_undo")
    if version == 6 and task_undo is not None:
        _validate_task_undo_snapshot(task_undo, path)
    elif version >= 7:
        if not isinstance(task_undo, dict) or any(
            not _is_uuid4(user_id) for user_id in task_undo
        ):
            raise TodoListError(f"Invalid task undo snapshot in {path}")
        for snapshot in task_undo.values():
            _validate_task_undo_snapshot(snapshot, path)


def _validate_task_undo_snapshot(task_undo: Any, path: Path) -> None:
    if task_undo is not None:
        if (
            not isinstance(task_undo, dict)
            or not _is_uuid4(task_undo.get("action_id"))
            or task_undo.get("action") not in {"created", "edited", "deleted"}
            or not _is_uuid4(task_undo.get("task_id"))
            or type(task_undo.get("index")) is not int
            or task_undo["index"] < 0
        ):
            raise TodoListError(f"Invalid task undo snapshot in {path}")
        task_id = task_undo["task_id"]
        before = task_undo.get("before")
        after = task_undo.get("after")
        if (
            (before is not None and not _is_task_snapshot(before, task_id, path))
            or (after is not None and not _is_task_snapshot(after, task_id, path))
            or (before is None and after is None)
            or (task_undo["action"] == "created" and (before is not None or after is None))
            or (task_undo["action"] == "edited" and (before is None or after is None))
            or (task_undo["action"] == "deleted" and (before is None or after is not None))
        ):
            raise TodoListError(f"Invalid task undo snapshot in {path}")
        for key in ("before_pending", "after_pending"):
            pending_snapshot = task_undo.get(key)
            if pending_snapshot is not None and not _is_valid_pending_action(
                pending_snapshot
            ):
                raise TodoListError(f"Invalid task undo snapshot in {path}")


def _is_valid_pending_action(action: Any) -> bool:
    return (
        isinstance(action, dict)
        and _is_uuid4(action.get("entry_id"))
        and is_valid_task_status_key(action.get("previous_status"))
        and action.get("outcome", "completed") in {"completed", "rejected"}
        and type(action.get("expires_at")) in (int, float)
        and math.isfinite(action["expires_at"])
        and isinstance(action.get("variant_id", ""), str)
        and type(action.get("points", 0)) in (int, float)
        and math.isfinite(action.get("points", 0))
        and action.get("points", 0) >= 0
    )


def _is_task_snapshot(snapshot: Any, task_id: str, path: Path) -> bool:
    if not isinstance(snapshot, dict) or snapshot.get("id") != task_id:
        return False
    try:
        _validate_task(snapshot, set(), path)
    except TodoListError:
        return False
    return _is_uuid4(snapshot.get("project_id"))


def _validate_task(task: dict[str, Any], task_ids: set[str], path: Path) -> None:
    if not _is_uuid4(task.get("id")) or task["id"] in task_ids:
        raise TodoListError(f"Invalid or duplicate task ID in {path}")
    if not isinstance(task.get("task_name"), str) or not task["task_name"].strip():
        raise TodoListError(f"Invalid task name in {path}")
    if not isinstance(task.get("urgency"), str) or not task["urgency"].strip():
        raise TodoListError(f"Invalid task urgency in {path}")
    if not is_valid_task_status_key(task.get("status")):
        raise TodoListError(f"Invalid task status in {path}")
    if type(task.get("blinders")) is not bool:
        raise TodoListError(f"Invalid Blinders value in {path}")
    if not isinstance(task.get("notes"), str) or not isinstance(task.get("link"), str):
        raise TodoListError(f"Invalid task notes or link in {path}")
    if not isinstance(task.get("tags", []), list) or not all(
        isinstance(tag, str) and tag.strip() for tag in task.get("tags", [])
    ):
        raise TodoListError(f"Invalid task tags in {path}")
    if not isinstance(task.get("attributes", {}), dict) or not all(
        isinstance(key, str)
        and key.strip()
        and isinstance(value, str)
        for key, value in task.get("attributes", {}).items()
    ):
        raise TodoListError(f"Invalid task attributes in {path}")
    if "preset_id" in task and not isinstance(task["preset_id"], str):
        raise TodoListError(f"Invalid task preset ID in {path}")
    if "assigned_user_id" in task and (
        not isinstance(task["assigned_user_id"], str)
        or (task["assigned_user_id"] != "" and not _is_uuid4(task["assigned_user_id"]))
    ):
        raise TodoListError(f"Invalid task assigned user ID in {path}")
    if "owner_user_id" in task and not _is_uuid4(task["owner_user_id"]):
        raise TodoListError(f"Invalid task owner in {path}")
    if "mapping_enabled" in task and type(task["mapping_enabled"]) is not bool:
        raise TodoListError(f"Invalid task mapping setting in {path}")
    if "available_at" in task and (
        type(task["available_at"]) not in (int, float)
        or not math.isfinite(task["available_at"])
    ):
        raise TodoListError(f"Invalid task scheduled time in {path}")
    if "recurring_schedule_id" in task and not _is_uuid4(
        task["recurring_schedule_id"]
    ):
        raise TodoListError(f"Invalid recurring schedule reference in {path}")
    task_ids.add(task["id"])


def _tasks_path(data_dir: Path, user_id: str) -> Path:
    return data_dir / "tasks.json"


def _read_tasks_document(data_dir: Path, user_id: str) -> dict[str, Any]:
    _ensure_task_model(data_dir, user_id)
    path = _tasks_path(data_dir, user_id)
    document = read_json(path)
    document.setdefault("pending_completions", {})
    _validate_tasks_document(document, path)
    return document


def update_tasks_document(
    data_dir: str | Path,
    user_id: str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Atomically mutate the instance-wide canonical task collection."""
    root = Path(data_dir)
    _ensure_task_model(root, user_id)
    path = _tasks_path(root, user_id)

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        document.setdefault("pending_completions", {})
        document.setdefault("task_undo", {})
        _validate_tasks_document(document, path)
        previous_tasks = deepcopy(document["tasks"])
        previous_pending = deepcopy(document["pending_completions"])
        previous_undo = deepcopy(document["task_undo"].get(user_id))
        updated = updater(document)
        if (
            updated.get("task_undo", {}).get(user_id) == previous_undo
            and (
                updated.get("tasks") != previous_tasks
                or updated.get("pending_completions") != previous_pending
            )
        ):
            updated["task_undo"].pop(user_id, None)
        _validate_tasks_document(updated, path)
        return updated

    try:
        return update_json(path, apply)
    except FileNotFoundError as error:
        raise TodoListError(f"Missing shared task store in {path.parent}") from error


def create_list(
    data_dir: str | Path,
    user_id: str,
    name: str,
    *,
    filter_field: str = "tag",
    filter_operator: str = "contains",
    filter_value: str = "",
) -> dict[str, Any]:
    """Create a saved task view with one attribute filter."""
    root = Path(data_dir)
    _ensure_task_model(root, user_id)
    cleaned_name = _clean_text(name, "List name")
    field = _clean_text(filter_field, "Filter field")
    if field not in BUILTIN_FILTER_FIELDS and not field.startswith("attribute:"):
        field = f"attribute:{field}"
    if not isinstance(filter_operator, str):
        raise TodoListError("Filter operator must be text")
    operator = filter_operator.strip().lower()
    if not isinstance(filter_value, str):
        raise TodoListError("Filter value must be text")
    value = filter_value.strip()
    if not value:
        value = cleaned_name
    filter_rule = {"field": field, "operator": operator, "value": value}
    _validate_filter(filter_rule, Path("new list"))
    default_project_id = get_default_project_id(root, user_id)
    if field == "project_id":
        _require_project(root, user_id, value)
        default_project_id = value
    elif field == "assigned_user_id":
        _require_assigned_user(root, value)
    elif field == "urgency":
        _normalize_urgency(value)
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
                "filter": filter_rule,
                "filters": [filter_rule],
                "filter_mode": "all",
                "task_user_filter_enabled": False,
                "task_user_ids": [],
                "default_project_id": default_project_id,
                "default_assigned_user_id": (
                    value if field == "assigned_user_id" else ""
                ),
                "default_urgency": (
                    _normalize_urgency(value) if field == "urgency" else ""
                ),
                "default_tags": [],
                "default_attributes": {},
                "mapping_enabled": True,
                "status_buttons_enabled": True,
                "notes_enabled": False,
                "link_enabled": False,
                "tags_enabled": False,
                "attributes_enabled": False,
            }
            if create_json_if_absent(lists_dir / f"{list_id}.json", document):
                result.update({**document, "tasks": [], "pending_completions": {}})
                return result


def list_lists(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    """Return a user's lists sorted by case-insensitive name."""
    root = Path(data_dir)
    _ensure_task_model(root, user_id)
    lists_dir = _user_lists_dir(root, user_id)
    tasks_document = _read_tasks_document(root, user_id)
    documents = [
        _task_view(
            _read_list(path, path.stem),
            tasks_document,
            path.stem,
        )
        for path in list_json_files(lists_dir)
    ]
    return sorted(documents, key=lambda document: document["name"].casefold())


def get_list(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
) -> dict[str, Any]:
    """Return a saved view and its matching tasks."""
    root = Path(data_dir)
    if list_id == ALL_TASKS_ID:
        tasks_document = _read_tasks_document(root, user_id)
        settings = get_profile_settings(root, user_id)
        document = {
            "schema_version": 1,
            "id": ALL_TASKS_ID,
            "name": "All Tasks",
            "mapping_enabled": settings["all_tasks_mapping_enabled"],
            "status_buttons_enabled": settings["all_tasks_status_buttons_enabled"],
            "notes_enabled": settings["all_tasks_notes_enabled"],
            "link_enabled": settings["all_tasks_link_enabled"],
            "tags_enabled": settings["all_tasks_tags_enabled"],
            "attributes_enabled": settings["all_tasks_attributes_enabled"],
            "task_user_filter_enabled": settings[
                "all_tasks_task_user_filter_enabled"
            ],
            "task_user_ids": settings["all_tasks_task_user_ids"],
        }
        return _task_view(document, tasks_document, list_id)
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    tasks_document = _read_tasks_document(root, user_id)
    lists_dir = _user_lists_dir(root, user_id)
    document = _read_list(lists_dir / f"{list_id}.json", list_id)
    view = _task_view(document, tasks_document, list_id)
    view.setdefault("task_user_filter_enabled", False)
    view.setdefault("task_user_ids", [])
    return view


def get_list_across_users(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    *,
    task_user_ids: list[str] | None = None,
    task_user_filter_enabled: bool | None = None,
) -> dict[str, Any]:
    """Return a user's saved view over the instance-wide task collection."""
    root = Path(data_dir)
    view = get_list(root, user_id, list_id)
    selected_task_users = set(
        view.get("task_user_ids", [])
        if task_user_ids is None
        else task_user_ids
    )
    filter_task_users = (
        view.get("task_user_filter_enabled", False)
        if task_user_filter_enabled is None
        else task_user_filter_enabled
    )
    project_names = {
        project["id"]: project["name"]
        for project in read_json(root / "projects.json").get("projects", [])
    }
    criticality_levels_by_project: dict[
        tuple[str, str], list[dict[str, str]]
    ] = {}
    task_status_levels_by_project: dict[
        tuple[str, str], list[dict[str, str]]
    ] = {}
    tasks = []
    for task in view["tasks"]:
        task_owner_id = task.get("owner_user_id", "")
        if filter_task_users and task_owner_id not in selected_task_users:
            continue
        task["_task_store_user_id"] = task_owner_id
        task["_task_project_name"] = project_names.get(
            task.get("project_id", ""),
            "Default",
        )
        project_key = (task_owner_id, task.get("project_id", ""))
        if project_key not in criticality_levels_by_project:
            criticality_levels_by_project[project_key] = (
                get_effective_criticality_levels(root, *project_key)
            )
        if project_key not in task_status_levels_by_project:
            task_status_levels_by_project[project_key] = (
                get_effective_task_status_levels(root, *project_key)
            )
        task["_task_criticality_levels"] = (
            criticality_levels_by_project[project_key]
        )
        task["_task_status_levels"] = task_status_levels_by_project[project_key]
        tasks.append(task)

    task_ids = {task["id"] for task in tasks}
    view["tasks"] = tasks
    view["pending_completions"] = {
        task_id: pending
        for task_id, pending in view["pending_completions"].items()
        if task_id in task_ids
    }
    return view


def list_tasks_across_users(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    *,
    task_user_ids: list[str] | None = None,
    task_user_filter_enabled: bool | None = None,
    view_document: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return all selected profiles' tasks in configured status and priority order."""
    document = view_document
    if document is None:
        document = get_list_across_users(
            data_dir,
            user_id,
            list_id,
            task_user_ids=task_user_ids,
            task_user_filter_enabled=task_user_filter_enabled,
        )
    rank_maps: dict[str, dict[str, int]] = {}
    status_rank_maps: dict[str, dict[str, int]] = {}

    def task_sort_key(task: dict[str, Any]) -> tuple[int, int, str]:
        project_id = task.get("project_id", "")
        if project_id not in rank_maps:
            levels = task.get("_task_criticality_levels")
            if not isinstance(levels, list):
                levels = get_effective_criticality_levels(
                    data_dir,
                    task.get("owner_user_id", user_id),
                    project_id,
                )
            rank_maps[project_id] = criticality_rank_map(levels)
        if project_id not in status_rank_maps:
            status_levels = task.get("_task_status_levels")
            if not isinstance(status_levels, list):
                status_levels = get_effective_task_status_levels(
                    data_dir,
                    task.get("owner_user_id", user_id),
                    project_id,
                )
            status_rank_maps[project_id] = {
                level["key"]: index for index, level in enumerate(status_levels)
            }
        return (
            status_rank_maps[project_id].get(
                task["status"],
                len(status_rank_maps[project_id]),
            ),
            rank_maps[project_id].get(task["urgency"], len(rank_maps[project_id])),
            task["task_name"].casefold(),
        )

    return sorted(document["tasks"], key=task_sort_key)


def rename_list(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    name: str,
) -> dict[str, Any]:
    """Rename a saved list without modifying tasks or list ID."""
    if list_id == ALL_TASKS_ID:
        raise TodoListError("All Tasks cannot be renamed")
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    root = Path(data_dir)
    _ensure_task_model(root, user_id)
    cleaned_name = _clean_text(name, "List name")
    lists_dir = _user_lists_dir(root, user_id)
    updated: dict[str, Any] = {}

    with file_lock(lists_dir):
        for path in list_json_files(lists_dir):
            existing = _read_list(path, path.stem)
            if (
                existing["id"] != list_id
                and existing["name"].casefold() == cleaned_name.casefold()
            ):
                raise TodoListError(f"A list named {cleaned_name!r} already exists")

        def apply(document: dict[str, Any]) -> dict[str, Any]:
            document["name"] = cleaned_name
            return document

        document = update_list_document(root, user_id, list_id, apply)
        updated.update(_task_view(document, _read_tasks_document(root, user_id), list_id))
    return updated


def delete_list(data_dir: str | Path, user_id: str, list_id: str) -> None:
    """Delete a saved view without deleting its matching tasks."""
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    _ensure_task_model(Path(data_dir), user_id)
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


def _build_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_name: str,
    *,
    urgency: str | None = None,
    status: str = "na",
    blinders: bool = False,
    notes: str = "",
    link: str = "",
    tags: str | list[str] | None = None,
    attributes: str | dict[str, str] | None = None,
    preset_id: str = "",
    project_id: str | None = None,
    assigned_user_id: str | None = None,
) -> dict[str, Any]:
    """Build and validate a task using a view's filter and defaults."""
    cleaned_name = _clean_text(task_name, "Task name")
    normalized_status = _normalize_status(status)
    if type(blinders) is not bool:
        raise TodoListError("Blinders must be a boolean")
    if not isinstance(notes, str) or not isinstance(link, str):
        raise TodoListError("Notes and link must be text")
    if not isinstance(preset_id, str):
        raise TodoListError("Preset ID must be text")
    todo_list = get_list(data_dir, user_id, list_id) if list_id != ALL_TASKS_ID else None
    default_tags = todo_list.get("default_tags", []) if todo_list else []
    default_attributes = todo_list.get("default_attributes", {}) if todo_list else {}
    tag_values = default_tags if tags is None else tags
    attribute_values = default_attributes if attributes is None else attributes
    normalized_tags = _normalize_tags(tag_values)
    normalized_attributes = _normalize_attributes(attribute_values)
    view_project_id = (
        todo_list.get("default_project_id")
        or (
            todo_list.get("filter", {}).get("value")
            if todo_list.get("filter", {}).get("field") == "project_id"
            else ""
        )
        if todo_list
        else ""
    )
    selected_project_id = (
        project_id
        or view_project_id
        or get_default_project_id(data_dir, user_id)
    )
    _require_project(data_dir, user_id, selected_project_id)
    _require_task_status_for_project(
        data_dir,
        user_id,
        selected_project_id,
        normalized_status,
    )

    view_assigned_user_id = (
        todo_list.get("default_assigned_user_id", "")
        if todo_list
        else ""
    )
    raw_assignee = view_assigned_user_id if assigned_user_id is None else assigned_user_id
    cleaned_assignee = _require_assigned_user(data_dir, raw_assignee)

    effective_levels = get_effective_criticality_levels(
        data_dir, user_id, selected_project_id
    )
    view_urgency = todo_list.get("default_urgency", "") if todo_list else ""
    if urgency is not None:
        normalized_urgency = _require_criticality_for_project(
            data_dir, user_id, selected_project_id, urgency
        )
    elif view_urgency and view_urgency in {level["key"] for level in effective_levels}:
        normalized_urgency = view_urgency
    else:
        normalized_urgency = default_level_key(effective_levels)

    task = {
        "id": str(uuid4()),
        "task_name": cleaned_name,
        "urgency": normalized_urgency,
        "status": normalized_status,
        "blinders": blinders,
        "notes": notes,
        "link": link,
        "tags": normalized_tags,
        "attributes": normalized_attributes,
        "preset_id": preset_id,
        "project_id": selected_project_id,
        "assigned_user_id": cleaned_assignee,
        "owner_user_id": user_id,
        "mapping_enabled": True,
    }

    if todo_list:
        filters = _list_filter_rules(todo_list)
        if filters:
            _apply_filter_rules_to_new_task(
                task,
                filters,
                todo_list.get("filter_mode", "all"),
            )
    _require_project(data_dir, user_id, task["project_id"])
    _require_task_status_for_project(
        data_dir,
        user_id,
        task["project_id"],
        task["status"],
    )
    _require_assigned_user(data_dir, task["assigned_user_id"])
    _require_criticality_for_project(
        data_dir, user_id, task["project_id"], task["urgency"]
    )
    _validate_task(task, set(), Path("new task"))
    return task


def add_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_name: str,
    *,
    urgency: str | None = None,
    status: str = "na",
    blinders: bool = False,
    notes: str = "",
    link: str = "",
    tags: str | list[str] | None = None,
    attributes: str | dict[str, str] | None = None,
    preset_id: str = "",
    project_id: str | None = None,
    assigned_user_id: str | None = None,
    available_at: float | None = None,
    undo_action_id: str | None = None,
) -> dict[str, Any]:
    """Add a task to All Tasks, applying a saved view's filter and defaults when selected."""
    task = _build_task(
        data_dir,
        user_id,
        list_id,
        task_name,
        urgency=urgency,
        status=status,
        blinders=blinders,
        notes=notes,
        link=link,
        tags=tags,
        attributes=attributes,
        preset_id=preset_id,
        project_id=project_id,
        assigned_user_id=assigned_user_id,
    )
    if available_at is not None:
        if (
            type(available_at) not in (int, float)
            or not math.isfinite(available_at)
        ):
            raise TodoListError("Scheduled time must be a finite timestamp")
        task["available_at"] = float(available_at)
        _validate_task(task, set(), Path("scheduled task"))
    if undo_action_id is not None and not _is_uuid4(undo_action_id):
        raise TodoListError("Undo action ID must be a UUID")

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task_index = len(document["tasks"])
        _append_global_task(document, task)
        if undo_action_id is not None:
            document.setdefault("task_undo", {})[user_id] = {
                "action_id": undo_action_id,
                "action": "created",
                "task_id": task["id"],
                "before": None,
                "after": deepcopy(task),
                "before_pending": None,
                "after_pending": None,
                "index": task_index,
            }
        return document

    update_tasks_document(data_dir, user_id, apply)
    return dict(task)


def _append_global_task(
    document: dict[str, Any],
    task: dict[str, Any],
) -> dict[str, Any]:
    document["tasks"].append(task)
    return document


def clear_blinders(data_dir: str | Path, user_id: str) -> int:
    """Clear Blinders flags and persist the exact set for one-step undo."""
    cleared = 0

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal cleared
        snapshot = []
        for task in document["tasks"]:
            if task["blinders"]:
                snapshot.append(task["id"])
                task["blinders"] = False
        cleared = len(snapshot)
        document["blinders_undo_task_ids"] = snapshot
        return document

    update_tasks_document(data_dir, user_id, apply)
    return cleared


def undo_clear_blinders(data_dir: str | Path, user_id: str) -> int:
    """Restore the exact Blinders set captured by the most recent clear."""
    restored = 0

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal restored
        snapshot = set(document.get("blinders_undo_task_ids", []))
        if not snapshot:
            return document
        for task in document["tasks"]:
            task["blinders"] = task["id"] in snapshot
            restored += task["blinders"]
        document["blinders_undo_task_ids"] = []
        return document

    update_tasks_document(data_dir, user_id, apply)
    return restored


def _apply_filter_to_new_task(
    task: dict[str, Any],
    filter_rule: dict[str, str],
) -> None:
    field = filter_rule["field"]
    value = filter_rule["value"]
    if field == "tag":
        task["tags"] = _normalize_tags([*task["tags"], value])
    elif field.startswith("attribute:"):
        task["attributes"][field[10:]] = value
    elif field == "task_name":
        pass
    elif field == "status":
        task["status"] = _normalize_status(_status_filter_key(value))
    elif field == "urgency":
        task["urgency"] = _normalize_urgency(value)
    elif field == "project_id":
        task["project_id"] = value
    elif field == "assigned_user_id":
        task["assigned_user_id"] = value
    elif field == "blinders":
        if value.casefold() not in {"true", "false"}:
            raise TodoListError("A Blinders filter must be true or false")
        task["blinders"] = value.casefold() == "true"
    elif field in {"notes", "link", "preset_id"}:
        task[field] = value
    else:
        task["attributes"][field] = value


def _apply_filter_rules_to_new_task(
    task: dict[str, Any],
    filters: list[dict[str, str]],
    filter_mode: str,
) -> None:
    if filter_mode == "all":
        for filter_rule in filters:
            _apply_filter_to_new_task(task, filter_rule)
        matches = all(
            _task_matches_filter(task, filter_rule) for filter_rule in filters
        )
        if not matches:
            raise TodoListError("Could not apply this list's filters to the new task")
        return

    for filter_rule in filters:
        candidate = {
            **task,
            "tags": list(task["tags"]),
            "attributes": dict(task["attributes"]),
        }
        try:
            _apply_filter_to_new_task(candidate, filter_rule)
        except TodoListError:
            continue
        if any(
            _task_matches_filter(candidate, rule)
            for rule in filters
        ):
            task.update(candidate)
            return
    raise TodoListError("Could not apply this list's filters to the new task")


def update_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
    *,
    undo_action_id: str | None = None,
    actor_user_id: str | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """Update approved task fields without changing its stable ID."""
    unknown_fields = changes.keys() - _TASK_FIELDS
    if unknown_fields:
        raise TodoListError(f"Unsupported task fields: {', '.join(sorted(unknown_fields))}")

    normalized = _normalize_task_changes(changes)
    if undo_action_id is not None and not _is_uuid4(undo_action_id):
        raise TodoListError("Undo action ID must be a UUID")
    undo_user_id = actor_user_id or user_id
    if not _is_uuid4(undo_user_id):
        raise TodoListError("Task actor ID must be a UUID")
    if "project_id" in normalized:
        _require_project(data_dir, user_id, normalized["project_id"])
    if "assigned_user_id" in normalized:
        normalized["assigned_user_id"] = _require_assigned_user(
            data_dir, normalized["assigned_user_id"]
        )
    updated: dict[str, Any] = {}

    if list_id != ALL_TASKS_ID:
        get_list(data_dir, user_id, list_id)

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = _find_task(document, task_id)
        task_index = document["tasks"].index(task)
        before = deepcopy(task)
        before_pending = deepcopy(
            document.setdefault("pending_completions", {}).get(task_id)
        )
        target_project_id = normalized.get("project_id", task["project_id"])
        if "status" in normalized and normalized["status"] != task["status"]:
            normalized["status"] = _require_task_status_for_project(
                data_dir,
                user_id,
                target_project_id,
                normalized["status"],
            )
        if "urgency" in normalized:
            normalized["urgency"] = _require_criticality_for_project(
                data_dir, user_id, target_project_id, normalized["urgency"]
            )
        elif "project_id" in normalized:
            target_levels = get_effective_criticality_levels(
                data_dir, user_id, target_project_id
            )
            if task["urgency"] not in {level["key"] for level in target_levels}:
                task["urgency"] = default_level_key(target_levels)
        task.update(normalized)
        if "status" in normalized and normalized["status"] != "completed":
            document.setdefault("pending_completions", {}).pop(task_id, None)
        if undo_action_id is not None:
            document.setdefault("task_undo", {})[undo_user_id] = {
                "action_id": undo_action_id,
                "action": "edited",
                "task_id": task_id,
                "before": before,
                "after": deepcopy(task),
                "before_pending": before_pending,
                "after_pending": deepcopy(
                    document.setdefault("pending_completions", {}).get(task_id)
                ),
                "index": task_index,
            }
        updated.update(task)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return updated


def remove_task(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
    *,
    undo_action_id: str | None = None,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Remove and return a task from the canonical collection."""
    removed: dict[str, Any] = {}
    if undo_action_id is not None and not _is_uuid4(undo_action_id):
        raise TodoListError("Undo action ID must be a UUID")
    undo_user_id = actor_user_id or user_id
    if not _is_uuid4(undo_user_id):
        raise TodoListError("Task actor ID must be a UUID")

    if list_id != ALL_TASKS_ID:
        get_list(data_dir, user_id, list_id)

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = _find_task(document, task_id)
        task_index = document["tasks"].index(task)
        before = deepcopy(task)
        before_pending = deepcopy(
            document.setdefault("pending_completions", {}).get(task_id)
        )
        document["tasks"].remove(task)
        document.setdefault("pending_completions", {}).pop(task_id, None)
        if undo_action_id is not None:
            document.setdefault("task_undo", {})[undo_user_id] = {
                "action_id": undo_action_id,
                "action": "deleted",
                "task_id": task_id,
                "before": before,
                "after": None,
                "before_pending": before_pending,
                "after_pending": None,
                "index": task_index,
            }
        removed.update(task)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return removed


def undo_task_change(
    data_dir: str | Path,
    user_id: str,
    action_id: str,
) -> dict[str, Any]:
    """Undo the latest task creation, edit, or deletion if its state is unchanged."""
    if not _is_uuid4(action_id):
        raise TaskUndoNotFoundError("No matching task change is available to undo")
    result: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        undo = document.get("task_undo", {}).get(user_id)
        if not isinstance(undo, dict) or undo.get("action_id") != action_id:
            raise TaskUndoNotFoundError(
                "This task change is no longer available to undo"
            )
        task_id = undo["task_id"]
        current = next(
            (task for task in document["tasks"] if task["id"] == task_id),
            None,
        )
        current_pending = document.setdefault("pending_completions", {}).get(task_id)
        if current != undo["after"] or current_pending != undo["after_pending"]:
            raise TodoListError(
                "This task has changed since the action and can no longer be undone"
            )

        if undo["action"] == "created":
            document["tasks"].remove(current)
            document["pending_completions"].pop(task_id, None)
            result.update({"action": "created", "task": deepcopy(current)})
        elif undo["action"] == "edited":
            index = document["tasks"].index(current)
            document["tasks"][index] = deepcopy(undo["before"])
            if undo["before_pending"] is None:
                document["pending_completions"].pop(task_id, None)
            else:
                document["pending_completions"][task_id] = deepcopy(
                    undo["before_pending"]
                )
            result.update({"action": "edited", "task": deepcopy(undo["before"])})
        else:
            restored_task = deepcopy(undo["before"])
            document["tasks"].insert(
                min(undo["index"], len(document["tasks"])),
                restored_task,
            )
            if undo["before_pending"] is not None:
                document["pending_completions"][task_id] = deepcopy(
                    undo["before_pending"]
                )
            result.update({"action": "deleted", "task": restored_task})

        document["task_undo"].pop(user_id, None)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return result


def reassign_project_tasks(
    data_dir: str | Path,
    user_id: str,
    source_project_id: str,
    destination_project_id: str,
) -> int:
    """Move every task in one project into another project."""
    _require_project(data_dir, user_id, source_project_id)
    _require_project(data_dir, user_id, destination_project_id)
    moved = 0

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal moved
        for task in document["tasks"]:
            if task["project_id"] == source_project_id:
                task["project_id"] = destination_project_id
                moved += 1
        for schedule in document.get("recurring_schedules", []):
            template = schedule["task_template"]
            if template["project_id"] == source_project_id:
                template["project_id"] = destination_project_id
        return document

    update_tasks_document(data_dir, user_id, apply)
    return moved


def list_tasks(data_dir: str | Path, user_id: str, list_id: str) -> list[dict[str, Any]]:
    """Return tasks in configured status and criticality order."""
    document = get_list(data_dir, user_id, list_id)
    rank_maps: dict[str, dict[str, int]] = {}
    status_rank_maps: dict[str, dict[str, int]] = {}

    def task_sort_key(task: dict[str, Any]) -> tuple[int, int, str]:
        project_id = task.get("project_id", "")
        if project_id not in rank_maps:
            task_owner_id = task.get("owner_user_id", user_id)
            levels = get_effective_criticality_levels(
                data_dir,
                task_owner_id,
                project_id,
            )
            rank_maps[project_id] = criticality_rank_map(levels)
        if project_id not in status_rank_maps:
            status_levels = get_effective_task_status_levels(
                data_dir,
                task.get("owner_user_id", user_id),
                project_id,
            )
            status_rank_maps[project_id] = {
                level["key"]: index for index, level in enumerate(status_levels)
            }
        ranks = rank_maps[project_id]
        status_ranks = status_rank_maps[project_id]
        return (
            status_ranks.get(task["status"], len(status_ranks)),
            ranks.get(task["urgency"], len(ranks)),
            task["task_name"].casefold(),
        )

    return sorted(document["tasks"], key=task_sort_key)


def _update_list(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    update_list_document(data_dir, user_id, list_id, updater)


def update_list_document(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Atomically mutate one saved-view document."""
    _ensure_task_model(Path(data_dir), user_id)
    if not _is_uuid4(list_id):
        raise TodoListNotFoundError(f"No list exists with ID {list_id!r}")
    lists_dir = _user_lists_dir(Path(data_dir), user_id)
    path = lists_dir / f"{list_id}.json"

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        _validate_list(document, list_id, path)
        _normalize_list_filters(document)
        updated = updater(document)
        _normalize_list_filters(updated)
        _validate_list(updated, list_id, path)
        return updated

    try:
        return update_json(path, apply, document_type="user_list")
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
    if "preset_id" in normalized and not isinstance(normalized["preset_id"], str):
        raise TodoListError("Preset ID must be text")
    if "project_id" in normalized and not _is_uuid4(normalized["project_id"]):
        raise TodoListError("Project ID must be a UUID")
    if "assigned_user_id" in normalized:
        if not isinstance(normalized["assigned_user_id"], str) or (
            normalized["assigned_user_id"].strip()
            and not _is_uuid4(normalized["assigned_user_id"].strip())
        ):
            raise TodoListError("Assigned user ID must be a UUID")
        normalized["assigned_user_id"] = normalized["assigned_user_id"].strip()
    if "mapping_enabled" in normalized and type(normalized["mapping_enabled"]) is not bool:
        raise TodoListError("Mapping enabled must be a boolean")
    if "blinders" in normalized and type(normalized["blinders"]) is not bool:
        raise TodoListError("Blinders must be a boolean")
    if "tags" in normalized:
        normalized["tags"] = _normalize_tags(normalized["tags"])
    if "attributes" in normalized:
        normalized["attributes"] = _normalize_attributes(normalized["attributes"])
    for field in ("notes", "link"):
        if field in normalized and not isinstance(normalized[field], str):
            raise TodoListError(f"{field.title()} must be text")
    return normalized
