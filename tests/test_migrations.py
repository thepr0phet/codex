import json
import tempfile
import unittest
from pathlib import Path

from codex.storage.json_store import read_json
from codex.storage.migrations import (
    MigrationError,
    migrate_document,
    register_migration,
)


class MigrationTestCase(unittest.TestCase):
    def test_applies_migrations_in_sequence(self):
        document_type = "migration_sequence_test"
        register_migration(
            document_type,
            1,
            lambda document: {**document, "middle": document["value"] + 1},
        )
        register_migration(
            document_type,
            2,
            lambda document: {"value": document["middle"] + 1},
        )

        original = {"schema_version": 1, "value": 2}
        migrated = migrate_document(document_type, original)

        self.assertEqual(migrated, {"schema_version": 3, "value": 4})
        self.assertEqual(original, {"schema_version": 1, "value": 2})

    def test_read_migrates_and_persists_document(self):
        document_type = "migration_persistence_test"
        register_migration(
            document_type,
            1,
            lambda document: {**document, "ready": True},
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"
            path.write_text(
                json.dumps({"schema_version": 1, "name": "CODEX"}),
                encoding="utf-8",
            )

            result = read_json(path, document_type=document_type)

            self.assertEqual(
                result,
                {"schema_version": 2, "name": "CODEX", "ready": True},
            )
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), result)

    def test_rejects_newer_unknown_schema(self):
        with self.assertRaisesRegex(MigrationError, "supports up to version 1"):
            migrate_document(
                "unknown_schema_test",
                {"schema_version": 2},
            )

    def test_rejects_missing_migration_in_chain(self):
        document_type = "migration_gap_test"
        register_migration(document_type, 2, lambda document: document)

        with self.assertRaisesRegex(MigrationError, "No migration registered"):
            migrate_document(document_type, {"schema_version": 1})


if __name__ == "__main__":
    unittest.main()
