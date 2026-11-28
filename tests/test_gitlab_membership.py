import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.core.canonical_types import (
    CanonicalRepo,
    CanonicalRepoMembership,
    HierarchyNode,
)


class GitLabMembershipTests(unittest.TestCase):
    @staticmethod
    def make_repository(is_individual=False):
        return CanonicalRepo(
            is_individual=is_individual,
            username="project",
            name="Project",
            description="",
            owner_name="engineering",
            clone_url="https://gitlab.example/engineering/project.git",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="100",
        )

    def test_migration_service_is_gitlab(self):
        source = object.__new__(GitLabMigrationSource)

        self.assertEqual(source.migration_service(), "gitlab")

    def test_group_repository_accessors_include_hierarchy_and_prefer_direct_access(self):
        source = object.__new__(GitLabMigrationSource)
        repository = self.make_repository()
        project = SimpleNamespace(path="project", name="Project")
        groups = {
            1: SimpleNamespace(
                get_id=lambda: 1, path="engineering", name="Engineering"
            ),
            2: SimpleNamespace(
                get_id=lambda: 2, path="analytics", name="Analytics"
            ),
            3: SimpleNamespace(
                get_id=lambda: 3, path="platform", name="Platform"
            ),
        }
        source.source_system = "GitLab"
        source.gitlab_config = SimpleNamespace(
            MAX_DESCENDANT_GROUP_DEPTH=20,
            MAX_SUB_GROUP_DEPTH=20,
        )
        source.gitlab_migration_config = SimpleNamespace(
            IGNORE_GITLAB_SYSTEM_USERS=True
        )
        source.gitlab_api = SimpleNamespace(
            projects=SimpleNamespace(get=Mock(return_value=project)),
            groups=SimpleNamespace(
                get=Mock(side_effect=lambda group_id: groups[group_id])
            ),
        )
        source._iter_all_groups_of_project = Mock(
            return_value=[groups[1]]
        )
        source._iter_all_members_of_group = Mock(
            side_effect=lambda group: {
                1: [
                    SimpleNamespace(username="alice", access_level=30),
                    SimpleNamespace(username="ghost", access_level=50),
                ],
                2: [SimpleNamespace(username="bob", access_level=20)],
                3: [SimpleNamespace(username="carol", access_level=40)],
            }[group.get_id()]
        )
        source._iter_all_descendant_groups_of_group = Mock(
            side_effect=lambda group: [groups[2]]
            if group.get_id() == 1
            else []
        )
        source._iter_all_sub_groups_of_group = Mock(
            side_effect=lambda group: [groups[3]]
            if group.get_id() == 1
            else []
        )
        source._iter_all_members_of_project = Mock(return_value=[
            SimpleNamespace(username="alice", access_level=40),
            SimpleNamespace(username="dave", access_level=20),
            SimpleNamespace(username="ghost", access_level=60),
        ])
        source._is_ignore_gitlab_user = Mock(
            side_effect=lambda username: username == "ghost"
        )

        accessors = source._list_repository_accessors_uncached(repository)

        self.assertEqual(
            [member.username for member in accessors.members],
            ["alice", "bob", "carol", "dave"],
        )
        by_username = {member.username: member for member in accessors.members}
        self.assertEqual(by_username["alice"].access_level, 40)
        self.assertIsNone(by_username["alice"].hierarchy)
        self.assertEqual(
            by_username["bob"].hierarchy,
            [
                HierarchyNode(name="engineering"),
                HierarchyNode(
                    name="analytics",
                    relation=HierarchyNode.RelationEnum.DESCENDANT,
                ),
            ],
        )
        self.assertEqual(
            by_username["carol"].hierarchy,
            [
                HierarchyNode(name="engineering"),
                HierarchyNode(
                    name="platform",
                    relation=HierarchyNode.RelationEnum.SUB,
                ),
            ],
        )
        self.assertIsNone(by_username["dave"].hierarchy)

    def test_individual_repository_does_not_load_inherited_accessors(self):
        source = object.__new__(GitLabMigrationSource)
        repository = self.make_repository(is_individual=True)
        project = SimpleNamespace(path="project", name="Project")
        direct_member = CanonicalRepoMembership(
            username="alice",
            repository=repository,
            hierarchy=None,
            access_level="30",
        )
        source.source_system = "GitLab"
        source.gitlab_api = SimpleNamespace(
            projects=SimpleNamespace(get=Mock(return_value=project))
        )
        source._list_repository_accessors_inherited = Mock()
        source._list_repository_accessors_direct = Mock(
            return_value=[direct_member]
        )

        accessors = source._list_repository_accessors_uncached(repository)

        self.assertEqual(accessors.members, [direct_member])
        source._list_repository_accessors_inherited.assert_not_called()
        source._list_repository_accessors_direct.assert_called_once_with(
            project=project,
            repository=repository,
        )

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
