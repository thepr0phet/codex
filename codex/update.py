"""Command-line entry point for checking and applying safe CODEX updates."""

import argparse
import sys
from pathlib import Path

from codex.config import get_data_dir
from codex.services.updates import UpdateError, apply_update, check_for_updates
from codex.storage.backup import BackupError, restore_archive


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check", action="store_true", help="check GitHub for updates")
    actions.add_argument("--apply", action="store_true", help="back up data and apply an update")
    actions.add_argument(
        "--restore-backup",
        type=Path,
        metavar="ZIP",
        help="restore instance data from a backup archive",
    )
    arguments = parser.parse_args(argv)
    repo_dir = Path(__file__).resolve().parents[1]
    data_dir = get_data_dir()

    try:
        if arguments.check:
            status = check_for_updates(repo_dir)
            current = status.current_commit[:12]
            latest = status.latest_commit[:12]
            if status.update_available:
                print(f"Update available: {current} -> {latest}")
            else:
                print(f"CODEX is up to date at {current}.")
            if not status.working_tree_clean:
                print("Local changes are present; applying an update is disabled.")
            return 0

        if arguments.apply:
            result = apply_update(repo_dir, data_dir)
            if result is None:
                print("CODEX is already up to date.")
                return 0
            print(f"Updated to {result.commit[:12]}.")
            print(f"Verified pre-update backup: {result.backup_path}")
            print("Restart the CODEX app server to load the updated code.")
            return 0

        with arguments.restore_backup.open("rb") as source:
            safety_backup = restore_archive(data_dir, source)
        print(f"Data restored. Safety backup created at {safety_backup}")
        print("Restart the CODEX app server to load the restored data.")
        return 0
    except (BackupError, OSError, UpdateError) as error:
        print(f"Update operation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
