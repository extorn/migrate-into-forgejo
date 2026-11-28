import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pyforgejo.core.api_error import ApiError

import purge_forgejo
import migrate
import create_push_mirrors
from fg_migration.core.canonical_types import (
    CanonicalOrganization,
    CanonicalOrganizations,
    CanonicalRepo,
)
from fg_migration.core.json_cache import (
    JsonCache,
    dataclass_from_dict,
)
from fg_migration.services.attachment_migrator import (
    AttachmentItem,
    AttachmentMigrator,
)
from fg_migration.services.fg_purger import ForgejoPurger
from fg_migration.adapters.source_gitlab import GitLabMigrationSource


class AttachmentBehaviorTests(unittest.TestCase):
    def make_migrator(self):
        migrator = object.__new__(AttachmentMigrator)
        migrator.done_cache = None
        migrator.link_pattern = GitLabMigrationSource.upload_link_pattern(
            object.__new__(GitLabMigrationSource)
        )
        migrator.migration_source = SimpleNamespace(
            download_upload=Mock(return_value=b"file-data")
        )
        migrator.fg_api = SimpleNamespace(
            issue=SimpleNamespace(
                create_issue_attachment=Mock(
                    return_value=SimpleNamespace(
                        browser_download_url="https://forgejo/attachment"
                    )
                ),
                edit_issue=Mock(),
            )
        )
        return migrator

    def test_cached_download_is_reused_without_source_request(self):
        migrator = self.make_migrator()
        migrator.done_cache = SimpleNamespace(
            get=Mock(return_value=b"cached-file"),
            put=Mock(),
        )
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
        )
        item = AttachmentItem(
            kind="issue",
            forgejo_id=12,
            label="issue #12",
            body="/uploads/0123456789abcdef0123456789abcdef/file.bin",
            updated_at=None,
            existing_assets={},
        )

        result = migrator._migrate_item(
            repo,
            "group",
            "repo",
            item,
        )

        self.assertTrue(result)
        migrator.migration_source.download_upload.assert_not_called()
        migrator.done_cache.put.assert_not_called()

    def test_archived_repo_is_not_changed_when_no_links_exist(self):
        migrator = object.__new__(AttachmentMigrator)
        owner = SimpleNamespace(username="group")
        migrator.migration_dest = SimpleNamespace(
            resolve_forgejo_repo_owner=Mock(return_value=owner)
        )
        migrator.fg_api = SimpleNamespace(
            repository=SimpleNamespace(
                repo_get=Mock(
                    return_value=SimpleNamespace(archived=True)
                ),
                repo_edit=Mock(),
            )
        )
        migrator._iter_items = Mock(return_value=iter([]))
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
        )

        result = migrator._migrate_repo(repo)

        self.assertTrue(result)
        migrator.fg_api.repository.repo_edit.assert_not_called()

    def test_issue_attachment_is_uploaded_and_link_is_rewritten(self):
        migrator = self.make_migrator()
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
        )
        item = AttachmentItem(
            kind="issue",
            forgejo_id=12,
            label="issue #12",
            body=(
                "![image](/uploads/"
                "0123456789abcdef0123456789abcdef/image.png)"
            ),
            updated_at=None,
            existing_assets={},
        )

        result = migrator._migrate_item(
            repo,
            "group",
            "repo",
            item,
        )

        self.assertTrue(result)
        migrator.fg_api.issue.create_issue_attachment.assert_called_once()
        migrator.fg_api.issue.edit_issue.assert_called_once()
        edit_kwargs = migrator.fg_api.issue.edit_issue.call_args.kwargs
        self.assertIn(
            "https://forgejo/attachment",
            edit_kwargs["body"],
        )

    def test_existing_attachment_is_reused_without_download(self):
        migrator = self.make_migrator()
        migrator.migration_source.download_upload = Mock(
            return_value=None
        )
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="1",
        )
        item = AttachmentItem(
            kind="issue",
            forgejo_id=12,
            label="issue #12",
            body="/uploads/0123456789abcdef0123456789abcdef/image.png",
            updated_at=None,
            existing_assets={
                "0123456789ab-image.png":
                    "https://forgejo/existing",
            },
        )
        item.existing_assets = {
            "0123456789ab-image.png":
                "https://forgejo/existing",
        }

        result = migrator._migrate_item(
            repo,
            "group",
            "repo",
            item,
        )

        self.assertTrue(result)
        migrator.migration_source.download_upload.assert_not_called()

    def test_zip_fallback_is_used_for_rejected_file(self):
        migrator = object.__new__(AttachmentMigrator)
        migrator._create_attachment = Mock(
            side_effect=[
                ApiError(status_code=415, body={"message": "unsupported"}),
                "https://forgejo/file.zip",
            ]
        )
        item = AttachmentItem(
            kind="issue",
            forgejo_id=12,
            label="issue #12",
            body="",
            updated_at=None,
            existing_assets={},
        )

        result = migrator._upload(
            "group",
            "repo",
            item,
            "0123456789ab-file.eps",
            b"eps-data",
        )

        self.assertEqual(result, "https://forgejo/file.zip")
        self.assertEqual(migrator._create_attachment.call_count, 2)


