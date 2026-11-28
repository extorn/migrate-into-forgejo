import unittest
from types import SimpleNamespace

from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.core.canonical_types import CanonicalRepoMembership, HierarchyNode


class GitLabMembershipTests(unittest.TestCase):
    def test_migration_service_is_gitlab(self):
        source = object.__new__(GitLabMigrationSource)

        self.assertEqual(source.migration_service(), "gitlab")

    def test_non_admin_project_listing_requests_membership_only(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=50)
        calls = {}

        def list_projects(*, page, per_page, membership):
            calls.update(page=page, per_page=per_page, membership=membership)
            return [{"id": 1}]

        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=False),
            projects=SimpleNamespace(list=list_projects),
        )

        items = list(source._iter_all_projects())

        self.assertEqual(items, [{"id": 1}])
        self.assertTrue(calls["membership"])

    def test_admin_project_listing_requests_all_projects(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=50)
        calls = {}

        def list_projects(*, page, per_page, membership):
            calls.update(membership=membership)
            return [{"id": 1}]

        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=True),
            projects=SimpleNamespace(list=list_projects),
        )

        items = list(source._iter_all_projects())

        self.assertEqual(items, [{"id": 1}])
        self.assertFalse(calls["membership"])

    def test_repository_memberships_keep_highest_access_level(self):
        inherited = CanonicalRepoMembership(
            username="alice",
            repository=None,
            hierarchy=[HierarchyNode(name="parent")],
            access_level="30",
        )
        direct = CanonicalRepoMembership(
            username="alice",
            repository=None,
            hierarchy=None,
            access_level="40",
        )

        result = GitLabMigrationSource._deduplicate_repository_accessors(
            [inherited, direct]
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].access_level, "40")
        self.assertIsNone(result[0].hierarchy)


if __name__ == "__main__":
    unittest.main()
