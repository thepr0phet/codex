import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from codex.services.projects import (
    create_project,
    delete_project,
    get_default_project_id,
)
from codex.services.task_schedules import (
    TaskScheduleError,
    create_recurring_task_schedule,
    next_scheduled_time,
    normalize_recurrence_pattern,
    parse_schedule_at,
    process_due_recurring_tasks,
    stop_recurring_task_schedule,
)
from codex.services.todo_lists import add_task, get_list, TodoListError
from codex.services.users import create_user
from codex.storage.json_store import read_json


class TaskScheduleTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        self.user = create_user(self.data_dir, "Test User")
        self.project_id = get_default_project_id(self.data_dir, self.user["id"])

    def test_one_time_task_is_hidden_until_its_scheduled_time(self):
        available_at = time.time() + 3600
        task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Review deployment",
            available_at=available_at,
        )

        self.assertNotIn(
            task["id"],
            {item["id"] for item in get_list(self.data_dir, self.user["id"], "all")["tasks"]},
        )
        with patch("codex.services.todo_lists.time.time", return_value=available_at + 1):
            visible_tasks = get_list(self.data_dir, self.user["id"], "all")["tasks"]
        self.assertIn(task["id"], {item["id"] for item in visible_tasks})

    def test_recurring_schedule_catches_up_once_and_can_be_stopped(self):
        now = datetime.now().replace(second=0, microsecond=0)
        start_at = (now - timedelta(days=10)).timestamp()
        pattern = normalize_recurrence_pattern(
            "interval",
            start_at=start_at,
            interval_days=3,
        )
        schedule = create_recurring_task_schedule(
            self.data_dir,
            self.user["id"],
            "all",
            "Check project status",
            start_at=start_at,
            pattern=pattern,
            project_id=self.project_id,
        )

        self.assertEqual(process_due_recurring_tasks(self.data_dir, now=now.timestamp()), 1)
        self.assertEqual(process_due_recurring_tasks(self.data_dir, now=now.timestamp()), 0)
        tasks = get_list(self.data_dir, self.user["id"], "all")["tasks"]
        self.assertEqual(len(tasks), 1)
        self.assertTrue(tasks[0]["recurring_schedule_active"])
        self.assertLessEqual(tasks[0]["available_at"], now.timestamp())

        store = read_json(self.data_dir / "users" / self.user["id"] / "tasks.json")
        following_run = store["recurring_schedules"][0]["next_run_at"]
        self.assertGreater(following_run, now.timestamp())
        self.assertEqual(
            process_due_recurring_tasks(self.data_dir, now=following_run),
            1,
        )
        with patch(
            "codex.services.todo_lists.time.time", return_value=following_run
        ):
            self.assertEqual(
                len(get_list(self.data_dir, self.user["id"], "all")["tasks"]),
                2,
            )

        updated_store = read_json(
            self.data_dir / "users" / self.user["id"] / "tasks.json"
        )
        next_run = updated_store["recurring_schedules"][0]["next_run_at"]
        stop_recurring_task_schedule(self.data_dir, self.user["id"], schedule["id"])
        self.assertEqual(
            process_due_recurring_tasks(self.data_dir, now=next_run + 86400),
            0,
        )
        with patch(
            "codex.services.todo_lists.time.time", return_value=next_run + 86400
        ):
            self.assertTrue(
                all(
                    not task["recurring_schedule_active"]
                    for task in get_list(self.data_dir, self.user["id"], "all")["tasks"]
                )
            )
        with self.assertRaisesRegex(TodoListError, "No active"):
            stop_recurring_task_schedule(self.data_dir, self.user["id"], schedule["id"])

    def test_weekly_and_monthly_patterns_use_calendar_dates(self):
        friday = datetime(2026, 11, 27, 8, 0)
        weekly = normalize_recurrence_pattern(
            "weekly",
            start_at=friday.timestamp(),
            weekdays=[0, 4],
        )
        next_weekday = datetime.fromtimestamp(
            next_scheduled_time(friday.timestamp(), weekly)
        )
        self.assertEqual(next_weekday, datetime(2026, 11, 30, 8, 0))

        month_end = datetime(2026, 1, 31, 8, 0)
        monthly = normalize_recurrence_pattern(
            "monthly",
            start_at=month_end.timestamp(),
            day_of_month=31,
        )
        next_month = datetime.fromtimestamp(
            next_scheduled_time(month_end.timestamp(), monthly)
        )
        self.assertEqual(next_month, datetime(2026, 2, 28, 8, 0))

    def test_schedule_validation_rejects_missing_dates_and_weekdays(self):
        with self.assertRaisesRegex(TaskScheduleError, "Choose a date and time"):
            parse_schedule_at("")
        with self.assertRaisesRegex(TaskScheduleError, "at least one"):
            normalize_recurrence_pattern(
                "weekly",
                start_at=datetime.now().timestamp(),
                weekdays=[],
            )

    def test_project_deletion_reassigns_recurring_task_templates(self):
        project = create_project(self.data_dir, self.user["id"], "Work")
        start_at = (datetime.now() + timedelta(days=1)).timestamp()
        pattern = normalize_recurrence_pattern(
            "daily",
            start_at=start_at,
        )
        create_recurring_task_schedule(
            self.data_dir,
            self.user["id"],
            "all",
            "Check project status",
            start_at=start_at,
            pattern=pattern,
            project_id=project["id"],
        )

        delete_project(self.data_dir, self.user["id"], project["id"])

        store = read_json(self.data_dir / "users" / self.user["id"] / "tasks.json")
        self.assertEqual(
            store["recurring_schedules"][0]["task_template"]["project_id"],
            self.project_id,
        )


if __name__ == "__main__":
    unittest.main()
