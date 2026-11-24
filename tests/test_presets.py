import tempfile
import unittest
import uuid
from pathlib import Path

from codex.bootstrap import bootstrap_data
from codex.services.presets import (
    PresetError,
    calculate_preset_points,
    create_preset,
    list_presets,
    remove_preset,
)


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
            base_value=2,
            effort_multiplier=1,
            variants=[
                {"name": "Quick", "multiplier": 1},
                {"name": "Huge", "multiplier": 3},
            ],
        )

        self.assertEqual(uuid.UUID(preset["id"]).version, 4)
        self.assertEqual(preset["name"], "Dishes")
        self.assertEqual(list_presets(self.data_dir), [preset])
        huge = preset["variants"][1]
        self.assertEqual(calculate_preset_points(preset, variant_id=huge["id"]), 6)
        self.assertEqual(
            calculate_preset_points(
                preset,
                variant_id=huge["id"],
                time_spent_minutes=10,
            ),
            60,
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


if __name__ == "__main__":
    unittest.main()
