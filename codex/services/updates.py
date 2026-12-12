"""Safe GitHub updates for source-checkout installations."""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from codex.storage.backup import BackupError, create_backup


_REMOTE = "origin"
_BRANCH = "main"
_GITHUB_REPOSITORY = "thepr0phet/codex"
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40,64}$")


class UpdateError(ValueError):
    """Raised when an update cannot be checked or applied safely."""


@dataclass(frozen=True)
class UpdateCheck:
    current_commit: str
    latest_commit: str
    update_available: bool
    working_tree_clean: bool


@dataclass(frozen=True)
class UpdateResult:
    commit: str
    backup_path: Path


def _git(repo_dir: Path, *arguments: str, timeout: int = 120) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_dir), *arguments],
            check=False,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise UpdateError("Git is required to update a source checkout.") from error
    except subprocess.TimeoutExpired as error:
        raise UpdateError("Git did not finish before the update timed out.") from error

    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise UpdateError(detail or "Git operation failed.")
    return result.stdout.strip()


def _validate_repository(repo_dir: Path) -> None:
    if not (repo_dir / ".git").exists():
        raise UpdateError(
            "This installation is not a Git checkout. Update the source on the host "
            "and rebuild the Docker image."
        )

    remote_url = _git(repo_dir, "remote", "get-url", _REMOTE)
    if remote_url.startswith("git@github.com:"):
        repository = remote_url.removeprefix("git@github.com:")
    else:
        parsed = urlsplit(remote_url)
        if (
            parsed.scheme not in {"https", "ssh"}
            or parsed.hostname != "github.com"
            or parsed.password is not None
            or parsed.port is not None
        ):
            raise UpdateError("The configured origin is not the expected GitHub repository.")
        if parsed.username not in {None, "git"}:
            raise UpdateError("The configured origin is not the expected GitHub repository.")
        repository = parsed.path.lstrip("/")
    if repository.removesuffix(".git").rstrip("/") != _GITHUB_REPOSITORY:
        raise UpdateError("The configured origin is not the expected GitHub repository.")

    branch = _git(repo_dir, "branch", "--show-current")
    if branch != _BRANCH:
        raise UpdateError(
            f"Updates are supported only from the {_BRANCH!r} branch; "
            f"this checkout is on {branch or 'a detached HEAD'}."
        )


def check_for_updates(repo_dir: str | Path) -> UpdateCheck:
    """Fetch GitHub's main branch and compare it with this checkout."""
    root = Path(repo_dir).resolve()
    _validate_repository(root)
    _git(root, "fetch", "--quiet", _REMOTE, _BRANCH)

    current_commit = _git(root, "rev-parse", "HEAD")
    latest_commit = _git(root, "rev-parse", f"refs/remotes/{_REMOTE}/{_BRANCH}")
    if not _COMMIT_PATTERN.fullmatch(current_commit) or not _COMMIT_PATTERN.fullmatch(
        latest_commit
    ):
        raise UpdateError("Git returned an invalid commit ID.")

    counts = _git(
        root,
        "rev-list",
        "--left-right",
        "--count",
        f"{current_commit}...{latest_commit}",
    ).split()
    if len(counts) != 2 or not all(value.isdecimal() for value in counts):
        raise UpdateError("Git returned an invalid branch comparison.")
    local_only, remote_only = (int(value) for value in counts)
    if local_only:
        raise UpdateError(
            "This checkout has commits that are not on GitHub's main branch; "
            "the updater will not overwrite or reconcile them."
        )

    working_tree_clean = not _git(
        root, "status", "--porcelain", "--untracked-files=all"
    )
    return UpdateCheck(
        current_commit=current_commit,
        latest_commit=latest_commit,
        update_available=remote_only > 0,
        working_tree_clean=working_tree_clean,
    )


def apply_update(
    repo_dir: str | Path,
    data_dir: str | Path,
) -> UpdateResult | None:
    """Back up instance data, then fast-forward a clean checkout to GitHub."""
    root = Path(repo_dir).resolve()
    status = check_for_updates(root)
    if not status.update_available:
        return None
    if not status.working_tree_clean:
        raise UpdateError(
            "Local code changes or untracked files are present. Commit, stash, or "
            "remove them before updating; no files were changed."
        )

    try:
        backup_path = create_backup(data_dir)
    except (BackupError, OSError) as error:
        raise UpdateError(
            f"Could not create and verify the pre-update data backup; "
            f"the update was not applied: {error}"
        ) from error

    try:
        _git(root, "merge", "--ff-only", status.latest_commit)
        installed_commit = _git(root, "rev-parse", "HEAD")
        if installed_commit != status.latest_commit:
            raise UpdateError("The checkout did not reach the verified GitHub commit.")
    except UpdateError as error:
        raise UpdateError(
            f"Update failed after creating verified backup {backup_path}: {error}"
        ) from error

    return UpdateResult(commit=status.latest_commit, backup_path=backup_path)
