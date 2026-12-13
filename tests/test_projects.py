import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from codex import create_app
from codex.bootstrap import bootstrap_data
from codex.services.presets import create_preset, list_presets
from codex.services.projects import (
    DEFAULT_PROJECT_NAME,
    ProjectError,
    create_project,
    delete_project,
    get_default_project_id,
    list_projects,
    rename_project,
)
from codex.services.todo_lists import (
    add_task,
    create_list,
    get_list,
    update_list_document,
)
from codex.services.users import create_user
from codex.storage.json_store import read_json, write_json


class ProjectTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name)
        self.user = create_user(self.data_dir, "Test User")

    def test_default_project_exists_and_tasks_use_it_by_default(self):
        projects = list_projects(self.data_dir, self.user["id"])
        default = next(project for project in projects if project["is_default"])
        task = add_task(self.data_dir, self.user["id"], "all", "Wash dishes")

        self.assertEqual(default["name"], DEFAULT_PROJECT_NAME)
        self.assertEqual(task["project_id"], default["id"])

    def test_list_defaults_apply_to_new_tasks_and_can_be_overridden(self):
        todo_list = create_list(self.data_dir, self.user["id"], "Chores")
        client = create_app({"DATA_DIR": str(self.data_dir)}).test_client()
        response = client.post(
            f"/lists/{todo_list['id']}/settings/save",
            data={
                "list_name": "Chores",
                "task_user_scope": "all",
                "default_project_id": get_default_project_id(
                    self.data_dir, self.user["id"]
                ),
                "default_assigned_user_id": "",
                "default_urgency": "",
                "default_tags": "home, weekly",
                "default_attributes": "room=kitchen\ncategory=maintenance",
                "filter_field": ["tag"],
                "filter_attribute": [""],
                "filter_operator": ["contains"],
                "filter_value": ["Chores"],
                "filter_project": [""],
                "filter_assigned_user": [""],
                "filter_urgency": [""],
                "filter_mode": "all",
                "mapping_enabled": "true",
                "status_buttons_enabled": "true",
                "notes_enabled": "false",
                "link_enabled": "false",
                "tags_enabled": "true",
                "attributes_enabled": "true",
            },
        )

        self.assertEqual(response.status_code, 302)
        settings_response = client.get(f"/lists/{todo_list['id']}/settings")
        self.assertEqual(settings_response.status_code, 200)
        self.assertIn(b'value="home, weekly"', settings_response.data)
        self.assertIn(b"room=kitchen\ncategory=maintenance", settings_response.data)
        list_response = client.get(f"/lists/{todo_list['id']}")
        self.assertIn(b'value="home, weekly"', list_response.data)
        self.assertIn(b"room=kitchen\ncategory=maintenance", list_response.data)

        default_response = client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Sweep floor"},
        )
        override_response = client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={
                "task_name": "Pack supplies",
                "tags": "travel",
                "attributes": "room=garage\ncategory=project",
            },
        )

        self.assertEqual(default_response.status_code, 302)
        self.assertEqual(override_response.status_code, 302)
        tasks = {
            task["task_name"]: task
            for task in get_list(
                self.data_dir,
                self.user["id"],
                todo_list["id"],
            )["tasks"]
        }
        self.assertEqual(
            tasks["Sweep floor"]["tags"],
            ["home", "weekly", "Chores"],
        )
        self.assertEqual(
            tasks["Sweep floor"]["attributes"],
            {"room": "kitchen", "category": "maintenance"},
        )
        self.assertEqual(tasks["Pack supplies"]["tags"], ["travel", "Chores"])
        self.assertEqual(
            tasks["Pack supplies"]["attributes"],
            {"room": "garage", "category": "project"},
        )

    def test_existing_projects_merge_and_become_visible_to_everyone(self):
        second_user = create_user(self.data_dir, "Second User")
        first_default_id, second_default_id = str(uuid4()), str(uuid4())
        first_work_id, second_work_id, shared_id = (
            str(uuid4()),
            str(uuid4()),
            str(uuid4()),
        )
        write_json(
            self.data_dir / "users" / self.user["id"] / "projects.json",
            {
                "schema_version": 1,
                "projects": [
                    {"id": first_default_id, "name": "Default", "is_default": True},
                    {"id": first_work_id, "name": "Work", "is_default": False},
                ],
            },
        )
        write_json(
            self.data_dir / "users" / second_user["id"] / "projects.json",
            {
                "schema_version": 1,
                "projects": [
                    {"id": second_default_id, "name": "Default", "is_default": True},
                    {"id": second_work_id, "name": "Work", "is_default": False},
                    {"id": shared_id, "name": "Shared", "is_default": False},
                ],
            },
        )
        list_id = str(uuid4())
        write_json(
            self.data_dir / "users" / second_user["id"] / "lists" / f"{list_id}.json",
            {
                "schema_version": 1,
                "id": list_id,
                "name": "Old Work",
                "filter": {
                    "field": "project_id",
                    "operator": "equals",
                    "value": second_work_id,
                },
                "default_project_id": second_work_id,
            },
        )

        first_projects = list_projects(self.data_dir, self.user["id"])
        second_projects = list_projects(self.data_dir, second_user["id"])
        by_name = {project["name"]: project for project in first_projects}

        self.assertEqual([project["name"] for project in first_projects], [
            "Default",
            "Shared",
            "Work",
        ])
        self.assertEqual(
            {project["id"] for project in first_projects},
            {project["id"] for project in second_projects},
        )
        self.assertTrue(all(project["everyone"] for project in first_projects))
        self.assertEqual(by_name["Default"]["id"], first_default_id)
        self.assertEqual(by_name["Work"]["id"], first_work_id)
        migrated_list = read_json(
            self.data_dir / "users" / second_user["id"] / "lists" / f"{list_id}.json"
        )
        self.assertEqual(migrated_list["default_project_id"], first_work_id)
        self.assertEqual(migrated_list["filter"]["value"], first_work_id)
        self.assertEqual(
            read_json(self.data_dir / "projects.json")["legacy_project_id_map"][
                second_default_id
            ],
            first_default_id,
        )

    def test_new_projects_start_private_and_can_be_shared_from_assets(self):
        second_user = create_user(self.data_dir, "Second User")
        project = create_project(self.data_dir, self.user["id"], "Private")

        self.assertNotIn(
            project["id"],
            {item["id"] for item in list_projects(self.data_dir, second_user["id"])},
        )
        response = create_app({"DATA_DIR": str(self.data_dir)}).test_client().post(
            f"/projects/{project['id']}/sharing",
            data={"user_ids": [second_user["id"]]},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            project["id"],
            {item["id"] for item in list_projects(self.data_dir, second_user["id"])},
        )

    def test_lists_can_include_and_update_tasks_from_another_profile(self):
        second_user = create_user(self.data_dir, "Second User")
        todo_list = create_list(
            self.data_dir,
            self.user["id"],
            "Shared work",
            filter_field="tag",
            filter_value="shared",
        )
        task = add_task(
            self.data_dir,
            second_user["id"],
            "all",
            "Second profile task",
            tags="shared",
        )
        from codex.services.todo_lists import (
            get_list_across_users,
            update_list_document,
        )

        update_list_document(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
            lambda document: {
                **document,
                "task_user_filter_enabled": True,
                "task_user_ids": [second_user["id"]],
            },
        )
        shared_view = get_list_across_users(
            self.data_dir,
            self.user["id"],
            todo_list["id"],
        )

        self.assertEqual([item["id"] for item in shared_view["tasks"]], [task["id"]])
        self.assertEqual(
            shared_view["tasks"][0]["_task_store_user_id"],
            second_user["id"],
        )

        client = create_app({"DATA_DIR": str(self.data_dir)}).test_client()
        response = client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status_button": "in_progress"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            get_list(self.data_dir, second_user["id"], "all")["tasks"][0]["status"],
            "in_progress",
        )

    def test_projects_can_be_renamed_and_deleted_with_task_reassignment(self):
        project = create_project(self.data_dir, self.user["id"], "Housekeeping")
        renamed = rename_project(
            self.data_dir,
            self.user["id"],
            project["id"],
            "Home",
        )
        self.assertEqual(renamed["name"], "Home")

        default_id = get_default_project_id(self.data_dir, self.user["id"])
        project_view = create_list(
            self.data_dir,
            self.user["id"],
            "Home project tasks",
            filter_field="project_id",
            filter_value=project["id"],
        )
        project_rule = {
            "field": "project_id",
            "operator": "equals",
            "value": project["id"],
        }
        update_list_document(
            self.data_dir,
            self.user["id"],
            project_view["id"],
            lambda document: {
                **document,
                "filters": [project_rule, project_rule],
                "filter_mode": "any",
            },
        )
        task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Tidy kitchen",
            project_id=project["id"],
        )
        bootstrap_data(self.data_dir)
        preset = create_preset(
            self.data_dir,
            "Sweep floors",
            project_id=project["id"],
        )

        delete_project(self.data_dir, self.user["id"], project["id"])

        self.assertEqual(
            get_list(self.data_dir, self.user["id"], "all")["tasks"][0]["project_id"],
            default_id,
        )
        self.assertEqual(
            next(item for item in list_presets(self.data_dir) if item["id"] == preset["id"])[
                "project_id"
            ],
            "",
        )
        saved_view = get_list(self.data_dir, self.user["id"], project_view["id"])
        self.assertEqual(saved_view["filter"]["value"], default_id)
        self.assertEqual(
            [rule["value"] for rule in saved_view["filters"]],
            [default_id, default_id],
        )
        self.assertEqual(saved_view["default_project_id"], default_id)
        self.assertEqual([item["id"] for item in saved_view["tasks"]], [task["id"]])
        self.assertNotIn(project["id"], {item["id"] for item in list_projects(self.data_dir, self.user["id"])})

        with self.assertRaisesRegex(ProjectError, "cannot be deleted"):
            delete_project(self.data_dir, self.user["id"], default_id)
        with self.assertRaisesRegex(ProjectError, "cannot be renamed"):
            rename_project(self.data_dir, self.user["id"], default_id, "Other")

    def test_default_project_can_be_deleted_when_another_project_exists(self):
        default_id = get_default_project_id(self.data_dir, self.user["id"])
        work = create_project(self.data_dir, self.user["id"], "Work")
        task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Prepare report",
            project_id=default_id,
        )
        project_view = create_list(
            self.data_dir,
            self.user["id"],
            "Default tasks",
            filter_field="project_id",
            filter_value=default_id,
        )
        preset = create_preset(
            self.data_dir,
            "Daily review",
            project_id=default_id,
        )

        delete_project(self.data_dir, self.user["id"], default_id)

        projects = list_projects(self.data_dir, self.user["id"])
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["id"], work["id"])
        self.assertEqual(projects[0]["name"], "Work")
        self.assertTrue(projects[0]["is_default"])
        self.assertEqual(get_default_project_id(self.data_dir, self.user["id"]), work["id"])
        self.assertEqual(
            get_list(self.data_dir, self.user["id"], "all")["tasks"][0]["project_id"],
            work["id"],
        )
        self.assertEqual(
            next(item for item in list_presets(self.data_dir) if item["id"] == preset["id"])[
                "project_id"
            ],
            work["id"],
        )
        saved_view = get_list(self.data_dir, self.user["id"], project_view["id"])
        self.assertEqual(saved_view["filter"]["value"], work["id"])
        self.assertEqual(saved_view["default_project_id"], work["id"])
        self.assertEqual([item["id"] for item in saved_view["tasks"]], [task["id"]])

    def test_delete_project_resolves_legacy_project_ids(self):
        project = create_project(self.data_dir, self.user["id"], "Work")
        legacy_id = str(uuid4())
        projects_path = self.data_dir / "projects.json"
        document = read_json(projects_path)
        document["legacy_project_id_map"] = {legacy_id: project["id"]}
        write_json(projects_path, document)

        delete_project(self.data_dir, self.user["id"], legacy_id)

        self.assertNotIn(
            project["id"],
            {item["id"] for item in list_projects(self.data_dir, self.user["id"])},
        )

    def test_default_project_can_only_be_deleted_after_another_project_exists(self):
        default_id = get_default_project_id(self.data_dir, self.user["id"])
        app = create_app({"DATA_DIR": str(self.data_dir)})
        client = app.test_client()

        page = client.get("/assets").get_data(as_text=True)
        self.assertNotIn(f"/projects/{default_id}/delete", page)
        self.assertEqual(client.post(f"/projects/{default_id}/delete").status_code, 400)

        create_project(self.data_dir, self.user["id"], "Work")
        page = client.get("/assets").get_data(as_text=True)
        self.assertIn(f"/projects/{default_id}/delete", page)
        response = client.post(f"/projects/{default_id}/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(list_projects(self.data_dir, self.user["id"])), 1)

    def test_schema_one_task_store_migrates_existing_tasks_to_default_project(self):
        task = add_task(self.data_dir, self.user["id"], "all", "Read")
        task_store = self.data_dir / "users" / self.user["id"] / "tasks.json"
        document = read_json(self.data_dir / "tasks.json")
        document["schema_version"] = 1
        document["tasks"][0].pop("project_id")
        document.pop("task_undo", None)
        write_json(task_store, document)
        write_json(
            self.data_dir / "shared-task-model.json",
            {"schema_version": 1, "ready": False},
        )

        migrated = get_list(self.data_dir, self.user["id"], "all")["tasks"][0]

        self.assertEqual(migrated["id"], task["id"])
        self.assertEqual(migrated["project_id"], get_default_project_id(self.data_dir, self.user["id"]))
        self.assertEqual(read_json(self.data_dir / "tasks.json")["schema_version"], 7)

    def test_assets_and_project_task_routes_support_project_creation_and_assignment(self):
        from urllib.parse import parse_qs, urlsplit

        app = create_app({"DATA_DIR": str(self.data_dir)})
        client = app.test_client()
        response = client.post("/projects", data={"name": "Work"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/assets")

        project = next(
            project
            for project in list_projects(self.data_dir, self.user["id"])
            if project["name"] == "Work"
        )
        task_response = client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Prepare report",
                "project_id": project["id"],
                "return_project_id": project["id"],
            },
        )
        task_location = urlsplit(task_response.headers["Location"])
        task_query = parse_qs(task_location.query)
        self.assertEqual(task_location.path, "/lists/all")
        self.assertEqual(task_query["project_id"], [project["id"]])
        self.assertEqual(task_query["task_action"], ["created"])
        self.assertIn("task_undo", task_query)

        page = client.get(task_response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Prepare report", page)
        self.assertIn("Work", page)
        self.assertNotIn('id="new-task-tags"', page)
        all_tasks_settings = client.get(
            f"/lists/all/settings?project_id={project['id']}"
        ).get_data(as_text=True)
        self.assertIn('name="tags_enabled"', all_tasks_settings)
        self.assertIn('name="attributes_enabled"', all_tasks_settings)

        settings_response = client.post(
            "/lists/all/settings",
            data={"setting": "tags_enabled", "value": "true", "return_project_id": project["id"]},
        )
        self.assertEqual(
            settings_response.headers["Location"],
            f"/lists/all?project_id={project['id']}",
        )
        enabled_page = client.get(settings_response.headers["Location"]).get_data(as_text=True)
        self.assertIn('id="new-task-tags"', enabled_page)

    def test_list_can_configure_the_project_used_for_new_tasks(self):
        app = create_app({"DATA_DIR": str(self.data_dir)})
        client = app.test_client()
        project = create_project(self.data_dir, self.user["id"], "Housekeeping")
        todo_list = create_list(self.data_dir, self.user["id"], "Housekeeping")

        setting_response = client.post(
            f"/lists/{todo_list['id']}/settings",
            data={
                "setting": "default_project_id",
                "value": project["id"],
            },
        )
        self.assertEqual(setting_response.status_code, 302)

        page = client.get(f"/lists/{todo_list['id']}/settings").get_data(as_text=True)
        self.assertIn('name="default_project_id"', page)
        self.assertIn(f'<option value="{project["id"]}" selected>Housekeeping</option>', page)
        task_response = client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Clean kitchen"},
        )

        self.assertEqual(task_response.status_code, 302)
        task = get_list(self.data_dir, self.user["id"], "all")["tasks"][0]
        self.assertEqual(task["project_id"], project["id"])

    def test_projects_support_custom_criticality_levels_and_known_level_discovery(self):
        from codex.services.projects import (
            get_effective_criticality_levels,
            list_known_criticality_levels,
            update_project_criticality_levels,
        )
        from codex.services.todo_lists import list_tasks, update_task

        bootstrap_data(self.data_dir)
        default_id = get_default_project_id(self.data_dir, self.user["id"])
        work = create_project(self.data_dir, self.user["id"], "Work")

        update_project_criticality_levels(
            self.data_dir,
            self.user["id"],
            work["id"],
            [
                {"key": "sev0", "label": "Sev 0", "color": "danger"},
                {"key": "sev1", "label": "Sev 1", "color": "warning"},
                {"key": "backlog", "label": "Backlog", "color": "neutral"},
            ],
        )

        self.assertEqual(
            [lvl["key"] for lvl in get_effective_criticality_levels(self.data_dir, self.user["id"], default_id)],
            ["critical", "high", "medium", "low"],
        )
        self.assertEqual(
            [lvl["key"] for lvl in get_effective_criticality_levels(self.data_dir, self.user["id"], work["id"])],
            ["sev0", "sev1", "backlog"],
        )
        known_keys = [lvl["key"] for lvl in list_known_criticality_levels(self.data_dir, self.user["id"])]
        self.assertEqual(known_keys, ["critical", "high", "medium", "low", "sev0", "sev1", "backlog"])

        backlog_task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Write docs",
            project_id=work["id"],
        )
        sev0_task = add_task(
            self.data_dir,
            self.user["id"],
            "all",
            "Fix prod",
            project_id=work["id"],
            urgency="sev0",
        )
        self.assertEqual(backlog_task["urgency"], "backlog")
        ordered = [item["id"] for item in list_tasks(self.data_dir, self.user["id"], "all")]
        self.assertEqual(ordered, [sev0_task["id"], backlog_task["id"]])

        # Moving a task to a project without its urgency resets to the target project's default level.
        moved = update_task(
            self.data_dir,
            self.user["id"],
            "all",
            sev0_task["id"],
            project_id=default_id,
        )
        self.assertEqual(moved["urgency"], "low")

        # Reverting the project to inherit clears its custom override.
        update_project_criticality_levels(self.data_dir, self.user["id"], work["id"], None)
        self.assertEqual(
            [lvl["key"] for lvl in get_effective_criticality_levels(self.data_dir, self.user["id"], work["id"])],
            ["critical", "high", "medium", "low"],
        )


if __name__ == "__main__":
    unittest.main()
