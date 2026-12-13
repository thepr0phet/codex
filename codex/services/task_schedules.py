"""Time-based task scheduling and recurring task creation."""

import calendar
from datetime import datetime, time as datetime_time, timedelta
import logging
import math
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

from codex.services.todo_lists import (
    TaskNotFoundError,
    TodoListError,
    _normalize_task_changes,
    _build_task,
    _read_tasks_document,
    update_tasks_document,
)
from codex.services.users import list_users


_LOGGER = logging.getLogger(__name__)
_MAX_CATCH_UP_STEPS = 100_000


class TaskScheduleError(ValueError):
    """Raised when a time-based task schedule is invalid."""


def find_recurring_schedule_owner(data_dir: str | Path, schedule_id: str) -> str:
    """Find the profile that created an active recurring schedule."""
    root = Path(data_dir)
    users = list_users(root)
    if users:
        schedules = _read_tasks_document(root, users[0]["id"]).get(
            "recurring_schedules", []
        )
        schedule = next(
            (
                item
                for item in schedules
                if item.get("id") == schedule_id and item.get("active")
            ),
            None,
        )
        if schedule is not None:
            return schedule.get("owner_user_id", users[0]["id"])
    raise TaskScheduleError(
        f"No active recurring task schedule exists with ID {schedule_id!r}"
    )


def list_time_based_tasks(
    data_dir: str | Path,
    user_id: str,
) -> dict[str, list[dict[str, Any]]]:
    """Return shared one-time scheduled tasks and recurring schedules."""
    document = _read_tasks_document(Path(data_dir), user_id)
    scheduled_tasks = [
        dict(task)
        for task in document["tasks"]
        if "available_at" in task and "recurring_schedule_id" not in task
    ]
    scheduled_tasks.sort(
        key=lambda task: (task["available_at"], task["task_name"].casefold())
    )
    generated_tasks = [
        dict(task)
        for task in document["tasks"]
        if "recurring_schedule_id" in task
    ]
    generated_tasks.sort(
        key=lambda task: (task.get("available_at", 0), task["task_name"].casefold())
    )
    schedules = [dict(schedule) for schedule in document.get("recurring_schedules", [])]
    schedules.sort(key=lambda schedule: (schedule["next_run_at"], schedule["id"]))
    return {
        "scheduled_tasks": scheduled_tasks,
        "generated_tasks": generated_tasks,
        "recurring_schedules": schedules,
    }


def list_time_based_activity(
    data_dir: str | Path,
    user_id: str,
) -> dict[str, list[dict[str, Any]]]:
    """Return scheduled task data with local-time labels for activity views."""
    activity = list_time_based_tasks(data_dir, user_id)
    for task in (
        *activity["scheduled_tasks"],
        *activity["generated_tasks"],
    ):
        task["scheduled_label"] = datetime.fromtimestamp(
            task.get("available_at", 0)
        ).strftime("%a, %b %d, %Y at %I:%M %p")
    weekday_names = (
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    )
    for schedule in activity["recurring_schedules"]:
        pattern = schedule["pattern"]
        if pattern["kind"] == "interval":
            schedule["repeat_label"] = f"Every {pattern['interval_days']} days"
        elif pattern["kind"] == "daily":
            schedule["repeat_label"] = "Every day"
        elif pattern["kind"] == "weekly":
            schedule["repeat_label"] = "Every " + ", ".join(
                weekday_names[day] for day in pattern["weekdays"]
            )
        else:
            schedule["repeat_label"] = f"Monthly on day {pattern['day_of_month']}"
        schedule["next_run_label"] = datetime.fromtimestamp(
            schedule["next_run_at"]
        ).strftime("%a, %b %d, %Y at %I:%M %p")
    return activity


def parse_schedule_at(value: str) -> float:
    """Interpret a datetime-local value in the server's local timezone."""
    if not isinstance(value, str) or not value.strip():
        raise TaskScheduleError("Choose a date and time for this task")
    try:
        scheduled = datetime.fromisoformat(value)
    except ValueError as error:
        raise TaskScheduleError("Enter a valid scheduled date and time") from error
    if scheduled.tzinfo is not None:
        raise TaskScheduleError("Scheduled times must use the instance's local timezone")
    timestamp = scheduled.timestamp()
    round_trip = datetime.fromtimestamp(timestamp).replace(second=0, microsecond=0)
    if round_trip != scheduled.replace(second=0, microsecond=0):
        raise TaskScheduleError("That local time does not exist because of a clock change")
    return timestamp


