from concurrent.futures import ThreadPoolExecutor
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

from codex.services.todo_lists import (
    TaskNotFoundError,
    TodoListError,
    TodoListNotFoundError,
    add_task,
    clear_blinders,
    create_list,
    delete_list,
    get_list,
    list_lists,
    list_tasks,
    remove_task,
    undo_task_change,
    undo_clear_blinders,
    update_task,
)
from codex.services.users import create_user
from codex.services.workspace import get_profile_settings, set_profile_visibility
from codex.storage.json_store import read_json, write_json


class TodoListServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        self.user = create_user(self.data_dir, "Test User")

    def test_user_starts_without_a_list_and_can_create_one(self):
        self.assertEqual(list_lists(self.data_dir, self.user["id"]), [])

        todo_list = create_list(self.data_dir, self.user["id"], "  Work  ")

        self.assertEqual(uuid.UUID(todo_list["id"]).version, 4)
        self.assertEqual(todo_list["name"], "Work")
        self.assertEqual(todo_list["schema_version"], 1)
        self.assertEqual(todo_list["tasks"], [])
        self.assertEqual(list_lists(self.data_dir, self.user["id"]), [todo_list])
        self.assertEqual(
            get_list(self.data_dir, self.user["id"], todo_list["id"]),
            todo_list,
        )

    def test_list_names_are_case_insensitively_unique(self):
        create_list(self.data_dir, self.user["id"], "House")

        with self.assertRaisesRegex(TodoListError, "already exists"):
            create_list(self.data_dir, self.user["id"], "house")

    def test_list_deletion_removes_hidden_navigation_preference(self):
        todo_list = create_list(self.data_dir, self.user["id"], "House")
        set_profile_visibility(
            self.data_dir,
            self.user["id"],
            kind="lists",
            item_id=todo_list["id"],
            hidden=True,
        )

        delete_list(self.data_dir, self.user["id"], todo_list["id"])

        self.assertEqual(list_lists(self.data_dir, self.user["id"]), [])
        self.assertNotIn(
            todo_list["id"],
            get_profile_settings(self.data_dir, self.user["id"])["hidden_lists"],
        )
        with self.assertRaises(TodoListNotFoundError):
            get_list(self.data_dir, self.user["id"], todo_list["id"])

    def test_tasks_get_defaults_and_sort_by_section_then_urgency(self):
        todo_list = create_list(self.data_dir, self.user["id"], "Tasks")
        low_first = add_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            "Low first",
            status="in_progress",
        )
        critical = add_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            "Critical",
            urgency="critical",
            status="in_progress",
        )
        low_second = add_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            "Low second",
            status="in_progress",
        )
        middle = add_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            "Middle",
            status="na",
        )

        self.assertEqual(uuid.UUID(low_first["id"]).version, 4)
        self.assertEqual(low_first["urgency"], "low")
        self.assertEqual(low_first["assigned_user_id"], "")
        self.assertEqual(low_first["status"], "in_progress")
        self.assertFalse(low_first["blinders"])
        self.assertEqual(low_first["notes"], "")
        self.assertEqual(low_first["link"], "")
        self.assertEqual(
            [
                task["id"]
                for task in list_tasks(
                    self.data_dir,
                    self.user["id"],
                    todo_list["id"],
                )
            ],
            [critical["id"], low_first["id"], low_second["id"], middle["id"]],
        )

    def test_legacy_status_label_filter_matches_and_creates_n_a_tasks(self):
        existing = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Existing N/A task",
        )
        todo_list = create_list(
            self.data_dir,
            self.user["id"],
            "Housekeeping",
            filter_field="status",
            filter_value="N/A",
        )

        self.assertEqual(
            [
                task["id"]
                for task in list_tasks(
                    self.data_dir,
                    self.user["id"],
                    todo_list["id"],
                )
            ],
            [existing["id"]],
        )

        created = add_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            "New Housekeeping task",
        )

        self.assertEqual(created["status"], "na")
        self.assertEqual(
            [
                task["id"]
                for task in list_tasks(
                    self.data_dir,
                    self.user["id"],
                    todo_list["id"],
                )
            ],
            [existing["id"], created["id"]],
        )

    def test_profiles_share_the_same_task_store_and_can_undo_each_others_changes(self):
        other_user = create_user(self.data_dir, "Other User")
        task = add_task(self.data_dir, self.user["id"], "all", "Shared task")

        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, other_user["id"], "all")],
            [task["id"]],
        )
        action_id = str(uuid.uuid4())
        update_task(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            undo_action_id=action_id,
            actor_user_id=other_user["id"],
            task_name="Edited by another profile",
        )
        undo_task_change(self.data_dir, other_user["id"], action_id)
        self.assertEqual(
            list_tasks(self.data_dir, other_user["id"], "all")[0]["task_name"],
            "Shared task",
        )

        remove_action_id = str(uuid.uuid4())
        remove_task(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            undo_action_id=remove_action_id,
            actor_user_id=other_user["id"],
        )
        undo_task_change(self.data_dir, other_user["id"], remove_action_id)

        shared_store = read_json(self.data_dir / "tasks.json")
        self.assertEqual(shared_store["schema_version"], 7)
        self.assertEqual(shared_store["tasks"][0]["owner_user_id"], self.user["id"])
        self.assertEqual(shared_store["tasks"][0]["task_name"], "Shared task")

    def test_shared_store_migration_preserves_profile_tasks_and_activity(self):
        from copy import deepcopy
        import zipfile

        from codex.services.projects import get_default_project_id

        second_user = create_user(self.data_dir, "Second User")
        project_id = get_default_project_id(self.data_dir, self.user["id"])

        def make_task(name):
            return {
                "id": str(uuid.uuid4()),
                "task_name": name,
                "urgency": "low",
                "status": "na",
                "blinders": False,
                "notes": "",
                "link": "",
                "tags": [],
                "attributes": {},
                "preset_id": "",
                "project_id": project_id,
                "assigned_user_id": "",
                "mapping_enabled": True,
            }

        first_task = make_task("First profile task")
        second_task = make_task("Second profile task")
        pending_action = {
            "entry_id": str(uuid.uuid4()),
            "outcome": "completed",
            "previous_status": "na",
            "expires_at": 123.0,
            "variant_id": "",
            "points": 0,
        }
        schedule = {
            "id": str(uuid.uuid4()),
            "task_template": {key: value for key, value in second_task.items() if key != "id"},
            "pattern": {
                "kind": "interval",
                "time": "12:00",
                "interval_days": 1,
            },
            "next_run_at": 100.0,
            "active": True,
        }
        undo = {
            "action_id": str(uuid.uuid4()),
            "action": "created",
            "task_id": second_task["id"],
            "before": None,
            "after": deepcopy(second_task),
            "before_pending": None,
            "after_pending": None,
            "index": 0,
        }
        source_documents = {
            self.user["id"]: {
                "schema_version": 6,
                "tasks": [first_task],
                "pending_completions": {first_task["id"]: pending_action},
                "blinders_undo_task_ids": [],
                "recurring_schedules": [],
                "task_undo": None,
            },
            second_user["id"]: {
                "schema_version": 6,
                "tasks": [second_task],
                "pending_completions": {},
                "blinders_undo_task_ids": [],
                "recurring_schedules": [schedule],
                "task_undo": undo,
            },
        }
        for profile_id, document in source_documents.items():
            profile_dir = self.data_dir / "users" / profile_id
            write_json(profile_dir / "tasks.json", document)
            write_json(
                profile_dir / "task-model.json",
                {"schema_version": 1, "ready": True},
            )

        visible_tasks = get_list(self.data_dir, self.user["id"], "all")["tasks"]
        shared = read_json(self.data_dir / "tasks.json")

        self.assertEqual({task["id"] for task in visible_tasks}, {
            first_task["id"],
            second_task["id"],
        })
        self.assertEqual(shared["schema_version"], 7)
        self.assertEqual(
            shared["pending_completions"][first_task["id"]]["actor_user_id"],
            self.user["id"],
        )
        self.assertEqual(shared["recurring_schedules"][0]["owner_user_id"], second_user["id"])
        self.assertEqual(
            shared["recurring_schedules"][0]["task_template"]["owner_user_id"],
            second_user["id"],
        )
        self.assertEqual(shared["task_undo"][second_user["id"]]["action_id"], undo["action_id"])
        for profile_id, original in source_documents.items():
            self.assertEqual(
                read_json(self.data_dir / "users" / profile_id / "tasks.json"),
                original,
            )
        backups = list((self.data_dir / "backups").glob("codex-backup-*.zip"))
        self.assertEqual(len(backups), 1)
        with zipfile.ZipFile(backups[0]) as archive:
            archived_names = set(archive.namelist())
        self.assertIn(f"users/{self.user['id']}/tasks.json", archived_names)
        self.assertIn(f"users/{second_user['id']}/tasks.json", archived_names)

        from codex.storage.backup import create_backup

        current_backup = create_backup(self.data_dir)
        with zipfile.ZipFile(current_backup) as archive:
            current_names = set(archive.namelist())
        self.assertIn("projects.json", current_names)
        self.assertIn("tasks.json", current_names)
        self.assertIn("shared-task-model.json", current_names)

    def test_shared_store_migration_stops_if_verified_backup_cannot_be_created(self):
        from unittest.mock import patch

        profile_dir = self.data_dir / "users" / self.user["id"]
        with patch(
            "codex.storage.backup.create_backup",
            side_effect=OSError("disk unavailable"),
        ):
            with self.assertRaisesRegex(TodoListError, "verified backup"):
                list_tasks(self.data_dir, self.user["id"], "all")

        self.assertFalse((profile_dir / "tasks.json").exists())
        self.assertFalse((profile_dir / "task-model.json").exists())
        self.assertFalse((self.data_dir / "tasks.json").exists())
        self.assertFalse((self.data_dir / "shared-task-model.json").exists())

    def test_task_updates_and_removal_preserve_ids(self):
        todo_list = create_list(self.data_dir, self.user["id"], "Tasks")
        task = add_task(self.data_dir, self.user["id"], todo_list["id"], "Call")

        updated = update_task(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            task["id"],
            task_name="Call back",
            status="ON_HOLD",
            blinders=True,
        )

        self.assertEqual(updated["id"], task["id"])
        self.assertEqual(updated["task_name"], "Call back")
        self.assertEqual(updated["status"], "on_hold")
        self.assertTrue(updated["blinders"])
        self.assertEqual(
            remove_task(self.data_dir, self.user["id"], todo_list["id"], task["id"]),
            updated,
        )
        self.assertEqual(list_tasks(self.data_dir, self.user["id"], todo_list["id"]), [])

    def test_status_filter_matches_display_label_and_internal_key(self):
        task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Review invoice",
            status="on_hold",
        )
        label_filter = create_list(
            self.data_dir,
            self.user["id"],
            "On Hold Label",
            filter_field="status",
            filter_operator="equals",
            filter_value="On Hold",
        )
        key_filter = create_list(
            self.data_dir,
            self.user["id"],
            "On Hold Key",
            filter_field="status",
            filter_operator="equals",
            filter_value="on_hold",
        )

        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], label_filter["id"])],
            [task["id"]],
        )
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], key_filter["id"])],
            [task["id"]],
        )

    def test_task_creation_edit_and_deletion_can_be_undone_exactly(self):
        created_action = str(uuid.uuid4())
        add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Call",
            notes="before",
            undo_action_id=created_action,
        )
        self.assertEqual(
            undo_task_change(self.data_dir, self.user["id"], created_action)["action"],
            "created",
        )
        self.assertEqual(list_tasks(self.data_dir, self.user["id"], "all"), [])

        original = add_task(self.data_dir, self.user["id"], "all", "Call")
        edited_action = str(uuid.uuid4())
        update_task(
            self.data_dir,
            self.user["id"],
            "all",
            original["id"],
            undo_action_id=edited_action,
            task_name="Call back",
            notes="updated",
            tags="phone",
        )
        self.assertEqual(
            undo_task_change(self.data_dir, self.user["id"], edited_action)["task"],
            original,
        )

        deleted_action = str(uuid.uuid4())
        remove_task(
            self.data_dir,
            self.user["id"],
            "all",
            original["id"],
            undo_action_id=deleted_action,
        )
        self.assertEqual(
            undo_task_change(self.data_dir, self.user["id"], deleted_action)["task"],
            original,
        )
        self.assertEqual(
            read_json(self.data_dir / "tasks.json")["tasks"][0],
            original,
        )

    def test_new_task_mutation_invalidates_previous_task_undo(self):
        task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Call",
            undo_action_id=str(uuid.uuid4()),
        )
        action_id = read_json(
            self.data_dir / "tasks.json"
        )["task_undo"][self.user["id"]]["action_id"]
        update_task(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            notes="changed separately",
        )

        with self.assertRaisesRegex(TodoListError, "no longer available"):
            undo_task_change(self.data_dir, self.user["id"], action_id)
        self.assertEqual(get_list(self.data_dir, self.user["id"], "all")["tasks"][0]["notes"], "changed separately")

    def test_undoing_task_deletion_restores_pending_rejection(self):
        from codex.services.completion import set_task_status

        task = add_task(self.data_dir, self.user["id"], "all", "Call")
        set_task_status(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            "rejected",
            now=1000,
        )
        task_store = self.data_dir / "tasks.json"
        before = read_json(task_store)
        action_id = str(uuid.uuid4())
        remove_task(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            undo_action_id=action_id,
        )

        undo_task_change(self.data_dir, self.user["id"], action_id)

        restored = read_json(task_store)
        self.assertEqual(restored["tasks"], before["tasks"])
        self.assertEqual(
            restored["pending_completions"],
            before["pending_completions"],
        )

    def test_schema_five_profile_store_migrates_to_shared_schema_seven(self):
        add_task(self.data_dir, self.user["id"], "all", "Call")
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
        document = read_json(self.data_dir / "tasks.json")
        document["schema_version"] = 5
        document.pop("task_undo", None)
        write_json(task_store, document)
        write_json(
            self.data_dir / "shared-task-model.json",
            {"schema_version": 1, "ready": False},
        )

        get_list(self.data_dir, self.user["id"], "all")

        migrated = read_json(self.data_dir / "tasks.json")
        self.assertEqual(migrated["schema_version"], 7)
        self.assertEqual(migrated["task_undo"], {})

    def test_blinders_clear_undo_restores_exact_previous_set(self):
        first = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "First",
            blinders=True,
        )
        second = add_task(self.data_dir, self.user["id"], "all", "Second")

        self.assertEqual(clear_blinders(self.data_dir, self.user["id"]), 1)
        update_task(
            self.data_dir,
            self.user["id"],
            "all",
            second["id"],
            blinders=True,
        )

        self.assertEqual(undo_clear_blinders(self.data_dir, self.user["id"]), 1)
        tasks = {
            task["id"]: task
            for task in get_list(self.data_dir, self.user["id"], "all")["tasks"]
        }
        self.assertTrue(tasks[first["id"]]["blinders"])
        self.assertFalse(tasks[second["id"]]["blinders"])
        self.assertEqual(
            get_list(self.data_dir, self.user["id"], "all")[
                "blinders_undo_task_ids"
            ],
            [],
        )

    def test_lists_are_dynamic_views_of_one_shared_task_collection(self):
        tag_view = create_list(
            self.data_dir,
            self.user["id"],
            "Dishes",
        )
        person_view = create_list(
            self.data_dir,
            self.user["id"],
            "Alex",
            filter_field="Person",
            filter_operator="equals",
            filter_value="Alex",
        )
        task = add_task(
            self.data_dir,
            self.user["id"],
            person_view["id"],
            "Wash dishes",
            tags="Dishes, Home",
        )

        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], tag_view["id"])],
            [task["id"]],
        )
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], person_view["id"])],
            [task["id"]],
        )
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], "all")],
            [task["id"]],
        )
        delete_list(self.data_dir, self.user["id"], person_view["id"])
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], "all")],
            [task["id"]],
        )

        update_task(
            self.data_dir,
            self.user["id"],
            tag_view["id"],
            task["id"],
            tags=["Home"],
            attributes={"Person": "Sam"},
        )
        self.assertEqual(list_tasks(self.data_dir, self.user["id"], tag_view["id"]), [])
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], "all")],
            [task["id"]],
        )

    def test_legacy_list_tasks_migrate_to_canonical_store_and_tags(self):
        from codex.storage.json_store import read_json, write_json

        list_id = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        lists_dir = self.data_dir / "users" / self.user["id"] / "lists"
        write_json(
            lists_dir / f"{list_id}.json",
            {
                "schema_version": 1,
                "id": list_id,
                "name": "House",
                "tasks": [
                    {
                        "id": task_id,
                        "task_name": "Wash dishes",
                        "urgency": "low",
                        "status": "na",
                        "blinders": False,
                        "notes": "",
                        "link": "",
                        "preset_id": "",
                        "mapping_enabled": True,
                    }
                ],
                "pending_completions": {},
                "mapping_enabled": True,
                "status_buttons_enabled": True,
                "notes_enabled": False,
                "link_enabled": False,
            },
        )

        migrated_view = get_list(self.data_dir, self.user["id"], list_id)
        canonical_tasks = get_list(self.data_dir, self.user["id"], "all")["tasks"]
        saved_list = read_json(lists_dir / f"{list_id}.json")

        self.assertEqual([task["id"] for task in migrated_view["tasks"]], [task_id])
        self.assertEqual([task["id"] for task in canonical_tasks], [task_id])
        self.assertEqual(canonical_tasks[0]["tags"], ["House"])
        self.assertEqual(canonical_tasks[0]["attributes"], {})
        self.assertNotIn("tasks", saved_list)
        self.assertEqual(
            saved_list["filter"],
            {"field": "tag", "operator": "contains", "value": "House"},
        )

    def test_invalid_tasks_and_unknown_ids_are_rejected(self):
        todo_list = create_list(self.data_dir, self.user["id"], "Tasks")

        with self.assertRaisesRegex(TodoListError, "Criticality must be one of"):
            add_task(
                self.data_dir,
                self.user["id"],
                todo_list["id"],
                "Task",
                urgency="urgent",
            )
        with self.assertRaises(TodoListNotFoundError):
            get_list(self.data_dir, self.user["id"], "../../users.json")
        with self.assertRaises(TaskNotFoundError):
            update_task(
                self.data_dir,
                self.user["id"],
                todo_list["id"],
                str(uuid.uuid4()),
                status="na",
            )

    def test_tasks_support_user_assignment_filters_and_schema_v3_migration(self):
        from codex.services.projects import get_default_project_id
        from codex.storage.json_store import read_json, write_json

        other_user = create_user(self.data_dir, "Sam")
        assigned_view = create_list(
            self.data_dir,
            self.user["id"],
            "Sam's Tasks",
            filter_field="assigned_user_id",
            filter_operator="equals",
            filter_value=other_user["id"],
        )
        task = add_task(
            self.data_dir,
            self.user["id"],
            assigned_view["id"],
            "Take out trash",
        )
        self.assertEqual(task["assigned_user_id"], other_user["id"])
        self.assertEqual(
            [item["id"] for item in list_tasks(self.data_dir, self.user["id"], assigned_view["id"])],
            [task["id"]],
        )

        with self.assertRaisesRegex(TodoListError, "No user exists"):
            update_task(
                self.data_dir,
                self.user["id"],
                "all",
                task["id"],
                assigned_user_id=str(uuid.uuid4()),
            )

        update_task(
            self.data_dir,
            self.user["id"],
            "all",
            task["id"],
            assigned_user_id="",
        )
        self.assertEqual(list_tasks(self.data_dir, self.user["id"], assigned_view["id"]), [])

        # Legacy profile task stores are archived after migration to the shared v7 store.
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
        document = read_json(self.data_dir / "tasks.json")
        document["schema_version"] = 3
        document["tasks"][0].pop("assigned_user_id")
        document["tasks"][0].setdefault("project_id", get_default_project_id(self.data_dir, self.user["id"]))
        document.pop("task_undo", None)
        write_json(task_store, document)
        write_json(
            self.data_dir / "shared-task-model.json",
            {"schema_version": 1, "ready": False},
        )

        migrated = get_list(self.data_dir, self.user["id"], "all")["tasks"][0]
        self.assertEqual(migrated["assigned_user_id"], "")
        self.assertEqual(read_json(self.data_dir / "tasks.json")["schema_version"], 7)

    def test_concurrent_duplicate_list_creations_only_create_one(self):
        barrier = threading.Barrier(2)

        def attempt_create():
            barrier.wait()
            try:
                return create_list(self.data_dir, self.user["id"], "Same List")
            except TodoListError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: attempt_create(), range(2)))

        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(list_lists(self.data_dir, self.user["id"])), 1)


if __name__ == "__main__":
    unittest.main()
