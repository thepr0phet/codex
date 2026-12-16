from contextlib import redirect_stdout
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from codex.update import main as update_main
from codex.services.updates import (
    UpdateCheck,
    UpdateError,
    apply_update,
    check_for_updates,
)
from codex.storage.backup import BackupError


_CURRENT = "a" * 40
_LATEST = "b" * 40


class UpdateServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.repo_dir = Path(self.temporary_directory.name) / "repo"
        self.repo_dir.mkdir()
        (self.repo_dir / ".git").mkdir()

    def test_check_reports_available_fast_forward_and_dirty_tree(self):
        def fake_git(repo_dir, *arguments, **_kwargs):
            output = {
                ("remote", "get-url", "origin"): (
                    "https://github.com/thepr0phet/codex.git"
                ),
                ("branch", "--show-current"): "main",
                ("fetch", "--quiet", "origin", "main"): "",
                ("rev-parse", "HEAD"): _CURRENT,
                ("rev-parse", "refs/remotes/origin/main"): _LATEST,
                ("rev-list", "--left-right", "--count", f"{_CURRENT}...{_LATEST}"): "0 2",
                ("status", "--porcelain", "--untracked-files=all"): " M local.py",
            }
            return output[arguments]

        with patch("codex.services.updates._git", side_effect=fake_git):
            status = check_for_updates(self.repo_dir)

        self.assertEqual(status.current_commit, _CURRENT)
        self.assertEqual(status.latest_commit, _LATEST)
        self.assertTrue(status.update_available)
        self.assertFalse(status.working_tree_clean)

    def test_update_refuses_dirty_tree_before_backup_or_merge(self):
        status = UpdateCheck(_CURRENT, _LATEST, True, False)
        with (
            patch("codex.services.updates.check_for_updates", return_value=status),
            patch("codex.services.updates.create_backup") as create_backup,
            patch("codex.services.updates._git") as run_git,
        ):
            with self.assertRaisesRegex(UpdateError, "Local code changes"):
                apply_update(self.repo_dir, self.repo_dir / "data")

        create_backup.assert_not_called()
        run_git.assert_not_called()

    def test_update_verifies_backup_before_fast_forward(self):
        status = UpdateCheck(_CURRENT, _LATEST, True, True)
        backup_path = self.repo_dir / "data" / "backups" / "verified.zip"
        with (
            patch("codex.services.updates.check_for_updates", return_value=status),
            patch("codex.services.updates.create_backup", return_value=backup_path) as create_backup,
            patch(
                "codex.services.updates._git",
                side_effect=["", _LATEST],
            ) as run_git,
        ):
            result = apply_update(self.repo_dir, self.repo_dir / "data")

        self.assertIsNotNone(result)
        self.assertEqual(result.commit, _LATEST)
        self.assertEqual(result.backup_path, backup_path)
        create_backup.assert_called_once_with(self.repo_dir / "data")
        self.assertEqual(
            run_git.call_args_list,
            [
                call(self.repo_dir.resolve(), "merge", "--ff-only", _LATEST),
                call(self.repo_dir.resolve(), "rev-parse", "HEAD"),
            ],
        )

    def test_update_does_not_merge_if_backup_creation_or_verification_fails(self):
        status = UpdateCheck(_CURRENT, _LATEST, True, True)
        with (
            patch("codex.services.updates.check_for_updates", return_value=status),
            patch(
                "codex.services.updates.create_backup",
                side_effect=BackupError("archive verification failed"),
            ),
            patch("codex.services.updates._git") as run_git,
        ):
            with self.assertRaisesRegex(UpdateError, "was not applied"):
                apply_update(self.repo_dir, self.repo_dir / "data")

        run_git.assert_not_called()


class UpdateCommandTestCase(unittest.TestCase):
    def test_apply_and_restore_report_that_the_app_server_must_restart(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory) / "data"
            backup = Path(temporary_directory) / "backup.zip"
            backup.write_bytes(b"disposable test backup")
            apply_result = SimpleNamespace(
                commit=_LATEST,
                backup_path=backup,
            )

            output = io.StringIO()
            with (
                patch("codex.update.get_data_dir", return_value=data_dir),
                patch("codex.update.apply_update", return_value=apply_result),
                redirect_stdout(output),
            ):
                self.assertEqual(update_main(["--apply"]), 0)
            self.assertIn("Restart the CODEX app server", output.getvalue())

            output = io.StringIO()
            with (
                patch("codex.update.get_data_dir", return_value=data_dir),
                patch("codex.update.restore_archive", return_value=backup),
                redirect_stdout(output),
            ):
                self.assertEqual(
                    update_main(["--restore-backup", str(backup)]),
                    0,
                )
            self.assertIn("Restart the CODEX app server", output.getvalue())


if __name__ == "__main__":
    unittest.main()
