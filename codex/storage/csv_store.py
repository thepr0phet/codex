"""CSV append and edit operations for CODEX logs."""

import csv
import os
from pathlib import Path
from typing import Any

from codex.storage.locking import ensure_directory, file_lock


POINTS_LOG_COLUMNS = (
    "row_id",
    "timestamp_et",
    "user_id",
    "entry_id",
    "task_name",
    "preset_id",
    "variant",
    "source",
    "points",
    "time_spent_minutes",
    "action",
)
TASK_OUTCOMES_COLUMNS = (
    "row_id",
    "timestamp_et",
    "user_id",
    "entry_id",
    "task_id",
    "task_name",
    "outcome",
    "project_id",
    "priority",
    "points",
    "action",
)
PREVIOUS_TASK_OUTCOMES_COLUMNS = (
    "row_id",
    "timestamp_et",
    "user_id",
    "entry_id",
    "task_id",
    "task_name",
    "outcome",
    "project_id",
    "points",
    "action",
)
LEGACY_TASK_OUTCOMES_COLUMNS = (
    "row_id",
    "timestamp_et",
    "user_id",
    "entry_id",
    "task_id",
    "task_name",
    "outcome",
    "points",
    "action",
)


class CsvStoreError(ValueError):
    """Raised when a CSV log cannot safely be read or written."""


def ensure_csv(path: str | Path, columns: tuple[str, ...]) -> None:
    """Create a CSV log with its approved header, without replacing existing data."""
    target = Path(path)
    ensure_directory(target.parent)
    with file_lock(target):
        if not os.path.lexists(target):
            with target.open("x", encoding="utf-8", newline="") as destination:
                csv.writer(destination).writerow(columns)
            return
        with target.open("r", encoding="utf-8", newline="") as source:
            reader = csv.reader(source)
            header = next(reader, None)
        if (
            tuple(header or ()) in {
                LEGACY_TASK_OUTCOMES_COLUMNS,
                PREVIOUS_TASK_OUTCOMES_COLUMNS,
            }
            and tuple(columns) == TASK_OUTCOMES_COLUMNS
        ):
            migrate_task_outcomes(target)
            return
        if tuple(header or ()) != columns:
            raise CsvStoreError(f"Unexpected CSV header in {target}")


def migrate_task_outcomes(target: Path) -> None:
    """Add new approved fields to existing outcome rows without changing logical entries."""
    with target.open("r", encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    temporary = target.with_name(f"{target.name}.migration")
    with temporary.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=TASK_OUTCOMES_COLUMNS)
        writer.writeheader()
        for row in rows:
            migrated = {column: row.get(column, "") for column in TASK_OUTCOMES_COLUMNS}
            writer.writerow(migrated)
    os.replace(temporary, target)


def append_csv_row(
    path: str | Path,
    columns: tuple[str, ...],
    row: dict[str, Any],
) -> None:
    """Append one CSV row under the file lock."""
    if set(row) != set(columns):
        raise CsvStoreError("CSV row fields do not match the approved columns")
    ensure_csv(path, columns)
    target = Path(path)
    with file_lock(target):
        with target.open("a", encoding="utf-8", newline="") as destination:
            csv.DictWriter(destination, fieldnames=columns).writerow(row)


def read_csv_rows(path: str | Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    """Read a CSV log after validating its header."""
    ensure_csv(path, columns)
    target = Path(path)
    with file_lock(target):
        with target.open("r", encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if tuple(reader.fieldnames or ()) != columns:
                raise CsvStoreError(f"Unexpected CSV header in {target}")
            return [dict(row) for row in reader]
