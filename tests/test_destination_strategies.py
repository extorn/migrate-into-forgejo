import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fg_migration.adapters.destination_forgejo import ForgejoDestination
from fg_migration.adapters.forgejo_types import (
    ForgejoPermission,
    ForgejoRepositoryRole,
    ForgejoRolePermissionDefinition,
    ForgejoTeamDefinition,
)
from fg_migration.core.canonical_types import (
    CanonicalOrganization,
    CanonicalRepo,
    CanonicalRepoMembership,
    CanonicalRepoMemberships,
    CanonicalRepoOwner,
)
from fg_migration.strategies.existing_forgejo_preserving_strategy import (
    ExistingForgejoPreservingStrategy,
)
from fg_migration.strategies.flattened_hierarchy_strategy import (
    FlattenedHierarchyStrategy,
)
from fg_migration.core.canonical_types import HierarchyNode


class ForgejoDestinationOperationTests(unittest.TestCase):
    def make_destination(self):
        destination = object.__new__(ForgejoDestination)
        destination.fg_api = SimpleNamespace()
        return destination

    def test_set_user_avatar_uses_sudo_and_base64(self):
        destination = self.make_destination()
        destination.fg_api.user = SimpleNamespace(
            update_avatar=Mock()
        )

        result = destination.forgejo_set_user_avatar(
            "alice",
            b"\x89PNG",
        )

        self.assertTrue(result)
        kwargs = destination.fg_api.user.update_avatar.call_args.kwargs
        self.assertIn("Sudo", kwargs["request_options"]["additional_headers"])
        self.assertEqual(kwargs["image"], "iVBORw==")

    def test_delete_user_avatar_uses_sudo(self):
        destination = self.make_destination()
        destination.fg_api.user = SimpleNamespace(
            delete_avatar=Mock()
        )

        result = destination.forgejo_delete_user_avatar("alice")

        self.assertTrue(result)
        kwargs = destination.fg_api.user.delete_avatar.call_args.kwargs
        self.assertIn("Sudo", kwargs["request_options"]["additional_headers"])

    def test_archive_is_skipped_when_already_archived(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(
                return_value=SimpleNamespace(archived=True)
            ),
            repo_edit=Mock(),
        )
        owner = CanonicalRepoOwner(username="group", id=1)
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

        result = destination.forgejo_archive_repo(owner, repo)

        self.assertTrue(result)
        destination.fg_api.repository.repo_edit.assert_not_called()

    def test_add_public_key_calls_admin_api(self):
        destination = self.make_destination()
        destination.fg_api.admin = SimpleNamespace(
            create_public_key=Mock(
                return_value=SimpleNamespace(key="ssh-key")
            )
        )

        result = destination.forgejo_add_user_key(
            "alice",
            "laptop",
            "ssh-key",
        )

        self.assertEqual(result.key, "ssh-key")
        destination.fg_api.admin.create_public_key.assert_called_once_with(
            username="alice",
            key="ssh-key",
            read_only=True,
            title="laptop",
        )

    def test_force_password_change_calls_admin_edit(self):
        destination = self.make_destination()
        destination.fg_api.admin = SimpleNamespace(
            edit_user=Mock()
        )
        user = SimpleNamespace(
            username="alice",
            source_system="GitLab",
            get_safe_username=lambda: "alice",
        )

        destination.forgejo_force_password_change(user)

        destination.fg_api.admin.edit_user.assert_called_once_with(
            username="alice",
            must_change_password=True,
        )


class PreservingStrategyTests(unittest.TestCase):
    def test_team_sequence_finds_first_available_name(self):
        strategy = object.__new__(ExistingForgejoPreservingStrategy)

        latest, available = strategy._get_migrated_team_sequence(
            "developers",
            {"developers_migrated"},
        )

        self.assertEqual(latest, "developers_migrated")
        self.assertEqual(available, "developers_migrated_1")

    def test_load_usernames_is_cached(self):
        strategy = object.__new__(ExistingForgejoPreservingStrategy)
        strategy._team_members_cache = {}
        strategy.migration_dest = SimpleNamespace(
            iter_forgejo_team_members=Mock(
                return_value=[
                    SimpleNamespace(login="alice"),
                    SimpleNamespace(login=None),
                ]
            )
        )
        team = SimpleNamespace(id=7, name="developers")

        first = strategy._load_usernames(team)
        second = strategy._load_usernames(team)

        self.assertEqual(first, {"alice"})
        self.assertEqual(second, {"alice"})
        strategy.migration_dest.iter_forgejo_team_members.assert_called_once()


