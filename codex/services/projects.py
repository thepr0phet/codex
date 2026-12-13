"""Instance-wide project storage."""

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
    atomic_write_json,
    create_json_if_absent,
    list_json_files,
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
    return Path(data_dir) / "projects.json"


def _default_project() -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "name": DEFAULT_PROJECT_NAME,
        "is_default": True,
    }


def _validate(document: dict[str, Any], path: Path) -> None:
    aliases = document.get("legacy_project_id_map", {})
    if not isinstance(aliases, dict) or any(
        not _is_uuid4(old_id) or not _is_uuid4(new_id)
        for old_id, new_id in aliases.items()
    ):
        raise ProjectError(f"Invalid historical project map in {path}")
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
            or (
                "owner_user_id" in project
                and not _is_uuid4(project.get("owner_user_id"))
            )
            or (
                "everyone" in project
                and type(project.get("everyone")) is not bool
            )
            or (
                "user_ids" in project
                and (
                    not isinstance(project["user_ids"], list)
                    or not all(_is_uuid4(item) for item in project["user_ids"])
                    or len(project["user_ids"]) != len(set(project["user_ids"]))
                )
            )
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


def _legacy_projects_document(data_dir: Path, user_id: str) -> dict[str, Any]:
    path = data_dir / "users" / user_id / "projects.json"
    if path.is_file():
        document = read_json(path)
        _validate(document, path)
        return document
    return {"schema_version": 1, "projects": [_default_project()]}


def _collect_legacy_projects(data_dir: Path) -> dict[str, Any]:
    canonical_by_name: dict[str, dict[str, Any]] = {}
    project_id_map: dict[str, str] = {}
    for user in list_users(data_dir):
        user_id = user["id"]
        for legacy_project in _legacy_projects_document(data_dir, user_id)["projects"]:
            key = legacy_project["name"].strip().casefold()
            project = canonical_by_name.get(key)
            if project is None:
                project = dict(legacy_project)
                project.update(
                    owner_user_id=user_id,
                    everyone=True,
                    user_ids=[],
                )
                canonical_by_name[key] = project
            elif legacy_project.get("is_default"):
                project["is_default"] = True
            project_id_map[legacy_project["id"]] = project["id"]

    projects = list(canonical_by_name.values())
    if not any(project.get("is_default") for project in projects):
        default = _default_project()
        default.update(
            owner_user_id=list_users(data_dir)[0]["id"],
            everyone=True,
            user_ids=[],
        )
        projects.insert(0, default)
    default_project = next(project for project in projects if project.get("is_default"))
    default_project["name"] = DEFAULT_PROJECT_NAME
    return {
        "schema_version": 1,
        "projects": projects,
        "pending_project_id_map": project_id_map,
    }


def _remap_project_values(value: Any, project_id_map: dict[str, str]) -> Any:
    if isinstance(value, dict):
        for key, item in list(value.items()):
            if key in {"project_id", "default_project_id"} and isinstance(item, str):
                value[key] = project_id_map.get(item, item)
            elif (
                key == "filter"
                and isinstance(item, dict)
                and item.get("field") == "project_id"
                and isinstance(item.get("value"), str)
            ):
                item["value"] = project_id_map.get(item["value"], item["value"])
            elif key in {"project_ids", "disabled_project_ids"} and isinstance(item, list):
                value[key] = list(dict.fromkeys(
                    project_id_map.get(project_id, project_id)
                    if isinstance(project_id, str)
                    else project_id
                    for project_id in item
                ))
            else:
                _remap_project_values(item, project_id_map)
    elif isinstance(value, list):
        for item in value:
            _remap_project_values(item, project_id_map)
    return value


def _remap_legacy_references(data_dir: Path, project_id_map: dict[str, str]) -> None:
    def remap_file(path: Path, *, task_store: bool = False) -> None:
        if not path.is_file():
            return

        def remap(document: dict[str, Any]) -> dict[str, Any]:
            _remap_project_values(document, project_id_map)
            if task_store:
                for schedule in document.get("recurring_schedules", []):
                    template = schedule.get("task_template")
                    if isinstance(template, dict):
                        _remap_project_values(template, project_id_map)
            return document

        update_json(path, remap)

    remap_file(data_dir / "settings.json")
    remap_file(data_dir / "presets.json")
    remap_file(data_dir / "tasks.json", task_store=True)
    for user in list_users(data_dir):
        profile_dir = data_dir / "users" / user["id"]
        remap_file(profile_dir / "settings.json")
        remap_file(profile_dir / "dashboards.json")
        remap_file(profile_dir / "tasks.json", task_store=True)
        lists_dir = profile_dir / "lists"
        for path in list_json_files(lists_dir):
            remap_file(path)


