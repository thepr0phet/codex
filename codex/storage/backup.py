"""Instance backups, exports, and validated restore operations."""

import json
import os
import shutil
import stat
import tempfile
import uuid
import zipfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from codex.bootstrap import BootstrapError, bootstrap_data
from codex.storage.migrations import MigrationError, validate_schema_version


class BackupError(ValueError):
    """Raised when an instance archive cannot be safely created or restored."""


_CORE_FILES = {
    "settings.json",
    "users.json",
    "presets.json",
    "points-log.csv",
    "task-outcomes.csv",
}
_OPTIONAL_CORE_FILES = {
    "point-balances.json",
    "projects.json",
    "tasks.json",
    "shared-task-model.json",
}
_ARCHIVE_CORE_FILES = _CORE_FILES | _OPTIONAL_CORE_FILES
_DATA_DIRECTORIES = {"users", "uploads"}
_MAX_ARCHIVE_FILES = 10_000
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024


def archive_filename(prefix: str) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{timestamp}-{uuid.uuid4().hex[:8]}.zip"


def _is_transient(path: Path) -> bool:
    return path.name.endswith((".lock", ".tmp"))


def _archive_files(data_dir: Path) -> Iterator[Path]:
    for path in data_dir.iterdir():
        if path.name in _ARCHIVE_CORE_FILES:
            if path.is_file() and not path.is_symlink() and not _is_transient(path):
                yield path
        elif path.name in _DATA_DIRECTORIES and path.is_dir() and not path.is_symlink():
            for child in path.rglob("*"):
                if child.is_file() and not child.is_symlink() and not _is_transient(child):
                    yield child


def create_archive(data_dir: str | Path, destination: str | Path | BinaryIO) -> None:
    """Write approved instance data to a ZIP file, excluding transient state."""
    root = Path(data_dir)
    if not root.is_dir():
        raise BackupError(f"Data directory does not exist: {root}")
    try:
        with zipfile.ZipFile(
            destination,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
        ) as archive:
            for path in sorted(_archive_files(root), key=lambda item: item.as_posix()):
                archive.write(path, path.relative_to(root).as_posix())
    except OSError:
        raise
    except (ValueError, zipfile.LargeZipFile) as error:
        raise BackupError(f"Could not create ZIP archive: {error}") from error


