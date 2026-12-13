"""Server-owned task completion windows and outcome logging."""

import logging
import math
from pathlib import Path
from threading import Event
from time import time
from typing import Any
from uuid import uuid4

from codex.services.points import eastern_timestamp
from codex.services.presets import (
    PresetError,
    calculate_preset_points,
    list_presets,
)
from codex.services.projects import get_effective_task_status_levels
from codex.services.todo_lists import (
    TaskNotFoundError,
    TodoListError,
    _find_task,
    get_list,
    update_tasks_document,
)
from codex.services.task_status import is_valid_task_status_key
from codex.services.users import list_users
from codex.storage.csv_store import (
    TASK_OUTCOMES_COLUMNS,
    append_csv_row,
    read_csv_rows,
)


_LOGGER = logging.getLogger(__name__)
_DEFAULT_UNDO_WINDOW = 3.0


class CompletionError(ValueError):
    """Raised when a task completion or undo cannot be applied."""


def _append_outcome_once(data_dir: Path, row: dict[str, str]) -> None:
    path = data_dir / "task-outcomes.csv"
    if any(
        existing["entry_id"] == row["entry_id"] and existing["action"] != "delete"
        for existing in read_csv_rows(path, TASK_OUTCOMES_COLUMNS)
    ):
        return
    append_csv_row(path, TASK_OUTCOMES_COLUMNS, row)


def _outcome_row(
    *,
    user_id: str,
    task: dict[str, Any],
    outcome: str,
    entry_id: str,
    points: float = 0,
) -> dict[str, str]:
    return {
        "row_id": str(uuid4()),
        "timestamp_et": eastern_timestamp(),
        "user_id": user_id,
        "entry_id": entry_id,
        "task_id": task["id"],
        "task_name": task["task_name"],
        "outcome": outcome,
        "project_id": task.get("project_id", ""),
        "priority": task.get("urgency", ""),
        "points": f"{points:.2f}".rstrip("0").rstrip("."),
        "action": "add",
    }


def list_task_outcomes(data_dir: str | Path) -> list[dict[str, str]]:
    rows = read_csv_rows(Path(data_dir) / "task-outcomes.csv", TASK_OUTCOMES_COLUMNS)
    latest: dict[str, tuple[int, dict[str, str]]] = {}
    for index, row in enumerate(rows):
        latest[row["entry_id"]] = (index, row)
    return sorted(
        (row for _, row in latest.values() if row["action"] != "delete"),
        key=lambda entry: latest[entry["entry_id"]][0],
        reverse=True,
    )


def _current_outcome(data_dir: str | Path, entry_id: str) -> dict[str, str]:
    rows = read_csv_rows(Path(data_dir) / "task-outcomes.csv", TASK_OUTCOMES_COLUMNS)
    latest = next((row for row in reversed(rows) if row["entry_id"] == entry_id), None)
    if latest is None or latest["action"] == "delete":
        raise CompletionError(f"No active task outcome exists with ID {entry_id!r}")
    return latest


def _append_outcome_revision(
    data_dir: str | Path,
    entry: dict[str, str],
    *,
    action: str,
) -> dict[str, str]:
    row = {
        **entry,
        "row_id": str(uuid4()),
        "timestamp_et": eastern_timestamp(),
        "action": action,
    }
    append_csv_row(
        Path(data_dir) / "task-outcomes.csv",
        TASK_OUTCOMES_COLUMNS,
        row,
    )
    return row


def edit_task_outcome(
    data_dir: str | Path,
    entry_id: str,
    *,
    user_id: str,
    task_name: str,
    outcome: str,
    points: Any,
) -> dict[str, str]:
    entry = _current_outcome(data_dir, entry_id)
    if entry["user_id"] != user_id:
        raise CompletionError("Cannot edit another user's task outcome")
    name = task_name.strip() if isinstance(task_name, str) else ""
    if not name:
        raise CompletionError("Task name must not be empty")
    normalized_outcome = outcome.strip().lower() if isinstance(outcome, str) else ""
    if normalized_outcome not in {"completed", "rejected"}:
        raise CompletionError("Outcome must be completed or rejected")
    if isinstance(points, bool):
        raise CompletionError("Points must be a non-negative number")
    try:
        amount = float(points)
    except (TypeError, ValueError) as error:
        raise CompletionError("Points must be a non-negative number") from error
    if not math.isfinite(amount) or amount < 0:
        raise CompletionError("Points must be a non-negative number")

    updated = {
        **entry,
        "task_name": name,
        "outcome": normalized_outcome,
        "points": (
            "0"
            if normalized_outcome == "rejected"
            else f"{amount:.2f}".rstrip("0").rstrip(".")
        ),
    }
    return _append_outcome_revision(data_dir, updated, action="edit")


def delete_task_outcome(
    data_dir: str | Path,
    entry_id: str,
    *,
    user_id: str,
) -> dict[str, str]:
    entry = _current_outcome(data_dir, entry_id)
    if entry["user_id"] != user_id:
        raise CompletionError("Cannot delete another user's task outcome")
    return _append_outcome_revision(data_dir, entry, action="delete")


