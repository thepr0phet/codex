import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Thread
from time import sleep

from codex.services.completion import (
    CompletionError,
    delete_task_outcome,
    edit_task_outcome,
    finalize_expired_completions,
    list_task_outcomes,
    run_completion_worker,
    set_task_status,
    undo_task_completion,
)
from codex.services.presets import create_preset
from codex.services.todo_lists import (
    add_task,
    create_list,
    get_list,
    list_tasks,
    update_task,
    update_list_document,
)
from codex.services.users import create_user
from codex.storage.csv_store import TASK_OUTCOMES_COLUMNS, read_csv_rows


class CompletionServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        self.user = create_user(self.data_dir, "Test User")
        self.todo_list = create_list(self.data_dir, self.user["id"], "Tasks")
        self.task = add_task(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            "Read",
            status="in_progress",
        )

    def outcomes(self):
        return read_csv_rows(
            self.data_dir / "task-outcomes.csv",
            TASK_OUTCOMES_COLUMNS,
        )

    def test_completion_is_pending_until_expiry_and_undo_restores_status(self):
        pending = set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )

        saved = get_list(self.data_dir, self.user["id"], self.todo_list["id"])
        self.assertEqual(pending["pending_completion"]["expires_at"], 103)
        self.assertEqual(saved["tasks"][0]["status"], "completed")
        self.assertEqual(len(self.outcomes()), 0)

        undo_task_completion(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            now=102,
        )

        saved = get_list(self.data_dir, self.user["id"], self.todo_list["id"])
        self.assertEqual(saved["tasks"][0]["status"], "in_progress")
        self.assertEqual(saved["pending_completions"], {})
        self.assertEqual(len(self.outcomes()), 0)

    def test_pending_completion_stays_visible_in_its_original_status_view(self):
        status_view = create_list(
            self.data_dir,
            self.user["id"],
            "In progress",
            filter_field="status",
            filter_operator="equals",
            filter_value="in_progress",
        )
        task = add_task(
            self.data_dir,
            self.user["id"],
            status_view["id"],
            "Finish report",
        )

        set_task_status(
            self.data_dir,
            self.user["id"],
            status_view["id"],
            task["id"],
            "completed",
            now=100,
        )

        pending_view = get_list(self.data_dir, self.user["id"], status_view["id"])
        pending_task = next(
            item for item in pending_view["tasks"] if item["id"] == task["id"]
        )
        self.assertEqual(pending_task["status"], "completed")

    def test_expired_completion_is_recorded_once_and_removed(self):
        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )

        self.assertEqual(
            finalize_expired_completions(self.data_dir, now=102.99),
            0,
        )
        self.assertEqual(
            finalize_expired_completions(self.data_dir, now=103),
            1,
        )
        self.assertEqual(
            finalize_expired_completions(self.data_dir, now=104),
            0,
        )
        self.assertEqual(
            list_tasks(self.data_dir, self.user["id"], self.todo_list["id"]),
            [],
        )
        outcomes = self.outcomes()
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["outcome"], "completed")
        self.assertEqual(outcomes[0]["points"], "0")
        self.assertEqual(outcomes[0]["task_id"], self.task["id"])

    def test_shared_task_completion_is_credited_to_the_active_profile(self):
        other_user = create_user(self.data_dir, "Other User")
        set_task_status(
            self.data_dir,
            other_user["id"],
            "all",
            self.task["id"],
            "completed",
            now=100,
        )

        self.assertEqual(finalize_expired_completions(self.data_dir, now=103), 1)

        outcome = self.outcomes()[0]
        self.assertEqual(outcome["user_id"], other_user["id"])
        self.assertEqual(outcome["task_id"], self.task["id"])

    def test_undo_after_expiry_is_rejected(self):
        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )

        with self.assertRaisesRegex(CompletionError, "undo window has expired"):
            undo_task_completion(
                self.data_dir,
                self.user["id"],
                self.todo_list["id"],
                self.task["id"],
                now=103,
            )

    def test_pending_rejection_can_be_undone(self):
        pending = set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "rejected",
            now=100,
        )

        self.assertEqual(
            pending["pending_action"]["expires_at"],
            103,
        )
        self.assertEqual(pending["pending_action"]["outcome"], "rejected")
        self.assertEqual(
            get_list(self.data_dir, self.user["id"], self.todo_list["id"])["tasks"][0]["status"],
            "rejected",
        )
        self.assertEqual(self.outcomes(), [])

        undo_task_completion(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            now=102,
        )

        saved = get_list(self.data_dir, self.user["id"], self.todo_list["id"])
        self.assertEqual(saved["tasks"][0]["status"], "in_progress")
        self.assertEqual(saved["pending_completions"], {})
        self.assertEqual(self.outcomes(), [])

    def test_expired_rejection_is_recorded_once_and_removed(self):
        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "rejected",
            now=100,
        )

        self.assertEqual(finalize_expired_completions(self.data_dir, now=102.99), 0)
        self.assertEqual(finalize_expired_completions(self.data_dir, now=103), 1)
        self.assertEqual(finalize_expired_completions(self.data_dir, now=104), 0)
        self.assertEqual(
            list_tasks(self.data_dir, self.user["id"], self.todo_list["id"]),
            [],
        )
        outcome = self.outcomes()[0]
        self.assertEqual(outcome["outcome"], "rejected")
        self.assertEqual(outcome["points"], "0")
        self.assertEqual(outcome["entry_id"], self.task["id"])

    def test_task_outcomes_can_be_edited_and_deleted_append_only(self):
        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )
        finalize_expired_completions(self.data_dir, now=103)
        outcome_entry = list_task_outcomes(self.data_dir)[0]

        edited = edit_task_outcome(
            self.data_dir,
            outcome_entry["entry_id"],
            user_id=self.user["id"],
            task_name="Read chapter",
            outcome="rejected",
            points=12,
        )
        self.assertEqual(edited["action"], "edit")
        self.assertEqual(edited["points"], "0")
        current = list_task_outcomes(self.data_dir)
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["task_name"], "Read chapter")
        self.assertEqual(current[0]["outcome"], "rejected")

        with self.assertRaisesRegex(CompletionError, "another user's"):
            delete_task_outcome(
                self.data_dir,
                outcome_entry["entry_id"],
                user_id="another-user",
            )

        deleted = delete_task_outcome(
            self.data_dir,
            outcome_entry["entry_id"],
            user_id=self.user["id"],
        )
        self.assertEqual(deleted["action"], "delete")
        self.assertEqual(list_task_outcomes(self.data_dir), [])
        self.assertEqual(
            [row["action"] for row in self.outcomes()],
            ["add", "edit", "delete"],
        )

    def test_simultaneous_completion_requests_share_one_pending_entry(self):
        barrier = Barrier(2)

        def complete():
            barrier.wait()
            return set_task_status(
                self.data_dir,
                self.user["id"],
                self.todo_list["id"],
                self.task["id"],
                "completed",
                now=100,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: complete(), range(2)))

        self.assertEqual(
            results[0]["pending_completion"]["entry_id"],
            results[1]["pending_completion"]["entry_id"],
        )
        self.assertEqual(len(self.outcomes()), 0)

    def test_background_worker_finalizes_expired_completions(self):
        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            undo_window_seconds=0.01,
        )
        stopping = Event()
        worker = Thread(
            target=run_completion_worker,
            args=(self.data_dir,),
            kwargs={"interval_seconds": 0.01, "stop_event": stopping},
        )
        worker.start()
        sleep(0.08)
        stopping.set()
        worker.join(timeout=1)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(self.outcomes()), 1)
        self.assertEqual(self.outcomes()[0]["outcome"], "completed")

    def test_mapped_formula_completion_uses_usual_minutes_and_selected_variant(self):
        preset = create_preset(
            self.data_dir,
            "Dishes",
            usual_minutes=15,
            effort_multiplier=2,
            variants=[{"name": "Quick", "multiplier": 0.5}],
        )
        update_task(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            preset_id=preset["id"],
        )

        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            variant_id=preset["variants"][0]["id"],
            now=100,
        )
        finalize_expired_completions(self.data_dir, now=103)

        self.assertEqual(self.outcomes()[0]["points"], "15")
        self.assertEqual(self.outcomes()[0]["project_id"], self.task["project_id"])
        self.assertEqual(self.outcomes()[0]["priority"], self.task["urgency"])

    def test_variant_can_be_changed_during_the_undo_window(self):
        preset = create_preset(
            self.data_dir,
            "Dishes",
            usual_minutes=15,
            effort_multiplier=2,
            variants=[{"name": "Quick", "multiplier": 0.5}],
        )
        update_task(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            preset_id=preset["id"],
        )
        first = set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )["pending_completion"]
        updated = set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            variant_id=preset["variants"][0]["id"],
            now=101,
        )["pending_completion"]

        self.assertEqual(updated["expires_at"], first["expires_at"])
        self.assertEqual(updated["points"], 15)
        finalize_expired_completions(self.data_dir, now=103)
        self.assertEqual(self.outcomes()[0]["points"], "15")

    def test_mapped_manual_completion_uses_saved_points_and_variant(self):
        preset = create_preset(
            self.data_dir,
            "Custom chores",
            mode="manual",
            manual_points=10,
            variants=[{"name": "Quick", "multiplier": 0.5}],
        )
        update_task(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            preset_id=preset["id"],
        )

        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            variant_id=preset["variants"][0]["id"],
            now=100,
        )
        finalize_expired_completions(self.data_dir, now=103)

        self.assertEqual(self.outcomes()[0]["points"], "5")

    def test_disabling_mapping_keeps_completed_task_at_zero_points(self):
        preset = create_preset(
            self.data_dir,
            "Dishes",
            usual_minutes=15,
            effort_multiplier=2,
        )
        update_task(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            preset_id=preset["id"],
        )
        update_list_document(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            lambda document: {**document, "mapping_enabled": False},
        )

        set_task_status(
            self.data_dir,
            self.user["id"],
            self.todo_list["id"],
            self.task["id"],
            "completed",
            now=100,
        )
        finalize_expired_completions(self.data_dir, now=103)

        self.assertEqual(self.outcomes()[0]["points"], "0")


if __name__ == "__main__":
    unittest.main()