class FlattenedHierarchyStrategyTests(unittest.TestCase):
    def test_repository_access_maps_hierarchy_and_access_levels_to_teams(self):
        strategy = object.__new__(FlattenedHierarchyStrategy)
        repository = CanonicalRepo(
            is_individual=False,
            username="project",
            name="Project",
            description="",
            owner_name="engineering",
            clone_url="",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="100",
        )
        organization = SimpleNamespace(username="engineering", name="engineering")
        existing_team = SimpleNamespace(
            id=1,
            name="developers-engineering-sub-backend",
        )

        def make_team_definition(name, role, permission):
            return ForgejoTeamDefinition(
                name=name,
                description="",
                permissions=ForgejoRolePermissionDefinition(
                    role=ForgejoRepositoryRole(role),
                    permission=permission,
                ),
                allow_empty=False,
            )

        definitions = {
            "30": make_team_definition(
                "developers",
                "DEVELOPER",
                ForgejoPermission.WRITE,
            ),
            "40": make_team_definition(
                "maintainers",
                "MAINTAINER",
                ForgejoPermission.ADMIN,
            ),
        }
        source = SimpleNamespace()
        destination = SimpleNamespace(
            get_forgejo_organization_owner_of_repository=Mock(
                return_value=organization
            ),
            iter_forgejo_teams_in_repository=Mock(
                return_value=[existing_team]
            ),
            forgejo_add_team_to_repository=Mock(return_value=True),
        )
        strategy.migration_dest = destination
        strategy.migration_config = SimpleNamespace(
            IS_FUZZY_TEAMS_ALLOWED=False
        )
        strategy._get_forgejo_team_definition = Mock(
            side_effect=lambda migration_source, source_access_level, fuzzy:
                definitions[source_access_level]
        )
        strategy._safely_add_new_team = Mock(
            side_effect=lambda organization, team_definition:
                SimpleNamespace(id=2, name=team_definition.name)
        )
        strategy.import_team_users_from_usernames = Mock()
        subgroup_hierarchy = [
            HierarchyNode(name="engineering"),
            HierarchyNode(
                name="backend",
                relation=HierarchyNode.RelationEnum.SUB,
            ),
        ]
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repository,
                    hierarchy=subgroup_hierarchy,
                    access_level="30",
                ),
                CanonicalRepoMembership(
                    username="bob",
                    repository=repository,
                    hierarchy=subgroup_hierarchy,
                    access_level="30",
                ),
                CanonicalRepoMembership(
                    username="carol",
                    repository=repository,
                    hierarchy=subgroup_hierarchy,
                    access_level="40",
                ),
                CanonicalRepoMembership(
                    username="dave",
                    repository=repository,
                    hierarchy=None,
                    access_level="30",
                ),
            ],
        )
        hierarchy_map = {}

        owner_team = strategy._build_teams_linked_to_repository(
            migration_source=source,
            hierachical_map=hierarchy_map,
            source_repo=repository,
            repo_accessors=memberships,
        )

        self.assertIsNone(owner_team)
        self.assertEqual(
            [
                call.kwargs["team_definition"].name
                for call in strategy._safely_add_new_team.call_args_list
            ],
            [
                "maintainers-engineering-sub-backend",
                "developers-direct",
            ],
        )
        self.assertEqual(
            [
                call.kwargs["team_name"]
                for call in destination.forgejo_add_team_to_repository.call_args_list
            ],
            [
                "maintainers-engineering-sub-backend",
                "developers-direct",
            ],
        )
        imported_users = strategy.import_team_users_from_usernames.call_args_list
        self.assertEqual(len(imported_users), 4)
        self.assertIs(imported_users[0].kwargs["dest_team"], existing_team)
        self.assertIs(imported_users[1].kwargs["dest_team"], existing_team)
        self.assertEqual(imported_users[0].kwargs["usernames"], {"alice"})
        self.assertEqual(imported_users[1].kwargs["usernames"], {"bob"})
        self.assertTrue(imported_users[2].kwargs["is_new_team"])
        self.assertTrue(imported_users[3].kwargs["is_new_team"])

    def test_hierarchy_suffix_for_descendant_and_subgroups(self):
        strategy = object.__new__(FlattenedHierarchyStrategy)
        hierarchy = [
            HierarchyNode(name="root"),
            HierarchyNode(
                name="child",
                relation=HierarchyNode.RelationEnum.DESCENDANT,
            ),
            HierarchyNode(
                name="sub",
                relation=HierarchyNode.RelationEnum.SUB,
            ),
        ]

        suffix = strategy._hierarchy_to_team_suffix(hierarchy)

        self.assertEqual(suffix, "root-desc-child-sub-sub")

    def test_hierarchy_suffix_for_direct_membership(self):
        strategy = object.__new__(FlattenedHierarchyStrategy)

        self.assertEqual(
            strategy._hierarchy_to_team_suffix(None),
            "direct",
        )


if __name__ == "__main__":
    unittest.main()
