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
            read_json(
                self.data_dir / "users" / self.user["id"] / "tasks.json"
            )["tasks"][0],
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
            self.data_dir / "users" / self.user["id"] / "tasks.json"
        )["task_undo"]["action_id"]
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
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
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

    def test_schema_five_task_store_migrates_to_task_undo_schema(self):
        add_task(self.data_dir, self.user["id"], "all", "Call")
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
        document = read_json(task_store)
        document["schema_version"] = 5
        document.pop("task_undo", None)
        write_json(task_store, document)

        get_list(self.data_dir, self.user["id"], "all")

        migrated = read_json(task_store)
        self.assertEqual(migrated["schema_version"], 6)
        self.assertIsNone(migrated["task_undo"])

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

        # Legacy task stores migrate to v6 with scheduled-task and task-undo support.
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
        document = read_json(task_store)
        document["schema_version"] = 3
        document["tasks"][0].pop("assigned_user_id")
        document["tasks"][0].setdefault("project_id", get_default_project_id(self.data_dir, self.user["id"]))
        write_json(task_store, document)

        migrated = get_list(self.data_dir, self.user["id"], "all")["tasks"][0]
        self.assertEqual(migrated["assigned_user_id"], "")
        self.assertEqual(read_json(task_store)["schema_version"], 6)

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