class CacheDeserializationTests(unittest.TestCase):
    def test_cached_dataclass_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test")
            organizations = CanonicalOrganizations(
                source_type="Groups",
                members=[
                    CanonicalOrganization(
                        source_system="GitLab",
                        source_type="Group",
                        username="group",
                        full_name="Group",
                        description="",
                    )
                ],
            )

            cache.put("organizations", organizations)
            value = cache.get("organizations")
            restored = dataclass_from_dict(
                value,
                CanonicalOrganizations,
            )

            self.assertIsInstance(restored, CanonicalOrganizations)
            self.assertEqual(restored.members[0].username, "group")

    def test_expired_cache_is_not_returned(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test", max_age_hours=1)
            with patch(
                "fg_migration.core.json_cache.time.time",
                return_value=100,
            ):
                cache.put("users", ["alice"])

            with patch(
                "fg_migration.core.json_cache.time.time",
                return_value=3701,
            ):
                value = cache.get("users")

            self.assertIsNone(value)

    def test_corrupt_cache_is_not_returned(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test")
            path = cache.path("broken")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")

            self.assertIsNone(cache.get("broken"))

    def test_wrong_identity_is_not_returned(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "source-one")
            cache.put("projects", [{"id": 1}])
            other = JsonCache(directory, "source-two")

            self.assertIsNone(other.get("projects"))


class PurgeAndCliTests(unittest.TestCase):
    def test_purger_deletes_org_repositories(self):
        org = SimpleNamespace(username="group")
        repo = SimpleNamespace(name="repo")
        api = SimpleNamespace(
            organization=SimpleNamespace(
                org_get_all=Mock(side_effect=[[org], []]),
                org_list_repos=Mock(side_effect=[[repo], []]),
            ),
            repository=SimpleNamespace(
                repo_delete=Mock(),
            ),
        )
        purger = ForgejoPurger(api, SimpleNamespace())

        purger.del_orgs_repos()

        api.repository.repo_delete.assert_called_once_with(
            owner="group",
            repo="repo",
        )

    def test_purger_deletes_users(self):
        user = SimpleNamespace(login="alice")
        api = SimpleNamespace(
            admin=SimpleNamespace(
                search_users=Mock(side_effect=[[user], []]),
                delete_user=Mock(),
            )
        )
        purger = ForgejoPurger(api, SimpleNamespace())

        purger.del_users(purge=True)

        api.admin.delete_user.assert_called_once_with(
            username="alice",
            purge=True,
        )

    def test_purger_skips_repositories_not_owned_by_current_user(self):
        user = SimpleNamespace(id=1, login="alice")
        owned_repo = SimpleNamespace(
            name="owned",
            owner=SimpleNamespace(id=1),
        )
        other_repo = SimpleNamespace(
            name="other",
            owner=SimpleNamespace(id=2),
        )
        api = SimpleNamespace(
            user=SimpleNamespace(
                current_list_repos=Mock(side_effect=[[other_repo, owned_repo], []]),
                get_current=Mock(return_value=user),
            ),
            repository=SimpleNamespace(repo_delete=Mock()),
        )
        purger = ForgejoPurger(api, SimpleNamespace())

        purger.del_current_user_repos()

        api.repository.repo_delete.assert_called_once_with(
            org_name="alice",
            repo_name="owned",
        )

    def test_migrate_cli_without_config_returns_one(self):
        with patch("migrate.docopt", return_value={}), patch(
            "migrate.os.path.exists",
            return_value=False,
        ):
            self.assertEqual(migrate.main(), 1)

    def test_purge_cli_without_config_returns_one(self):
        with patch("purge_forgejo.docopt", return_value={}), patch(
            "purge_forgejo.os.path.exists",
            return_value=False,
        ):
            self.assertEqual(purge_forgejo.main(), 1)

    def test_migrate_help_does_not_require_config(self):
        with patch("migrate.docopt", side_effect=SystemExit(0)), patch(
            "migrate.os.path.exists",
            return_value=False,
        ) as path_exists:
            with self.assertRaises(SystemExit) as error:
                migrate.main()

        self.assertEqual(error.exception.code, 0)
        path_exists.assert_not_called()

    def test_purge_help_does_not_require_config(self):
        with patch("purge_forgejo.docopt", side_effect=SystemExit(0)), patch(
            "purge_forgejo.os.path.exists",
            return_value=False,
        ) as path_exists:
            with self.assertRaises(SystemExit) as error:
                purge_forgejo.main()

        self.assertEqual(error.exception.code, 0)
        path_exists.assert_not_called()

    def test_push_mirror_help_does_not_require_config(self):
        with patch("create_push_mirrors.docopt", side_effect=SystemExit(0)), patch(
            "create_push_mirrors.os.path.exists",
            return_value=False,
        ) as path_exists:
            with self.assertRaises(SystemExit) as error:
                create_push_mirrors.main()

        self.assertEqual(error.exception.code, 0)
        path_exists.assert_not_called()

if __name__ == "__main__":
    unittest.main()
