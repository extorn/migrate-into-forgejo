import configparser
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import httpx

from fg_migration.adapters.destination_forgejo import (
    ForgejoDestination,
    RepoMigrationStillRunning,
)
from fg_migration.core.config_types import ForgejoConfig
from fg_migration.core.canonical_types import CanonicalRepo, CanonicalRepoOwner


class RepoMigrationTests(unittest.TestCase):
    def test_migrate_timeout_defaults_to_one_hour(self):
        config = configparser.RawConfigParser()
        config.add_section("forgejo")
        config.set("forgejo", "forgejo_url", "https://forgejo.example.com")
        config.set("forgejo", "forgejo_token", "test")

        forgejo = ForgejoConfig.from_config(config)

        self.assertEqual(forgejo.REPO_MIGRATE_TIMEOUT, 3600)

    def test_migration_timeout_is_marked_as_background(self):
        destination = object.__new__(ForgejoDestination)
        destination.forgejo_config = SimpleNamespace(REPO_MIGRATE_TIMEOUT=3600)
        migrate = Mock(side_effect=httpx.TimeoutException("timed out"))
        destination.fg_api = SimpleNamespace(
            repository=SimpleNamespace(repo_migrate=migrate)
        )
        source_repo = SimpleNamespace(
            source_system="GitLab",
            source_type="Project",
            username="repo",
            clone_url="https://gitlab.example.com/group/repo.git",
            auth_password=None,
            auth_token="token",
            auth_username=None,
            description="",
            is_private=False,
            get_safe_username=lambda: "repo",
            get_safe_owner_name=lambda: "group",
        )
        owner = SimpleNamespace(username="group", id=1)

        with self.assertRaises(RepoMigrationStillRunning):
            destination.repo_migrate(
                source_repo=source_repo,
                forgejo_owner=owner,
            )

        kwargs = migrate.call_args.kwargs
        self.assertEqual(
            kwargs["request_options"]["timeout_in_seconds"],
            3600,
        )

    def test_archived_source_repository_is_archived_in_forgejo(self):
        destination = object.__new__(ForgejoDestination)
        repo_edit = Mock()
        destination.fg_api = SimpleNamespace(
            repository=SimpleNamespace(
                repo_get=Mock(return_value=SimpleNamespace(archived=False)),
                repo_edit=repo_edit,
            )
        )
        source_repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="https://gitlab.example.com/group/repo.git",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
            source_type="Project",
            is_archived=True,
        )
        owner = CanonicalRepoOwner(username="group", id=1)

        self.assertTrue(destination.forgejo_archive_repo(owner, source_repo))
        repo_edit.assert_called_once_with(
            owner="group",
            repo="repo",
            archived=True,
        )


if __name__ == "__main__":
    unittest.main()
