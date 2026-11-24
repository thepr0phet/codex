"""Per-user dashboard definitions."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from codex.storage.json_store import read_json, update_json


class DashboardError(ValueError):
    """Raised when a dashboard operation violates the data model."""


class DashboardNotFoundError(DashboardError):
    """Raised when a dashboard ID is unknown."""


def _clean_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise DashboardError("Dashboard name must not be empty")
    return name.strip()


def list_dashboards(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    document = read_json(path)
    return list(document.get("dashboards", []))


def create_dashboard(
    data_dir: str | Path,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    path = Path(data_dir) / "users" / user_id / "dashboards.json"
    cleaned_name = _clean_name(name)
    created: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        dashboards = document.setdefault("dashboards", [])
        if any(item["name"].casefold() == cleaned_name.casefold() for item in dashboards):
            raise DashboardError(f"A dashboard named {cleaned_name!r} already exists")
        dashboard = {
            "id": str(uuid4()),
            "name": cleaned_name,
            "grid": [],
        }
        dashboards.append(dashboard)
        created.update(dashboard)
        return document

    update_json(path, update)
    return created
