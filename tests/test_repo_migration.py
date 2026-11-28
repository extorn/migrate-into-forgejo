import configparser
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from requests import RequestException

from fg_migration.adapters.destination_forgejo import (
    ForgejoDestination,
    RepoMigrationStillRunning,
)
from fg_migration.core.config_types import ForgejoConfig
from fg_migration.core.canonical_types import CanonicalRepo, CanonicalRepoOwner
from fg_migration.services.migrator import Migrator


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

    def test_repository_migration_sends_source_and_target_details(self):
        destination = object.__new__(ForgejoDestination)
        destination.forgejo_config = SimpleNamespace(REPO_MIGRATE_TIMEOUT=900)
        migrated_repo = SimpleNamespace(name="repo")
        repo_migrate = Mock(return_value=migrated_repo)
        destination.fg_api = SimpleNamespace(
            repository=SimpleNamespace(repo_migrate=repo_migrate)
        )
        source_repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="source description",
            owner_name="group",
            clone_url="https://github.example/group/repo.git",
            is_private=True,
            auth_password="password",
            auth_username="git",
            auth_token="token",
            source_system="GitHub",
            source_id="1",
        )
        owner = CanonicalRepoOwner(username="forgejo-group", id=42)

        result = destination.repo_migrate(
            source_repo=source_repo,
            forgejo_owner=owner,
            issues=False,
            mirror=False,
            service="github",
        )

        self.assertIs(result, migrated_repo)
        kwargs = repo_migrate.call_args.kwargs
        self.assertEqual(kwargs["clone_addr"], source_repo.clone_url)
        self.assertEqual(kwargs["repo_name"], "repo")
        self.assertEqual(kwargs["auth_username"], "git")
        self.assertEqual(kwargs["auth_password"], "password")
        self.assertEqual(kwargs["auth_token"], "token")
        self.assertEqual(kwargs["description"], "source description")
        self.assertTrue(kwargs["private"])
        self.assertFalse(kwargs["issues"])
        self.assertFalse(kwargs["mirror"])
        self.assertEqual(kwargs["repo_owner"], "forgejo-group")
        self.assertEqual(kwargs["uid"], 42)
        self.assertEqual(kwargs["service"], "github")
        self.assertEqual(
            kwargs["request_options"]["timeout_in_seconds"],
            900,
        )

    def test_repository_migration_api_failure_returns_none(self):
        destination = object.__new__(ForgejoDestination)
        destination.forgejo_config = SimpleNamespace(REPO_MIGRATE_TIMEOUT=900)
        destination.fg_api = SimpleNamespace(
            repository=SimpleNamespace(
                repo_migrate=Mock(side_effect=RequestException("unavailable"))
            )
        )
        source_repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="https://gitlab.example/group/repo.git",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
        )

        with patch(
            "fg_migration.adapters.destination_forgejo.fg_print.error"
        ) as error:
            result = destination.repo_migrate(
                source_repo=source_repo,
                forgejo_owner=CanonicalRepoOwner(username="group", id=42),
            )

        self.assertIsNone(result)
        error.assert_called_once()

    def test_migrator_passes_source_specific_service(self):
        migrator = object.__new__(Migrator)
        owner = CanonicalRepoOwner(username="group", id=1)
        source_repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="https://github.example/group/repo.git",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token="token",
            source_system="GitHub",
            source_id="1",
            source_type="Repository",
        )
        migrator.migration_source = SimpleNamespace(
            migration_service=Mock(return_value="github")
        )
        migrator.migration_dest = SimpleNamespace(
            resolve_forgejo_repo_owner=Mock(return_value=owner),
            forgejo_repo_exists=Mock(return_value=False),
            repo_migrate=Mock(
                return_value=SimpleNamespace(
                    clone_url="https://forgejo/group/repo.git"
                )
            ),
        )

        result = migrator._run_inbuilt_repo_import(source_repo)

        self.assertTrue(result)
        migrator.migration_dest.repo_migrate.assert_called_once()
        kwargs = migrator.migration_dest.repo_migrate.call_args.kwargs
        self.assertEqual(kwargs["service"], "github")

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
