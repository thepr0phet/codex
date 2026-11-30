import json
import tempfile
import unittest
import uuid
from pathlib import Path

from codex.bootstrap import bootstrap_data
from codex.services.presets import (
    PresetError,
    calculate_preset_points,
    create_preset,
    group_presets_by_project,
    list_presets,
    reassign_project_presets,
    remove_preset,
    resolve_preset_project_name,
    update_preset,
)
from codex.services.projects import create_project, delete_project
from codex.services.users import create_user
from codex.storage.json_store import read_json


class PresetServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        bootstrap_data(self.data_dir)

    def test_register_formula_preset_and_calculate_variant_points(self):
        preset = create_preset(
            self.data_dir,
            "  Dishes  ",
            mode="formula",
            usual_minutes=2,
            effort_multiplier=1,
            variants=[
                {"name": "Quick", "multiplier": 1},
                {"name": "Huge", "multiplier": 3},
            ],
        )

        self.assertEqual(uuid.UUID(preset["id"]).version, 4)
        self.assertEqual(preset["name"], "Dishes")
        self.assertEqual(preset["usual_minutes"], 2)
        self.assertEqual(preset["project_id"], "")
        self.assertEqual(list_presets(self.data_dir), [preset])
        huge = preset["variants"][1]
        self.assertEqual(calculate_preset_points(preset, variant_id=huge["id"]), 6)
        self.assertEqual(
            calculate_preset_points(
                preset,
                variant_id=huge["id"],
                time_spent_minutes=10,
            ),
            30,
        )

    def test_register_manual_preset_and_remove_it(self):
        preset = create_preset(
            self.data_dir,
            "Hard task",
            mode="manual",
            manual_points=12.5,
        )

        self.assertEqual(calculate_preset_points(preset), 12.5)
        removed = remove_preset(self.data_dir, preset["id"])
        self.assertEqual(removed["id"], preset["id"])
        self.assertEqual(list_presets(self.data_dir), [])

    def test_duplicate_names_and_invalid_modes_or_projects_are_rejected(self):
        create_preset(self.data_dir, "Dishes")

        with self.assertRaisesRegex(PresetError, "already exists"):
            create_preset(self.data_dir, "dishes")
        with self.assertRaisesRegex(PresetError, "Mode"):
            create_preset(self.data_dir, "Other", mode="unknown")
        with self.assertRaisesRegex(PresetError, "Project ID"):
            create_preset(self.data_dir, "Laundry", project_id="not-a-uuid")

    def test_existing_v1_and_v4_presets_migrate_to_v5_without_folders(self):
        path = self.data_dir / "presets.json"
        legacy_v1 = {
            "schema_version": 1,
            "presets": [{
                "schema_version": 1,
                "id": str(uuid.uuid4()),
                "name": "Legacy",
                "mode": "formula",
                "base_value": 1,
                "effort_multiplier": 1,
                "manual_points": 0,
                "variants": [],
            }],
        }
        path.write_text(json.dumps(legacy_v1), encoding="utf-8")

        preset = list_presets(self.data_dir)[0]
        migrated_doc = read_json(path)

        self.assertEqual(preset["project_id"], "")
        self.assertEqual(preset["usual_minutes"], 1)
        self.assertNotIn("base_value", preset)
        self.assertNotIn("section", preset)
        self.assertNotIn("folders", migrated_doc)
        self.assertEqual(migrated_doc["schema_version"], 5)

        legacy_v4 = {
            "schema_version": 4,
            "folders": ["General", "Chores"],
            "presets": [{
                "schema_version": 1,
                "id": str(uuid.uuid4()),
                "name": "Laundry",
                "section": "Chores",
                "mode": "formula",
                "usual_minutes": 5,
                "effort_multiplier": 1,
                "manual_points": 0,
                "variants": [],
            }],
        }
        path.write_text(json.dumps(legacy_v4), encoding="utf-8")

        v4_preset = list_presets(self.data_dir)[0]
        v5_doc = read_json(path)
        self.assertEqual(v4_preset["project_id"], "")
        self.assertNotIn("section", v4_preset)
        self.assertNotIn("folders", v5_doc)
        self.assertEqual(v5_doc["schema_version"], 5)

    def test_project_assignment_grouping_and_deletion_reassignment(self):
        user = create_user(self.data_dir, "Test User")
        chores = create_project(self.data_dir, user["id"], "Chores")
        work = create_project(self.data_dir, user["id"], "Work")

        default_preset = create_preset(self.data_dir, "Inbox zero")
        chores_preset = create_preset(
            self.data_dir,
            "Laundry",
            project_id=chores["id"],
        )
        foreign_preset = create_preset(
            self.data_dir,
            "Other user task",
            project_id=str(uuid.uuid4()),
        )

        projects = [
            {"id": str(uuid.uuid4()), "name": "Default", "is_default": True},
            chores,
            work,
        ]
        self.assertEqual(resolve_preset_project_name(chores_preset, projects), "Chores")
        self.assertEqual(resolve_preset_project_name(foreign_preset, projects), "Default")

        grouped = group_presets_by_project(
            [default_preset, chores_preset, foreign_preset],
            projects,
        )
        self.assertEqual(
            [(name, [item["name"] for item in items]) for name, items in grouped],
            [
                ("Default", ["Inbox zero", "Other user task"]),
                ("Chores", ["Laundry"]),
            ],
        )

        delete_project(self.data_dir, user["id"], chores["id"])
        refreshed = {item["id"]: item for item in list_presets(self.data_dir)}
        self.assertEqual(refreshed[chores_preset["id"]]["project_id"], "")

        reassign_project_presets(self.data_dir, foreign_preset["project_id"], "")
        refreshed_after = {item["id"]: item for item in list_presets(self.data_dir)}
        self.assertEqual(refreshed_after[foreign_preset["id"]]["project_id"], "")

    def test_preset_edits_preserve_task_and_variant_ids(self):
        user = create_user(self.data_dir, "Test User")
        home = create_project(self.data_dir, user["id"], "Home")
        preset = create_preset(
            self.data_dir,
            "Dishes",
            variants=[{"name": "Quick", "multiplier": 1}],
        )
        variant = preset["variants"][0]

        updated = update_preset(
            self.data_dir,
            preset["id"],
            "Wash dishes",
            mode="formula",
            usual_minutes=2,
            effort_multiplier=1.5,
            manual_points=0,
            project_id=home["id"],
            variants=[{
                "id": variant["id"],
                "name": "Fast",
                "multiplier": 2,
            }],
        )

        self.assertEqual(updated["id"], preset["id"])
        self.assertEqual(updated["name"], "Wash dishes")
        self.assertEqual(updated["project_id"], home["id"])
        self.assertEqual(updated["variants"][0]["id"], variant["id"])
        self.assertEqual(updated["variants"][0]["name"], "Fast")


if __name__ == "__main__":
    unittest.main()
