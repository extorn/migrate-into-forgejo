import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fg_migration.adapters.gitlab_types import IterativeFetchError
from fg_migration.adapters.forgejo_types import ForgejoRepositoryRole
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

    def test_group_traversal_stops_beyond_configured_depth(self):
        source = object.__new__(GitLabMigrationSource)
        repository = self.make_repository()
        group = SimpleNamespace(get_id=lambda: 1, name="Engineering")
        source.gitlab_config = SimpleNamespace(
            MAX_DESCENDANT_GROUP_DEPTH=1,
            MAX_SUB_GROUP_DEPTH=1,
        )
        source.gitlab_api = SimpleNamespace(
            groups=SimpleNamespace(get=Mock(return_value=group))
        )
        source._iter_all_members_of_group = Mock(return_value=[])
        source._iter_all_descendant_groups_of_group = Mock(return_value=[])
        source._iter_all_sub_groups_of_group = Mock(return_value=[])

        source._process_group(
            repository=repository,
            group=group,
            hierarchy=[HierarchyNode(name="engineering")],
        )

        source._iter_all_descendant_groups_of_group.assert_called_once()
        source._iter_all_sub_groups_of_group.assert_called_once()

        source._iter_all_descendant_groups_of_group.reset_mock()
        source._iter_all_sub_groups_of_group.reset_mock()
        source._process_group(
            repository=repository,
            group=group,
            hierarchy=[
                HierarchyNode(name="engineering"),
                HierarchyNode(name="platform"),
            ],
        )

        source._iter_all_descendant_groups_of_group.assert_not_called()
        source._iter_all_sub_groups_of_group.assert_not_called()

    def test_direct_accessors_preserve_members_before_page_failure(self):
        source = object.__new__(GitLabMigrationSource)
        repository = self.make_repository()
        project = SimpleNamespace(path="project")

        def partial_members():
            yield SimpleNamespace(username="alice", access_level=30)
            raise IterativeFetchError("later member page failed")

        source._iter_all_members_of_project = Mock(
            return_value=partial_members()
        )
        source._is_ignore_gitlab_user = Mock(return_value=False)

        members = source._list_repository_accessors_direct(
            project=project,
            repository=repository,
        )

        self.assertEqual(len(members), 1)
        self.assertEqual(members[0].username, "alice")
        self.assertEqual(members[0].access_level, 30)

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

    def test_group_iterators_use_their_paginated_gitlab_endpoints(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        group_list = Mock()
        project_group_list = Mock()
        subgroup_list = Mock()
        descendant_group_list = Mock()
        source.gitlab_api = SimpleNamespace(
            groups=SimpleNamespace(list=group_list)
        )
        project = SimpleNamespace(
            groups=SimpleNamespace(list=project_group_list)
        )
        group = SimpleNamespace(
            subgroups=SimpleNamespace(list=subgroup_list),
            descendant_groups=SimpleNamespace(list=descendant_group_list),
        )

        iterators = [
            (lambda: source._iter_all_groups(), group_list),
            (
                lambda: source._iter_all_groups_of_project(project),
                project_group_list,
            ),
            (
                lambda: source._iter_all_sub_groups_of_group(group),
                subgroup_list,
            ),
            (
                lambda: source._iter_all_descendant_groups_of_group(group),
                descendant_group_list,
            ),
        ]
        expected_calls = [
            unittest.mock.call(page=1, per_page=2),
            unittest.mock.call(page=2, per_page=2),
        ]

        for iterator_factory, list_method in iterators:
            with self.subTest(list_method=list_method):
                first_page = [object(), object()]
                second_page = [object()]
                list_method.side_effect = [first_page, second_page]

                self.assertEqual(
                    list(iterator_factory()),
                    first_page + second_page,
                )
                self.assertEqual(list_method.call_args_list, expected_calls)
                list_method.reset_mock()

    def test_member_iterators_use_paginated_membership_endpoints(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        source.gitlab_api = SimpleNamespace()
        group_member_list = Mock()
        project_member_list = Mock()
        group = SimpleNamespace(
            members_all=SimpleNamespace(list=group_member_list)
        )
        project = SimpleNamespace(
            members_all=SimpleNamespace(list=project_member_list)
        )
        expected_calls = [
            unittest.mock.call(page=1, per_page=2),
            unittest.mock.call(page=2, per_page=2),
        ]

        iterators = [
            (
                lambda: source._iter_all_members_of_group(group),
                group_member_list,
            ),
            (
                lambda: source._iter_all_members_of_project(project),
                project_member_list,
            ),
        ]

        for iterator_factory, list_method in iterators:
            with self.subTest(list_method=list_method):
                first_page = [object(), object()]
                second_page = [object()]
                list_method.side_effect = [first_page, second_page]

                self.assertEqual(
                    list(iterator_factory()),
                    first_page + second_page,
                )
                self.assertEqual(list_method.call_args_list, expected_calls)
                list_method.reset_mock()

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

    def test_repository_role_returns_known_role_and_caches_custom_level(self):
        source = object.__new__(GitLabMigrationSource)
        known_role = ForgejoRepositoryRole(id="write")
        source.source_system = "GitLab"
        source.access_level_role_map = {30: known_role}

        self.assertIs(source.get_repository_role("30"), known_role)

        custom_role = source.get_repository_role("35")

        self.assertEqual(custom_role, ForgejoRepositoryRole(
            id="GitLab_Role_35",
            is_custom=True,
        ))
        self.assertIs(source.get_repository_role("35"), custom_role)
        self.assertIs(source.access_level_role_map[35], custom_role)

    def test_nearest_repository_role_obeys_upgrade_and_downgrade_options(self):
        source = object.__new__(GitLabMigrationSource)
        lower_role = ForgejoRepositoryRole(id="read")
        middle_role = ForgejoRepositoryRole(id="write")
        source.access_level_role_map = {
            20: lower_role,
            30: middle_role,
        }

        self.assertIs(
            source.get_nearest_repository_role(
                "24",
                allow_downgrade=True,
                allow_upgrade=False,
            ),
            lower_role,
        )
        self.assertIs(
            source.get_nearest_repository_role(
                "24",
                allow_downgrade=False,
                allow_upgrade=True,
            ),
            middle_role,
        )
        self.assertIsNone(
            source.get_nearest_repository_role(
                "10",
                allow_downgrade=True,
                allow_upgrade=False,
            )
        )


if __name__ == "__main__":
    unittest.main()