def normalize_recurrence_pattern(
    kind: str,
    *,
    start_at: float,
    interval_days: str | int = 1,
    weekdays: list[str] | list[int] | None = None,
    day_of_month: str | int = 1,
) -> dict[str, Any]:
    if not isinstance(kind, str) or kind not in {"interval", "daily", "weekly", "monthly"}:
        raise TaskScheduleError("Choose a supported repeat pattern")
    if type(start_at) not in (int, float) or not math.isfinite(start_at):
        raise TaskScheduleError("Choose a valid schedule start time")
    start_time = datetime.fromtimestamp(float(start_at)).strftime("%H:%M")
    pattern: dict[str, Any] = {"kind": kind, "time": start_time}
    if kind == "interval":
        try:
            days = int(interval_days)
        except (TypeError, ValueError) as error:
            raise TaskScheduleError("Repeat interval must be a whole number of days") from error
        if not 1 <= days <= 365:
            raise TaskScheduleError("Repeat interval must be between 1 and 365 days")
        pattern["interval_days"] = days
    elif kind == "weekly":
        selected: set[int] = set()
        try:
            selected = {int(day) for day in weekdays or []}
        except (TypeError, ValueError) as error:
            raise TaskScheduleError("Choose valid weekdays") from error
        if not selected or any(day < 0 or day > 6 for day in selected):
            raise TaskScheduleError("Choose at least one valid weekday")
        pattern["weekdays"] = sorted(selected)
    elif kind == "monthly":
        try:
            day = int(day_of_month)
        except (TypeError, ValueError) as error:
            raise TaskScheduleError("Choose a valid day of the month") from error
        if not 1 <= day <= 31:
            raise TaskScheduleError("Day of the month must be between 1 and 31")
        pattern["day_of_month"] = day
    return pattern


def next_scheduled_time(timestamp: float, pattern: dict[str, Any]) -> float:
    """Return the next occurrence using local wall-clock time."""
    current = datetime.fromtimestamp(timestamp)
    hour, minute = (int(part) for part in pattern["time"].split(":"))
    kind = pattern["kind"]
    if kind == "interval":
        next_date = current.date() + timedelta(days=pattern["interval_days"])
    elif kind == "daily":
        next_date = current.date() + timedelta(days=1)
    elif kind == "weekly":
        next_date = next(
            current.date() + timedelta(days=offset)
            for offset in range(1, 8)
            if (current.date() + timedelta(days=offset)).weekday()
            in pattern["weekdays"]
        )
    elif kind == "monthly":
        year = current.year + (1 if current.month == 12 else 0)
        month = 1 if current.month == 12 else current.month + 1
        day = min(pattern["day_of_month"], calendar.monthrange(year, month)[1])
        next_date = current.date().replace(year=year, month=month, day=day)
    else:
        raise TaskScheduleError("Stored repeat pattern is not supported")
    target = datetime.combine(next_date, datetime_time(hour, minute))
    next_timestamp = target.timestamp()
    if next_timestamp <= timestamp:
        return next_scheduled_time(next_timestamp, pattern)
    return next_timestamp