def _ensure_projects(data_dir: str | Path, user_id: str) -> Path:
    root = Path(data_dir)
    path = _projects_path(root, user_id)
    if not path.is_file():
        create_json_if_absent(path, _collect_legacy_projects(root))
    document = read_json(path)
    pending_map = document.get("pending_project_id_map", {})
    if pending_map:
        if not isinstance(pending_map, dict) or not all(
            isinstance(old_id, str)
            and isinstance(new_id, str)
            and _is_uuid4(old_id)
            and _is_uuid4(new_id)
            for old_id, new_id in pending_map.items()
        ):
            raise ProjectError(f"Invalid project migration map in {path}")
        _remap_legacy_references(root, pending_map)

        def finish_migration(current: dict[str, Any]) -> dict[str, Any]:
            aliases = current.setdefault("legacy_project_id_map", {})
            aliases.update(pending_map)
            current.pop("pending_project_id_map", None)
            return current

        document = update_json(path, finish_migration)
    _validate(document, path)
    return path


def canonical_project_id(data_dir: str | Path, project_id: str) -> str:
    """Resolve a historical per-profile project ID to its shared project ID."""
    path = Path(data_dir) / "projects.json"
    if not path.is_file():
        return project_id
    aliases = read_json(path).get("legacy_project_id_map", {})
    return aliases.get(project_id, project_id) if isinstance(aliases, dict) else project_id


def list_projects(data_dir: str | Path, user_id: str) -> list[dict[str, Any]]:
    path = _ensure_projects(data_dir, user_id)
    projects = read_json(path).get("projects", [])
    return sorted(
        (
            dict(project)
            for project in projects
            if project.get("everyone", True)
            or project.get("owner_user_id") == user_id
            or user_id in project.get("user_ids", [])
        ),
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
            "owner_user_id": user_id,
            "everyone": False,
            "user_ids": [],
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
        if project.get("owner_user_id") != user_id:
            raise ProjectError("Only the project owner can rename this project")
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


def update_project_access(
    data_dir: str | Path,
    user_id: str,
    project_id: str,
    *,
    everyone: bool,
    user_ids: list[str],
) -> dict[str, Any]:
    if type(everyone) is not bool:
        raise ProjectError("Project access must specify Everyone or selected users")
    valid_user_ids = {user["id"] for user in list_users(data_dir)}
    cleaned_user_ids = list(dict.fromkeys(
        selected_id
        for selected_id in user_ids
        if isinstance(selected_id, str) and selected_id in valid_user_ids
    ))
    if len(cleaned_user_ids) != len(user_ids):
        raise ProjectError("One or more selected users do not exist")
    path = _ensure_projects(data_dir, user_id)
    updated: dict[str, Any] = {}

    def apply(document: dict[str, Any]) -> dict[str, Any]:
        project = next(
            (item for item in document["projects"] if item["id"] == project_id),
            None,
        )
        if project is None:
            raise ProjectNotFoundError(f"No project exists with ID {project_id!r}")
        if project.get("owner_user_id") != user_id:
            raise ProjectError("Only the project owner can change project access")
        project["everyone"] = everyone
        project["user_ids"] = [] if everyone else [
            selected_id for selected_id in cleaned_user_ids if selected_id != user_id
        ]
        _validate(document, path)
        updated.update(project)
        return document

    update_json(path, apply)
    return updated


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
        if project.get("owner_user_id") != user_id:
            raise ProjectError("Only the project owner can change project settings")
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
        if project.get("owner_user_id") != user_id:
            raise ProjectError("Only the project owner can change project settings")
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
    project_id = canonical_project_id(data_dir, project_id)
    project = get_project(data_dir, user_id, project_id)
    if project.get("owner_user_id") != user_id:
        raise ProjectError("Only the project owner can delete this project")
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
    for user in list_users(data_dir):
        project_user_id = user["id"]
        for todo_list in list_lists(data_dir, project_user_id):
            reassign_filter = any(
                filter_rule.get("field") == "project_id"
                and filter_rule.get("value") == project_id
                for filter_rule in todo_list.get("filters", [])
            )
            reassign_default = todo_list.get("default_project_id") == project_id
            if reassign_filter or reassign_default:
                def reassign_project_defaults(
                    document: dict[str, Any],
                ) -> dict[str, Any]:
                    filters = document.get("filters", [])
                    document["filters"] = [
                        {
                            **filter_rule,
                            "value": default_project_id,
                        }
                        if filter_rule.get("field") == "project_id"
                        and filter_rule.get("value") == project_id
                        else filter_rule
                        for filter_rule in filters
                    ]
                    document["filter"] = (
                        document["filters"][0] if document["filters"] else {}
                    )
                    if document.get("default_project_id") == project_id:
                        document["default_project_id"] = default_project_id
                    return document

                update_list_document(
                    data_dir,
                    project_user_id,
                    todo_list["id"],
                    reassign_project_defaults,
                )
        dashboards_path = Path(data_dir) / "users" / project_user_id / "dashboards.json"
        if dashboards_path.is_file():
            def reassign_dashboard_projects(
                document: dict[str, Any],
            ) -> dict[str, Any]:
                for dashboard in document.get("dashboards", []):
                    dashboard["project_ids"] = [
                        default_project_id if item == project_id and project.get("is_default") else item
                        for item in dashboard.get("project_ids", [])
                        if item != project_id or project.get("is_default")
                    ]
                return document

            update_json(dashboards_path, reassign_dashboard_projects)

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
