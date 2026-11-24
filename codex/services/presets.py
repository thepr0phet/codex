"""Shared preset storage and point preview calculations."""

from pathlib import Path
import math
from typing import Any
from uuid import UUID, uuid4

from codex.storage.json_store import read_json, update_json
from codex.storage.locking import ensure_directory


PRESET_MODES = ("formula", "manual")


class PresetError(ValueError):
    """Raised when a preset operation violates the data model."""


class PresetNotFoundError(PresetError):
    """Raised when a preset ID is unknown."""


def _clean_text(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise PresetError(f"{label} must be text")
    cleaned = value.strip()
    if not cleaned:
        raise PresetError(f"{label} must not be empty")
    return cleaned


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PresetError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise PresetError(f"{label} must not be negative")
    return number


def _is_uuid4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def _validate_presets(document: dict[str, Any], path: Path) -> None:
    presets = document.get("presets")
    if not isinstance(presets, list):
        raise PresetError(f"Invalid presets collection in {path}")
    folders = document.get("folders")
    if not isinstance(folders, list) or not all(
        isinstance(folder, str) and folder.strip() for folder in folders
    ):
        raise PresetError(f"Invalid folders collection in {path}")
    normalized_folders = [folder.strip().casefold() for folder in folders]
    if len(set(normalized_folders)) != len(normalized_folders):
        raise PresetError(f"Duplicate folder name in {path}")

    ids: set[str] = set()
    names: set[str] = set()
    for preset in presets:
        if not isinstance(preset, dict):
            raise PresetError(f"Invalid preset record in {path}")
        preset_id = preset.get("id")
        name = preset.get("name")
        mode = preset.get("mode")
        if not _is_uuid4(preset_id) or preset_id in ids:
            raise PresetError(f"Invalid or duplicate preset ID in {path}")
        if not isinstance(name, str) or not name.strip():
            raise PresetError(f"Invalid preset name in {path}")
        if not isinstance(preset.get("section"), str) or not preset["section"].strip():
            raise PresetError(f"Invalid preset section in {path}")
        if preset["section"].strip().casefold() not in normalized_folders:
            raise PresetError(f"Preset refers to an unknown folder in {path}")
        normalized_name = name.strip().casefold()
        if normalized_name in names:
            raise PresetError(f"Duplicate preset name in {path}")
        if mode not in PRESET_MODES:
            raise PresetError(f"Invalid preset mode in {path}")

        _number(preset.get("usual_minutes"), "Usual minutes")
        _number(preset.get("effort_multiplier"), "Effort multiplier")
        _number(preset.get("manual_points"), "Manual points")
        variants = preset.get("variants")
        if not isinstance(variants, list):
            raise PresetError(f"Invalid preset variants in {path}")
        variant_ids: set[str] = set()
        variant_names: set[str] = set()
        for variant in variants:
            if not isinstance(variant, dict):
                raise PresetError(f"Invalid preset variant in {path}")
            variant_id = variant.get("id")
            variant_name = variant.get("name")
            if not _is_uuid4(variant_id) or variant_id in variant_ids:
                raise PresetError(f"Invalid or duplicate variant ID in {path}")
            if not isinstance(variant_name, str) or not variant_name.strip():
                raise PresetError(f"Invalid variant name in {path}")
            normalized_variant = variant_name.strip().casefold()
            if normalized_variant in variant_names:
                raise PresetError(f"Duplicate variant name in {path}")
            _number(variant.get("multiplier"), "Variant multiplier")
            variant_ids.add(variant_id)
            variant_names.add(normalized_variant)

        ids.add(preset_id)
        names.add(normalized_name)


def _read_presets(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "presets.json"
    document = read_json(path, document_type="presets")
    _validate_presets(document, path)
    return document


def list_presets(data_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(data_dir)
    ensure_directory(root)
    return _read_presets(root)["presets"]


def list_folders(data_dir: str | Path) -> list[str]:
    root = Path(data_dir)
    ensure_directory(root)
    return list(_read_presets(root)["folders"])


def create_folder(data_dir: str | Path, name: str) -> str:
    root = Path(data_dir)
    ensure_directory(root)
    cleaned_name = _clean_text(name, "Folder name")
    created: dict[str, str] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        folders = document.setdefault("folders", [])
        if any(folder.casefold() == cleaned_name.casefold() for folder in folders):
            raise PresetError(f"A folder named {cleaned_name!r} already exists")
        folders.append(cleaned_name)
        folders.sort(key=str.casefold)
        created["name"] = cleaned_name
        return document

    update_json(root / "presets.json", updater, document_type="presets")
    return created["name"]


def rename_folder(data_dir: str | Path, name: str, new_name: str) -> str:
    root = Path(data_dir)
    old_name = _clean_text(name, "Folder name")
    cleaned_name = _clean_text(new_name, "Folder name")
    renamed: dict[str, str] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        folders = document["folders"]
        current = next(
            (folder for folder in folders if folder.casefold() == old_name.casefold()),
            None,
        )
        if current is None:
            raise PresetNotFoundError(f"No folder named {old_name!r} exists")
        if any(
            folder.casefold() == cleaned_name.casefold() and folder != current
            for folder in folders
        ):
            raise PresetError(f"A folder named {cleaned_name!r} already exists")
        document["folders"] = sorted(
            [cleaned_name if folder == current else folder for folder in folders],
            key=str.casefold,
        )
        for preset in document["presets"]:
            if preset["section"].casefold() == current.casefold():
                preset["section"] = cleaned_name
        renamed["name"] = cleaned_name
        return document

    update_json(root / "presets.json", updater, document_type="presets")
    return renamed["name"]


def delete_folder(data_dir: str | Path, name: str) -> str:
    root = Path(data_dir)
    cleaned_name = _clean_text(name, "Folder name")
    deleted: dict[str, str] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        folder = next(
            (item for item in document["folders"] if item.casefold() == cleaned_name.casefold()),
            None,
        )
        if folder is None:
            raise PresetNotFoundError(f"No folder named {cleaned_name!r} exists")
        if any(
            preset["section"].casefold() == folder.casefold()
            for preset in document["presets"]
        ):
            raise PresetError("Move all task types out of a folder before deleting it")
        document["folders"] = [
            item for item in document["folders"] if item != folder
        ]
        deleted["name"] = folder
        return document

    update_json(root / "presets.json", updater, document_type="presets")
    return deleted["name"]


def _normalized_variants(
    variants: list[dict[str, Any]] | None,
    *,
    existing_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    ids: set[str] = set()
    for variant in variants or []:
        variant_name = _clean_text(variant.get("name", ""), "Variant name")
        normalized_name = variant_name.casefold()
        if normalized_name in names:
            raise PresetError(f"A variant named {variant_name!r} already exists")
        variant_id = variant.get("id")
        if variant_id:
            if not _is_uuid4(variant_id) or variant_id not in (existing_ids or set()):
                raise PresetError("Invalid variant ID")
        else:
            variant_id = str(uuid4())
        if variant_id in ids:
            raise PresetError("Duplicate variant ID")
        normalized.append({
            "id": variant_id,
            "name": variant_name,
            "multiplier": _number(variant.get("multiplier", 1), "Variant multiplier"),
        })
        names.add(normalized_name)
        ids.add(variant_id)
    return normalized


def create_preset(
    data_dir: str | Path,
    name: str,
    *,
    mode: str = "formula",
    usual_minutes: int | float = 1,
    effort_multiplier: int | float = 1,
    manual_points: int | float = 0,
    section: str = "General",
    variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    root = Path(data_dir)
    ensure_directory(root)
    cleaned_name = _clean_text(name, "Preset name")
    cleaned_section = _clean_text(section, "Section name")
    normalized_mode = mode.strip().lower() if isinstance(mode, str) else ""
    if normalized_mode not in PRESET_MODES:
        raise PresetError("Mode must be formula or manual")

    normalized_minutes = _number(usual_minutes, "Usual minutes")
    normalized_effort = _number(effort_multiplier, "Effort multiplier")
    normalized_manual = _number(manual_points, "Manual points")

    normalized_variants = _normalized_variants(variants)

    result: dict[str, Any] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        presets = document["presets"]
        folders = document.setdefault("folders", [])
        if cleaned_section.casefold() not in {
            folder.casefold() for folder in folders
        }:
            if cleaned_section.casefold() == "general":
                folders.append("General")
            else:
                raise PresetError(f"No folder named {cleaned_section!r} exists")
        folder_name = next(
            folder
            for folder in folders
            if folder.casefold() == cleaned_section.casefold()
        )
        if any(preset["name"].casefold() == cleaned_name.casefold() for preset in presets):
            raise PresetError(f"A preset named {cleaned_name!r} already exists")
        preset = {
            "schema_version": 1,
            "id": str(uuid4()),
            "name": cleaned_name,
            "section": folder_name,
            "mode": normalized_mode,
            "usual_minutes": normalized_minutes,
            "effort_multiplier": normalized_effort,
            "manual_points": normalized_manual,
            "variants": normalized_variants,
        }
        document["presets"] = [*presets, preset]
        result.update(preset)
        return document

    update_json(root / "presets.json", updater, document_type="presets")
    return result


def update_preset(
    data_dir: str | Path,
    preset_id: str,
    name: str,
    *,
    mode: str,
    usual_minutes: int | float,
    effort_multiplier: int | float,
    manual_points: int | float,
    section: str,
    variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    root = Path(data_dir)
    cleaned_name = _clean_text(name, "Preset name")
    cleaned_section = _clean_text(section, "Folder name")
    normalized_mode = mode.strip().lower() if isinstance(mode, str) else ""
    if normalized_mode not in PRESET_MODES:
        raise PresetError("Mode must be formula or manual")
    normalized_minutes = _number(usual_minutes, "Usual minutes")
    normalized_effort = _number(effort_multiplier, "Effort multiplier")
    normalized_manual = _number(manual_points, "Manual points")
    updated: dict[str, Any] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        preset = next(
            (item for item in document["presets"] if item["id"] == preset_id),
            None,
        )
        if preset is None:
            raise PresetNotFoundError(f"No preset exists with ID {preset_id!r}")
        if any(
            item["id"] != preset_id and item["name"].casefold() == cleaned_name.casefold()
            for item in document["presets"]
        ):
            raise PresetError(f"A preset named {cleaned_name!r} already exists")
        folder = next(
            (item for item in document["folders"] if item.casefold() == cleaned_section.casefold()),
            None,
        )
        if folder is None:
            raise PresetError(f"No folder named {cleaned_section!r} exists")
        existing_ids = {variant["id"] for variant in preset["variants"]}
        preset.update({
            "name": cleaned_name,
            "section": folder,
            "mode": normalized_mode,
            "usual_minutes": normalized_minutes,
            "effort_multiplier": normalized_effort,
            "manual_points": normalized_manual,
            "variants": _normalized_variants(variants, existing_ids=existing_ids),
        })
        updated.update(preset)
        return document

    update_json(root / "presets.json", updater, document_type="presets")
    return updated


def remove_preset(data_dir: str | Path, preset_id: str) -> dict[str, Any]:
    root = Path(data_dir)
    removed: dict[str, Any] = {}

    def updater(document: dict[str, Any]) -> dict[str, Any]:
        for preset in document["presets"]:
            if preset["id"] == preset_id:
                removed.update(preset)
                document["presets"] = [
                    item for item in document["presets"] if item["id"] != preset_id
                ]
                return document
        raise PresetNotFoundError(f"No preset exists with ID {preset_id!r}")

    update_json(root / "presets.json", updater, document_type="presets")
    return removed


def calculate_preset_points(
    preset: dict[str, Any],
    *,
    variant_id: str | None = None,
    time_spent_minutes: int | float | None = None,
    manual_points: int | float | None = None,
) -> float:
    if preset["mode"] == "manual":
        points = float(preset["manual_points"] if manual_points is None else manual_points)
    else:
        minutes = (
            float(preset["usual_minutes"])
            if time_spent_minutes is None
            else _number(time_spent_minutes, "Time spent")
        )
        points = minutes * float(preset["effort_multiplier"])

    if variant_id:
        variant = next(
            (item for item in preset["variants"] if item["id"] == variant_id),
            None,
        )
        if variant is None:
            raise PresetError("Unknown preset variant")
        points *= float(variant["multiplier"])
    return round(points, 2)