def create_recurring_task_schedule(
    data_dir: str | Path,
    user_id: str,
    list_id: str,
    task_name: str,
    *,
    start_at: float,
    pattern: dict[str, Any],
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
    """Persist a recurring schedule without creating its first task early."""
    if not isinstance(pattern, dict):
        raise TaskScheduleError("Choose a supported repeat pattern")
    if type(start_at) not in (int, float) or not math.isfinite(start_at):
        raise TaskScheduleError("Choose a valid schedule start time")
    first_run = float(start_at)
    pattern = normalize_recurrence_pattern(
        str(pattern.get("kind", "")),
        start_at=first_run,
        interval_days=pattern.get("interval_days", 1),
        weekdays=pattern.get("weekdays"),
        day_of_month=pattern.get("day_of_month", 1),
    )
    template = _build_task(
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
    template.pop("id")
    schedule = {
        "id": str(uuid4()),
        "owner_user_id": user_id,
        "task_template": template,
        "pattern": dict(pattern),
        "next_run_at": first_run,
        "active": True,
    }

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        document.setdefault("recurring_schedules", []).append(schedule)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return dict(schedule)


def stop_recurring_task_schedule(
    data_dir: str | Path,
    user_id: str,
    schedule_id: str,
) -> None:
    stopped = False

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal stopped
        for schedule in document.get("recurring_schedules", []):
            if schedule["id"] == schedule_id and schedule["active"]:
                schedule["active"] = False
                stopped = True
                break
        return document

    update_tasks_document(data_dir, user_id, apply)
    if not stopped:
        raise TodoListError(f"No active recurring task schedule exists with ID {schedule_id!r}")


def update_one_time_scheduled_task(
    data_dir: str | Path,
    user_id: str,
    task_id: str,
    *,
    task_name: str,
    available_at: float,
) -> dict[str, Any]:
    """Edit a one-time task's title and scheduled appearance time."""
    if type(available_at) not in (int, float) or not math.isfinite(available_at):
        raise TaskScheduleError("Choose a valid schedule time")
    changes = _normalize_task_changes({"task_name": task_name})
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = next((item for item in document["tasks"] if item["id"] == task_id), None)
        if task is None:
            raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
        if "available_at" not in task or "recurring_schedule_id" in task:
            raise TaskScheduleError("This is not a one-time scheduled task")
        if task["status"] in {"completed", "rejected"}:
            raise TaskScheduleError("Completed or rejected tasks cannot be rescheduled")
        task.update(changes)
        task["available_at"] = float(available_at)
        updated.update(task)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return updated


def remove_one_time_scheduled_task(
    data_dir: str | Path,
    user_id: str,
    task_id: str,
) -> dict[str, Any]:
    """Remove a one-time scheduled task without affecting recurring tasks."""
    removed: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        task = next((item for item in document["tasks"] if item["id"] == task_id), None)
        if task is None:
            raise TaskNotFoundError(f"No task exists with ID {task_id!r}")
        if "available_at" not in task or "recurring_schedule_id" in task:
            raise TaskScheduleError("This is not a one-time scheduled task")
        document["tasks"].remove(task)
        document.setdefault("pending_completions", {}).pop(task_id, None)
        removed.update(task)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return removed


def update_recurring_task_schedule(
    data_dir: str | Path,
    user_id: str,
    schedule_id: str,
    *,
    task_name: str,
    next_run_at: float,
    pattern: dict[str, Any],
) -> dict[str, Any]:
    """Edit a recurring schedule while preserving its generated task history."""
    if type(next_run_at) not in (int, float) or not math.isfinite(next_run_at):
        raise TaskScheduleError("Choose a valid next occurrence time")
    normalized_pattern = normalize_recurrence_pattern(
        str(pattern.get("kind", "")),
        start_at=float(next_run_at),
        interval_days=pattern.get("interval_days", 1),
        weekdays=pattern.get("weekdays"),
        day_of_month=pattern.get("day_of_month", 1),
    )
    normalized_name = _normalize_task_changes({"task_name": task_name})["task_name"]
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        schedule = next(
            (item for item in document.get("recurring_schedules", []) if item["id"] == schedule_id),
            None,
        )
        if schedule is None:
            raise TaskScheduleError(
                f"No recurring task schedule exists with ID {schedule_id!r}"
            )
        schedule["task_template"]["task_name"] = normalized_name
        schedule["next_run_at"] = float(next_run_at)
        schedule["pattern"] = normalized_pattern
        updated.update(schedule)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return updated


def remove_recurring_task_schedule(
    data_dir: str | Path,
    user_id: str,
    schedule_id: str,
) -> dict[str, Any]:
    """Remove a recurring schedule while keeping already-generated tasks."""
    removed: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        schedules = document.get("recurring_schedules", [])
        schedule = next((item for item in schedules if item["id"] == schedule_id), None)
        if schedule is None:
            raise TaskScheduleError(
                f"No recurring task schedule exists with ID {schedule_id!r}"
            )
        schedules.remove(schedule)
        removed.update(schedule)
        return document

    update_tasks_document(data_dir, user_id, apply)
    return removed


def process_due_recurring_tasks(
    data_dir: str | Path,
    *,
    now: float | None = None,
) -> int:
    """Create one task per due schedule, collapsing offline misses to the latest."""
    root = Path(data_dir)
    current_time = now if now is not None else datetime.now().timestamp()
    users = list_users(root)
    if not users:
        return 0
    user_id = users[0]["id"]
    created = 0
    try:
        stored = _read_tasks_document(root, user_id)
        if not any(
            schedule["active"] and schedule["next_run_at"] <= current_time
            for schedule in stored.get("recurring_schedules", [])
        ):
            return 0

        user_created = 0

        def apply(document: dict[str, Any]) -> dict[str, Any]:
            nonlocal user_created
            for schedule in document.get("recurring_schedules", []):
                if not schedule["active"] or schedule["next_run_at"] > current_time:
                    continue
                latest_due = schedule["next_run_at"]
                next_run = latest_due
                steps = 0
                while next_run <= current_time:
                    latest_due = next_run
                    advanced = next_scheduled_time(next_run, schedule["pattern"])
                    if advanced <= next_run:
                        raise TaskScheduleError("Repeat pattern did not advance time")
                    next_run = advanced
                    steps += 1
                    if steps > _MAX_CATCH_UP_STEPS:
                        raise TaskScheduleError(
                            "Too many missed task occurrences to process safely"
                        )
                task = {
                    **schedule["task_template"],
                    "id": str(uuid4()),
                    "available_at": float(latest_due),
                    "recurring_schedule_id": schedule["id"],
                }
                document["tasks"].append(task)
                schedule["next_run_at"] = float(next_run)
                user_created += 1
            return document

        update_tasks_document(root, user_id, apply)
        created = user_created
    except (TodoListError, TaskScheduleError):
        _LOGGER.exception("Could not create due recurring tasks in the shared store")
    return created


def run_task_schedule_worker(
    data_dir: str | Path,
    *,
    interval_seconds: float = 1.0,
    stop_event: Event | None = None,
) -> None:
    """Create due recurring tasks continuously for the running server."""
    stopping = stop_event or Event()
    while not stopping.is_set():
        try:
            process_due_recurring_tasks(data_dir)
        except Exception:
            _LOGGER.exception("Could not process recurring task schedules")
        stopping.wait(interval_seconds)
