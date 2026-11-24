import tempfile
import unittest
import uuid
import json
from pathlib import Path

from codex.bootstrap import bootstrap_data
from codex.services.presets import (
    PresetError,
    calculate_preset_points,
    create_folder,
    create_preset,
    delete_folder,
    list_presets,
    list_folders,
    remove_preset,
    rename_folder,
    update_preset,
)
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
        self.assertEqual(preset["section"], "General")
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

    def test_duplicate_names_and_invalid_modes_are_rejected(self):
        create_preset(self.data_dir, "Dishes")

        with self.assertRaisesRegex(PresetError, "already exists"):
            create_preset(self.data_dir, "dishes")
        with self.assertRaisesRegex(PresetError, "Mode"):
            create_preset(self.data_dir, "Other", mode="unknown")

    def test_existing_presets_migrate_to_usual_minutes(self):
        path = self.data_dir / "presets.json"
        document = {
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
        path.write_text(json.dumps(document), encoding="utf-8")

        preset = list_presets(self.data_dir)[0]

        self.assertEqual(preset["section"], "General")
        self.assertEqual(preset["usual_minutes"], 1)
        self.assertNotIn("base_value", preset)
        self.assertEqual(read_json(path)["schema_version"], 4)

    def test_custom_section_is_persisted(self):
        create_folder(self.data_dir, "Chores")
        preset = create_preset(self.data_dir, "Laundry", section="Chores")

        self.assertEqual(preset["section"], "Chores")
        self.assertEqual(list_presets(self.data_dir)[0]["section"], "Chores")

    def test_preset_edits_preserve_task_and_variant_ids(self):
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
            section="General",
            variants=[{
                "id": variant["id"],
                "name": "Fast",
                "multiplier": 2,
            }],
        )

        self.assertEqual(updated["id"], preset["id"])
        self.assertEqual(updated["name"], "Wash dishes")
        self.assertEqual(updated["variants"][0]["id"], variant["id"])
        self.assertEqual(updated["variants"][0]["name"], "Fast")

    def test_folder_rename_moves_group_and_nonempty_folder_cannot_be_deleted(self):
        create_folder(self.data_dir, "Chores")
        preset = create_preset(self.data_dir, "Laundry", section="Chores")

        rename_folder(self.data_dir, "Chores", "Home")

        self.assertEqual(list_presets(self.data_dir)[0]["section"], "Home")
        with self.assertRaisesRegex(PresetError, "Move all task types"):
            delete_folder(self.data_dir, "Home")

        update_preset(
            self.data_dir,
            preset["id"],
            preset["name"],
            mode=preset["mode"],
            usual_minutes=preset["usual_minutes"],
            effort_multiplier=preset["effort_multiplier"],
            manual_points=preset["manual_points"],
            section="General",
            variants=preset["variants"],
        )
        delete_folder(self.data_dir, "Home")
        self.assertNotIn("Home", list_folders(self.data_dir))


if __name__ == "__main__":
    unittest.main()