def create_backup(data_dir: str | Path) -> Path:
    """Create a uniquely named manual backup under ``data/backups``."""
    root = Path(data_dir)
    backup_dir = root / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    destination = backup_dir / archive_filename("codex-backup")
    try:
        create_archive(root, destination)
        verify_archive(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def verify_archive(archive_path: str | Path) -> None:
    """Verify an archive's integrity and that its data can be restored."""
    with tempfile.TemporaryDirectory(prefix="codex-backup-verify-") as staging_dir:
        staging = Path(staging_dir)
        try:
            with zipfile.ZipFile(archive_path, mode="r") as archive:
                damaged_member = archive.testzip()
                if damaged_member is not None:
                    raise BackupError(
                        f"Backup contains a damaged file: {damaged_member}"
                    )
                members = _validate_archive(archive)
                _extract_archive(archive, members, staging)
        except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as error:
            raise BackupError(f"Could not verify ZIP archive: {error}") from error
        _validate_staged_data(staging)


def _validate_archive(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members: list[zipfile.ZipInfo] = []
    seen: set[str] = set()
    required_files: set[str] = set()
    total_size = 0

    for info in archive.infolist():
        name = info.filename
        if not name or name.startswith("/") or "\\" in name or "\x00" in name:
            raise BackupError("Archive contains an unsafe path")

        is_directory = info.is_dir()
        path_text = name[:-1] if is_directory else name
        parts = path_text.split("/")
        if any(part in {"", ".", ".."} or ":" in part for part in parts):
            raise BackupError(f"Archive contains an unsafe path: {name}")
        if any(part.endswith((" ", ".")) for part in parts):
            raise BackupError(f"Archive contains a non-portable path: {name}")
        if any(part.endswith((".lock", ".tmp")) for part in parts):
            raise BackupError("Archive must not contain lock or temporary files")

        normalized = "/".join(parts).casefold()
        if normalized in seen:
            raise BackupError(f"Archive contains a duplicate path: {name}")
        seen.add(normalized)
        if len(seen) > _MAX_ARCHIVE_FILES:
            raise BackupError("Archive contains too many entries")

        unix_mode = info.external_attr >> 16
        if stat.S_ISLNK(unix_mode):
            raise BackupError("Archive must not contain symbolic links")
        if info.flag_bits & 0x1:
            raise BackupError("Encrypted archives are not supported")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise BackupError("Archive uses an unsupported compression method")

        if len(parts) == 1 and parts[0] in _ARCHIVE_CORE_FILES:
            if is_directory:
                raise BackupError(f"Expected a file in the archive: {name}")
            required_files.add(parts[0])
        elif parts[0] == "users" and (is_directory or len(parts) > 2):
            pass
        elif parts[0] == "uploads":
            pass
        else:
            raise BackupError(f"Archive contains data outside the approved folders: {name}")

        if not is_directory:
            total_size += info.file_size
            if total_size > MAX_ARCHIVE_BYTES:
                raise BackupError("Archive expands beyond the 1 GiB restore limit")
            members.append(info)
        if len(members) > _MAX_ARCHIVE_FILES:
            raise BackupError("Archive contains too many files")

    missing = _CORE_FILES - required_files
    if missing:
        raise BackupError(
            "Archive is missing required data files: " + ", ".join(sorted(missing))
        )
    return members


def _extract_archive(
    archive: zipfile.ZipFile,
    members: list[zipfile.ZipInfo],
    destination: Path,
) -> None:
    total_size = 0
    for info in members:
        relative = PurePosixPath(info.filename)
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        try:
            with archive.open(info) as source, target.open("xb") as output:
                while chunk := source.read(1024 * 1024):
                    written += len(chunk)
                    total_size += len(chunk)
                    if written > info.file_size or total_size > MAX_ARCHIVE_BYTES:
                        raise BackupError("Archive expands beyond its declared safe size")
                    output.write(chunk)
        except (OSError, zipfile.BadZipFile, RuntimeError) as error:
            raise BackupError(f"Could not extract archive file {info.filename}: {error}") from error
        if written != info.file_size:
            raise BackupError(f"Archive file has an invalid size: {info.filename}")


def _validate_staged_data(staging: Path) -> None:
    try:
        bootstrap_data(staging)
    except (BootstrapError, OSError, ValueError) as error:
        raise BackupError(f"Archive data is invalid: {error}") from error

    users_path = staging / "users.json"
    users = json.loads(users_path.read_text(encoding="utf-8"))["users"]
    user_ids = {user["id"] for user in users}
    profiles_dir = staging / "users"
    profile_ids = {
        profile.name for profile in profiles_dir.iterdir() if profile.is_dir()
    }
    if profile_ids != user_ids:
        raise BackupError("Archive user profiles do not match users.json")
    for user_id in user_ids:
        profile_dir = profiles_dir / user_id
        if not (profile_dir / "settings.json").is_file() or not (
            profile_dir / "dashboards.json"
        ).is_file():
            raise BackupError(f"Archive is missing profile data for user {user_id}")

    for path in staging.rglob("*.json"):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("expected a JSON object")
            validate_schema_version(document, path.relative_to(staging).as_posix())
        except (json.JSONDecodeError, OSError, MigrationError, ValueError) as error:
            raise BackupError(f"Archive contains invalid JSON in {path.name}: {error}") from error


def _remove_lock_files(directory: Path) -> None:
    for path in directory.rglob("*.lock"):
        if path.is_file() and not path.is_symlink():
            path.unlink()


def _preserve_backups(current_data: Path, restored_data: Path) -> None:
    current_backups = current_data / "backups"
    restored_backups = restored_data / "backups"
    if not current_backups.is_dir() or current_backups.is_symlink():
        return
    for path in current_backups.iterdir():
        if path.is_file() and not path.is_symlink() and path.suffix.casefold() == ".zip":
            shutil.copy2(path, restored_backups / path.name)


def restore_archive(data_dir: str | Path, source: BinaryIO) -> Path:
    """Validate an archive, preserve a safety backup, then replace instance data."""
    root = Path(data_dir).resolve()
    if not root.is_dir():
        raise BackupError(f"Data directory does not exist: {root}")

    staging = Path(tempfile.mkdtemp(prefix=f".{root.name}.restore-", dir=root.parent))
    old_data = root.with_name(f".{root.name}.previous-{uuid.uuid4().hex}")
    try:
        try:
            source.seek(0, os.SEEK_END)
            if source.tell() > MAX_ARCHIVE_BYTES:
                raise BackupError("Archive exceeds the 1 GiB restore limit")
            source.seek(0)
            with zipfile.ZipFile(source, mode="r") as archive:
                members = _validate_archive(archive)
                _extract_archive(archive, members, staging)
        except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as error:
            raise BackupError(f"Could not read ZIP archive: {error}") from error

        _validate_staged_data(staging)
        _remove_lock_files(staging)
        _preserve_backups(root, staging)

        safety_backup = staging / "backups" / archive_filename("codex-safety-backup")
        create_archive(root, safety_backup)

        os.replace(root, old_data)
        try:
            os.replace(staging, root)
        except OSError as error:
            try:
                os.replace(old_data, root)
            except OSError as rollback_error:
                raise BackupError(
                    f"Restore could not replace the data directory; previous data remains at {old_data}"
                ) from rollback_error
            raise BackupError(f"Restore could not replace the data directory: {error}") from error

        try:
            shutil.rmtree(old_data)
        except OSError as error:
            raise BackupError(
                f"Restore succeeded, but previous data remains at {old_data}: {error}"
            ) from error
        return root / "backups" / safety_backup.name
    except (OSError, zipfile.BadZipFile) as error:
        raise BackupError(f"Could not restore archive: {error}") from error
    finally:
        if staging.exists():
            shutil.rmtree(staging)
