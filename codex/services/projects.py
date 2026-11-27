"""Per-user project storage."""

from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from codex.services.criticality import (
    CriticalityError,
    default_criticality_levels,
    normalize_criticality_levels,
)
from codex.services.task_status import (
    TaskStatusError,
    default_task_status_levels,
    normalize_task_status_levels,
)
from codex.services.users import UserNotFoundError, list_users
from codex.storage.json_store import (
    create_json_if_absent,
    read_json,
    update_json,
)


DEFAULT_PROJECT_NAME = "Default"


class ProjectError(ValueError):
    """Raised when a project operation violates the data model."""


class ProjectNotFoundError(ProjectError):
    """Raised when a requested project does not exist."""


def _is_uuid4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def _projects_path(data_dir: str | Path, user_id: str) -> Path:
    if not _is_uuid4(user_id):
        raise UserNotFoundError(f"No user exists with ID {user_id!r}")
    if not any(user["id"] == user_id for user in list_users(data_dir)):
        raise UserNotFoundError(f"No user exists with ID {user_id!r}")
    return Path(data_dir) / "users" / user_id / "projects.json"


def _default_project() -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "name": DEFAULT_PROJECT_NAME,
        "is_default": True,
    }


def _validate(document: dict[str, Any], path: Path) -> None:
    projects = document.get("projects")
    if not isinstance(projects, list) or not projects:
        raise ProjectError(f"Invalid projects collection in {path}")
    ids: set[str] = set()
    names: set[str] = set()
    defaults = 0
    for project in projects:
        if (
            not isinstance(project, dict)
            or not _is_uuid4(project.get("id"))
            or project["id"] in ids
            or not isinstance(project.get("name"), str)
            or not project["name"].strip()
            or type(project.get("is_default", False)) is not bool
        ):
            raise ProjectError(f"Invalid project in {path}")
        normalized_name = project["name"].casefold()
        if normalized_name in names:
            raise ProjectError(f"Duplicate project name in {path}")
        if project.get("is_default", False):
            defaults += 1
        if "criticality_levels" in project and project["criticality_levels"] is not None:
            try:
                normalize_criticality_levels(project["criticality_levels"])
            except CriticalityError as error:
                raise ProjectError(f"Invalid project criticality levels in {path}: {error}") from error
        if "task_status_levels" in project and project["task_status_levels"] is not None:
            try:
                normalize_task_status_levels(project["task_status_levels"])
            except TaskStatusError as error:
                raise ProjectError(f"Invalid project Task Status levels in {path}: {error}") from error
        names.add(normalized_name)
        ids.add(project["id"])
    if defaults != 1:
        raise ProjectError(f"Expected exactly one Default project in {path}")


def _ensure_projects(data_dir: str | Path, user_id: str) -> Path:
    path = _projects_path(data_dir, user_id)
    create_json_if_absent(
        path,
        {"schema_version": 1, "projects": [_default_project()]},
    )

    def ensure_default(document: dict[str, Any]) -> dict[str, Any]:
        projects = document.setdefault("projects", [])
        if not any(project.get("is_default") for project in projects):
            projects.insert(0, _default_project())
        _validate(document, path)
        return document

    update_json(path, ensure_default)
    return path


