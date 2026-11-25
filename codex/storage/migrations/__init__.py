"""Ordered, per-document JSON schema migrations."""

from copy import deepcopy
from collections.abc import Callable, Mapping
from typing import Any


class MigrationError(ValueError):
    """Raised when a JSON document cannot be migrated safely."""


Migration = Callable[[dict[str, Any]], Mapping[str, Any]]
_migrations: dict[str, dict[int, Migration]] = {}


def register_migration(document_type: str, from_version: int, migration: Migration) -> None:
    """Register a migration from ``from_version`` to the next version."""
    if not document_type:
        raise ValueError("document_type must not be empty")
    if type(from_version) is not int or from_version < 1:
        raise ValueError("from_version must be a positive integer")

    document_migrations = _migrations.setdefault(document_type, {})
    if from_version in document_migrations:
        raise ValueError(
            f"Migration for {document_type!r} from version {from_version} is already registered"
        )
    document_migrations[from_version] = migration


def validate_schema_version(document: Mapping[str, Any], document_type: str = "JSON") -> int:
    """Return a valid schema version or raise a clear migration error."""
    version = document.get("schema_version")
    if type(version) is not int or version < 1:
        raise MigrationError(
            f"{document_type} must have a positive integer schema_version"
        )
    return version


def current_schema_version(document_type: str) -> int:
    """Return the newest schema version known for a document type."""
    versions = _migrations.get(document_type, {})
    return max((1, *(version + 1 for version in versions)))


def migrate_document(document_type: str, document: Mapping[str, Any]) -> dict[str, Any]:
    """Apply each registered migration in order and return the upgraded document."""
    if not document_type:
        raise ValueError("document_type must not be empty")

    result = deepcopy(dict(document))
    version = validate_schema_version(result, document_type)
    current_version = current_schema_version(document_type)
    if version > current_version:
        raise MigrationError(
            f"{document_type} uses schema version {version}, but this version "
            f"of CODEX supports up to version {current_version}"
        )

    document_migrations = _migrations.get(document_type, {})
    while version < current_version:
        migration = document_migrations.get(version)
        if migration is None:
            raise MigrationError(
                f"No migration registered for {document_type} from schema version {version}"
            )
        migrated = migration(deepcopy(result))
        if not isinstance(migrated, Mapping):
            raise MigrationError(
                f"Migration for {document_type} from schema version {version} "
                "did not return a JSON object"
            )
        result = dict(migrated)
        version += 1
        result["schema_version"] = version

    return result


def _migrate_presets_v1_to_v2(document: dict[str, Any]) -> dict[str, Any]:
    presets = document.get("presets")
    if isinstance(presets, list):
        for preset in presets:
            if isinstance(preset, dict):
                preset.setdefault("section", "General")
    return document


def _migrate_presets_v2_to_v3(document: dict[str, Any]) -> dict[str, Any]:
    presets = document.get("presets", [])
    folders = document.get("folders", [])
    canonical = {
        folder.casefold(): folder
        for folder in folders
        if isinstance(folders, list) and isinstance(folder, str) and folder.strip()
    }
    canonical.setdefault("general", "General")
    if isinstance(presets, list):
        for preset in presets:
            if isinstance(preset, dict):
                section = preset.get("section")
                if isinstance(section, str) and section.strip():
                    canonical.setdefault(section.strip().casefold(), section.strip())
                preset["section"] = canonical.get(
                    section.strip().casefold() if isinstance(section, str) and section.strip() else "general",
                    "General",
                )
    document["folders"] = sorted(canonical.values(), key=str.casefold)
    return document


def _migrate_presets_v3_to_v4(document: dict[str, Any]) -> dict[str, Any]:
    presets = document.get("presets")
    if isinstance(presets, list):
        for preset in presets:
            if isinstance(preset, dict):
                preset.setdefault("usual_minutes", preset.get("base_value", 1))
                preset.pop("base_value", None)
    return document


def _migrate_presets_v4_to_v5(document: dict[str, Any]) -> dict[str, Any]:
    """Replace legacy preset folders/sections with per-preset Project IDs."""
    document.pop("folders", None)
    presets = document.get("presets")
    if isinstance(presets, list):
        for preset in presets:
            if isinstance(preset, dict):
                preset.pop("section", None)
                project_id = preset.get("project_id")
                preset["project_id"] = project_id if isinstance(project_id, str) else ""
    return document


register_migration("presets", 1, _migrate_presets_v1_to_v2)
register_migration("presets", 2, _migrate_presets_v2_to_v3)
register_migration("presets", 3, _migrate_presets_v3_to_v4)
register_migration("presets", 4, _migrate_presets_v4_to_v5)