def set_task_status(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
    status: str,
    *,
    variant_id: str | None = None,
    now: float | None = None,
    undo_window_seconds: float = _DEFAULT_UNDO_WINDOW,
) -> dict[str, Any]:
    """Apply a status change, deferring completion and rejection."""
    normalized = status.strip().lower() if isinstance(status, str) else ""
    if not is_valid_task_status_key(normalized):
        raise TodoListError("Status must be a valid Task Status key")
    if (
        isinstance(undo_window_seconds, bool)
        or type(undo_window_seconds) not in (int, float)
        or not math.isfinite(undo_window_seconds)
        or undo_window_seconds < 0
    ):
        raise CompletionError("Undo window must be a non-negative number")
    current_time = time() if now is None else now
    root = Path(data_dir)
    view = get_list(root, user_id, list_id)
    target_task = next(
        (item for item in view["tasks"] if item["id"] == task_id),
        None,
    )
    if target_task is None:
        raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
    allowed_statuses = {
        level["key"]
        for level in get_effective_task_status_levels(
            root,
            target_task.get("owner_user_id", user_id),
            target_task.get("project_id", ""),
        )
    }
    if normalized not in allowed_statuses and normalized != target_task["status"]:
        raise TodoListError("Selected Task Status is not available for this Project")
    result: dict[str, Any] = {}
    presets: list[dict[str, Any]] | None = None

    def completion_points(task: dict[str, Any]) -> float:
        nonlocal presets
        if (
            not view.get("mapping_enabled", True)
            or not task.get("mapping_enabled", True)
            or not task.get("preset_id")
        ):
            return 0
        if presets is None:
            presets = list_presets(root)
        preset = next(
            (item for item in presets if item["id"] == task["preset_id"]),
            None,
        )
        if preset is None:
            raise CompletionError("The mapped preset no longer exists")
        try:
            return calculate_preset_points(
                preset,
                variant_id=variant_id or None,
            )
        except PresetError as error:
            raise CompletionError(str(error)) from error

    def update(document: dict[str, Any]) -> dict[str, Any]:
        pending = document.setdefault("pending_completions", {})
        task = _find_task(document, task_id)

        if normalized in {"completed", "rejected"}:
            existing = pending.get(task_id)
            if (
                normalized == "completed"
                and existing
                and existing.get("outcome", "completed") == "completed"
            ):
                existing["points"] = completion_points(task)
                existing["variant_id"] = variant_id or ""
                result.update(task)
                result["pending_completion"] = existing
                result["pending_action"] = existing
                return document
            if (
                normalized == "completed"
                and task["status"] == "completed"
                and not existing
            ):
                result.update(task)
                result["pending_completion"] = None
                result["pending_action"] = None
                return document
            previous_status = (
                existing["previous_status"] if existing else task["status"]
            )
            action = {
                "entry_id": str(uuid4()) if normalized == "completed" else task_id,
                "outcome": normalized,
                "previous_status": previous_status,
                "expires_at": current_time + undo_window_seconds,
                "variant_id": variant_id or "",
                "points": 0,
                "actor_user_id": user_id,
            }
            if normalized == "completed":
                action["points"] = completion_points(task)
            task["status"] = normalized
            pending[task_id] = action
            result.update(task)
            result["pending_completion"] = (
                action if normalized == "completed" else None
            )
            result["pending_action"] = action
            return document

        task["status"] = normalized
        pending.pop(task_id, None)
        result.update(task)
        result["pending_completion"] = None
        result["pending_action"] = None
        return document

    update_tasks_document(root, user_id, update)
    return result


def undo_task_completion(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_id: str,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Cancel an unexpired task action and restore its previous status."""
    current_time = time() if now is None else now
    get_list(data_dir, user_id, list_id)
    result: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        pending = document.setdefault("pending_completions", {})
        action = pending.get(task_id)
        if action is None:
            raise CompletionError("This task action is no longer pending")
        if action["expires_at"] <= current_time:
            raise CompletionError("The undo window has expired")
        task = _find_task(document, task_id)
        task["status"] = action["previous_status"]
        del pending[task_id]
        result.update(task)
        return document

    try:
        update_tasks_document(data_dir, user_id, update)
    except TaskNotFoundError as error:
        raise CompletionError("This task no longer exists") from error
    return result


def finalize_expired_completions(
    data_dir: str | Path,
    *,
    now: float | None = None,
) -> int:
    """Record and remove tasks whose server-side status window expired."""
    root = Path(data_dir)
    current_time = time() if now is None else now

    users = list_users(root)
    if not users:
        return 0
    store_user_id = users[0]["id"]
    finalized_for_store = 0

    def update(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal finalized_for_store
        pending = document.setdefault("pending_completions", {})
        tasks_by_id = {task["id"]: task for task in document["tasks"]}
        expired = [
            (task_id, completion)
            for task_id, completion in pending.items()
            if completion["expires_at"] <= current_time
        ]
        for task_id, completion in expired:
            task = tasks_by_id.get(task_id)
            if task is not None:
                outcome = completion.get("outcome", "completed")
                _append_outcome_once(
                    root,
                    _outcome_row(
                        user_id=completion.get(
                            "actor_user_id",
                            task.get("owner_user_id", store_user_id),
                        ),
                        task=task,
                        outcome=outcome,
                        entry_id=completion["entry_id"],
                        points=float(completion.get("points", 0)),
                    ),
                )
                document["tasks"].remove(task)
            del pending[task_id]
            finalized_for_store += 1
        return document

    update_tasks_document(root, store_user_id, update)
    return finalized_for_store


def run_completion_worker(
    data_dir: str | Path,
    *,
    interval_seconds: float = 0.25,
    stop_event: Event | None = None,
) -> None:
    """Finalize expired completions continuously for the running server."""
    stopping = stop_event or Event()
    while not stopping.is_set():
        try:
            finalize_expired_completions(data_dir)
        except Exception:
            _LOGGER.exception("Could not finalize expired task completions")
        stopping.wait(interval_seconds)