def list_projects(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    path = _ensure_projects(data_dir, user_id)
    projects = read_json(path).get("projects", [])
    return sorted(
        (dict(project) for project in projects),
        key=lambda project: (not project.get("is_default", False), project["name"].casefold()),
    )


def get_default_project_id(data_dir: str | Path, user_id: str) -> str:
    return next(
        project["id"]
        for project in list_projects(data_dir, user_id)
        if project.get("is_default")
    )


def get_project(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
) -> dict[str, Any]:
    if not _is_uuid4(project_id):
        raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
    project = next(
        (
            project
            for project in list_projects(data_dir, user_id)
            if project["id"] == project_id
        ),
        None,
    )
    if project is None:
        raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
    return project


def create_project(
    data_dir: str | Path,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise ProjectError("Project name must not be empty")
    cleaned_name = name.strip()
    if len(cleaned_name) > 120:
        raise ProjectError("Project name cannot exceed 120 characters")
    path = _ensure_projects(data_dir, user_id)
    created: dict[str, Any] = {}

    def add(document: dict[str, Any]) -> dict[str, Any]:
        projects = document["projects"]
        if any(project["name"].casefold() == cleaned_name.casefold() for project in projects):
            raise ProjectError(f"A project named {cleaned_name!r} already exists")
        project = {
            "id": str(uuid4()),
            "name": cleaned_name,
            "is_default": False,
        }
        projects.append(project)
        _validate(document, path)
        created.update(project)
        return document

    update_json(path, add)
    return created


def rename_project(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    name: str,
) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise ProjectError("Project name must not be empty")
    cleaned_name = name.strip()
    if len(cleaned_name) > 120:
        raise ProjectError("Project name cannot exceed 120 characters")
    path = _ensure_projects(data_dir, user_id)
    renamed: dict[str, Any] = {}

    def rename(document: dict[str, Any]) -> dict[str, Any]:
        project = next(
            (item for item in document["projects"] if item["id"] == project_id),
            None,
        )
        if project is None:
            raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
        if project.get("is_default"):
            raise ProjectError("The Default project cannot be renamed")
        if any(
            item["id"] != project_id
            and item["name"].casefold() == cleaned_name.casefold()
            for item in document["projects"]
        ):
            raise ProjectError(f"A project named {cleaned_name!r} already exists")
        project["name"] = cleaned_name
        renamed.update(project)
        _validate(document, path)
        return document

    update_json(path, rename)
    return renamed


def get_effective_criticality_levels(
    data_dir: str | Path,
    user_id: str | None,
    project_id: str = "",
) -> list[dict[str, str]]:
    """Return the active criticality levels for a project (or instance defaults)."""
    settings_path = Path(data_dir) / "settings.json"
    if settings_path.exists():
        raw_tc = read_json(settings_path).get("task_criticality")
        if isinstance(raw_tc, dict) and raw_tc.get("levels") is not None:
            default_levels = normalize_criticality_levels(raw_tc["levels"])
        else:
            default_levels = default_criticality_levels()
    else:
        default_levels = default_criticality_levels()

    if user_id and project_id:
        try:
            project = get_project(data_dir, user_id, project_id)
        except (ProjectNotFoundError, UserNotFoundError):
            return default_levels
        custom_levels = project.get("criticality_levels")
        if custom_levels is not None:
            return normalize_criticality_levels(custom_levels)
    return default_levels


def list_known_criticality_levels(
    data_dir: str | Path,
    user_id: str | None,
) -> list[dict[str, str]]:
    """Return deduplicated criticality levels across instance defaults and a user's projects."""
    seen: set[str] = set()
    combined: list[dict[str, str]] = []
    for level in get_effective_criticality_levels(data_dir, user_id):
        if level["key"] not in seen:
            seen.add(level["key"])
            combined.append(level)
    if user_id:
        for project in list_projects(data_dir, user_id):
            custom = project.get("criticality_levels")
            if custom is None:
                continue
            for level in normalize_criticality_levels(custom):
                if level["key"] not in seen:
                    seen.add(level["key"])
                    combined.append(level)
    return combined


def update_project_criticality_levels(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    levels: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """Set custom criticality levels for a project, or None to inherit instance defaults."""
    if not _is_uuid4(project_id):
        raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
    normalized: list[dict[str, str]] | None = None
    if levels is not None:
        try:
            normalized = normalize_criticality_levels(levels)
        except CriticalityError as error:
            raise ProjectError(str(error)) from error

    path = _ensure_projects(data_dir, user_id)
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        project = next(
            (item for item in document["projects"] if item["id"] == project_id),
            None,
        )
        if project is None:
            raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
        if normalized is None:
            project.pop("criticality_levels", None)
        else:
            project["criticality_levels"] = normalized
        _validate(document, path)
        updated.update(project)
        return document

    update_json(path, apply)
    return updated


def get_effective_task_status_levels(
    data_dir: str | Path,
    user_id: str | None,
    project_id: str = "",
) -> list[dict[str, str]]:
    """Return custom Project Task Status levels or instance defaults."""
    settings_path = Path(data_dir) / "settings.json"
    if settings_path.exists():
        raw_status = read_json(settings_path).get("task_status")
        if isinstance(raw_status, dict) and raw_status.get("levels") is not None:
            default_levels = normalize_task_status_levels(raw_status["levels"])
        else:
            default_levels = default_task_status_levels()
    else:
        default_levels = default_task_status_levels()

    if user_id and project_id:
        try:
            project = get_project(data_dir, user_id, project_id)
        except (ProjectNotFoundError, UserNotFoundError):
            return default_levels
        custom_levels = project.get("task_status_levels")
        if custom_levels is not None:
            return normalize_task_status_levels(custom_levels)
    return default_levels


def update_project_task_status_levels(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    levels: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """Set custom Task Status levels for a Project, or inherit instance defaults."""
    if not _is_uuid4(project_id):
        raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
    normalized: list[dict[str, str]] | None = None
    if levels is not None:
        try:
            normalized = normalize_task_status_levels(levels)
        except TaskStatusError as error:
            raise ProjectError(str(error)) from error

    path = _ensure_projects(data_dir, user_id)
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        project = next(
            (item for item in document["projects"] if item["id"] == project_id),
            None,
        )
        if project is None:
            raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
        if normalized is None:
            project.pop("task_status_levels", None)
        else:
            project["task_status_levels"] = normalized
        _validate(document, path)
        updated.update(project)
        return document

    update_json(path, apply)
    return updated


def delete_project(data_dir: str | Path, user_id: str, project_id: str) -> None:
    path = _ensure_projects(data_dir, user_id)
    project = get_project(data_dir, user_id, project_id)
    if project.get("is_default"):
        replacement = next(
            (
                item
                for item in list_projects(data_dir, user_id)
                if item["id"] != project_id
            ),
            None,
        )
        if replacement is None:
            raise ProjectError("The Default project cannot be deleted while it is the only project")
        default_project_id = replacement["id"]
    else:
        default_project_id = get_default_project_id(data_dir, user_id)
    from codex.services.presets import reassign_project_presets
    from codex.services.todo_lists import (
        list_lists,
        reassign_project_tasks,
        update_list_document,
    )

    reassign_project_presets(
        data_dir,
        project_id,
        default_project_id if project.get("is_default") else "",
    )
    reassign_project_tasks(
        data_dir,
        user_id,
        project_id,
        default_project_id,
    )
    for todo_list in list_lists(data_dir, user_id):
        filter_rule = todo_list.get("filter", {})
        reassign_filter = (
            filter_rule.get("field") == "project_id"
            and filter_rule.get("value") == project_id
        )
        reassign_default = todo_list.get("default_project_id") == project_id
        if reassign_filter or reassign_default:
            def reassign_project_defaults(
                document: dict[str, Any],
            ) -> dict[str, Any]:
                current_filter = document.get("filter", {})
                if (
                    current_filter.get("field") == "project_id"
                    and current_filter.get("value") == project_id
                ):
                    document["filter"] = {
                        **current_filter,
                        "value": default_project_id,
                    }
                if document.get("default_project_id") == project_id:
                    document["default_project_id"] = default_project_id
                return document

            update_list_document(
                data_dir,
                user_id,
                todo_list["id"],
                reassign_project_defaults,
            )

    def delete(document: dict[str, Any]) -> dict[str, Any]:
        project = next(
            (item for item in document["projects"] if item["id"] == project_id),
            None,
        )
        if project is None:
            raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
        if project.get("is_default"):
            replacement = next(
                item for item in document["projects"] if item["id"] != project_id
            )
            replacement["is_default"] = True
        document["projects"] = [
            item for item in document["projects"] if item["id"] != project_id
        ]
        _validate(document, path)
        return document

    update_json(path, delete)
