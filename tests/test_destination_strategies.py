import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import requests
from pyforgejo import NotFoundError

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
    CanonicalUser,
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

    def test_create_organization_team_sends_permission_definition(self):
        destination = self.make_destination()
        created_team = SimpleNamespace(id=5, name="developers")
        destination.fg_api.organization = SimpleNamespace(
            org_create_team=Mock(return_value=created_team)
        )
        definition = ForgejoTeamDefinition(
            name="developers",
            description="Project developers",
            permissions=ForgejoRolePermissionDefinition(
                role=ForgejoRepositoryRole("DEVELOPER"),
                can_create_org_repo=True,
                includes_all_repositories=False,
                permission=ForgejoPermission.WRITE,
                units_map={
                    "repo.code": "write",
                    "repo.issues": "read",
                },
            ),
            allow_empty=False,
        )

        result = destination.forgejo_add_organization_team(
            "engineering",
            definition,
        )

        self.assertIs(result, created_team)
        destination.fg_api.organization.org_create_team.assert_called_once_with(
            org="engineering",
            name="developers",
            can_create_org_repo=True,
            description="Project developers",
            includes_all_repositories=False,
            permission=ForgejoPermission.WRITE,
            units=["repo.code", "repo.issues"],
            units_map={
                "repo.code": "write",
                "repo.issues": "read",
            },
        )

    def test_create_organization_team_rejects_owner_permission(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_create_team=Mock()
        )
        definition = ForgejoTeamDefinition(
            name="owners",
            description="",
            permissions=ForgejoRolePermissionDefinition(
                role=ForgejoRepositoryRole("OWNER"),
                permission=ForgejoPermission.OWNER,
            ),
            allow_empty=False,
        )

        result = destination.forgejo_add_organization_team(
            "engineering",
            definition,
        )

        self.assertIsNone(result)
        destination.fg_api.organization.org_create_team.assert_not_called()

    def test_create_organization_team_reports_api_failure(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_create_team=Mock(
                side_effect=requests.RequestException("request failed")
            )
        )
        definition = ForgejoTeamDefinition(
            name="developers",
            description="",
            permissions=ForgejoRolePermissionDefinition(
                role=ForgejoRepositoryRole("DEVELOPER"),
                permission=ForgejoPermission.WRITE,
            ),
            allow_empty=False,
        )

        result = destination.forgejo_add_organization_team(
            "engineering",
            definition,
        )

        self.assertIsNone(result)

    def test_add_team_to_repository_sends_owner_repo_and_team(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_add_team=Mock()
        )

        result = destination.forgejo_add_team_to_repository(
            owner_username="engineering",
            repo_name="project",
            team_name="developers",
        )

        self.assertTrue(result)
        destination.fg_api.repository.repo_add_team.assert_called_once_with(
            owner="engineering",
            repo="project",
            team="developers",
        )

    def test_add_team_to_repository_reports_api_failure(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_add_team=Mock(
                side_effect=requests.RequestException("request failed")
            )
        )

        result = destination.forgejo_add_team_to_repository(
            owner_username="engineering",
            repo_name="project",
            team_name="developers",
        )

        self.assertFalse(result)

    def test_add_user_to_organization_team_uses_team_id_and_username(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_add_team_member=Mock()
        )
        team = SimpleNamespace(id=12, name="developers")

        result = destination.forgejo_add_user_to_organization_team(
            "alice",
            "engineering",
            team,
        )

        self.assertTrue(result)
        destination.fg_api.organization.org_add_team_member.assert_called_once_with(
            12,
            "alice",
        )

    def test_add_user_to_organization_team_reports_api_failure(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_add_team_member=Mock(
                side_effect=requests.RequestException("request failed")
            )
        )
        team = SimpleNamespace(id=12, name="developers")

        result = destination.forgejo_add_user_to_organization_team(
            "alice",
            "engineering",
            team,
        )

        self.assertFalse(result)

    def test_remove_user_from_organization_team_uses_team_id_and_username(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_remove_team_member=Mock()
        )
        team = SimpleNamespace(id=12, name="developers")

        result = destination.forgejo_remove_user_from_organization_team(
            "alice",
            "engineering",
            team,
        )

        self.assertTrue(result)
        destination.fg_api.organization.org_remove_team_member.assert_called_once_with(
            12,
            "alice",
        )

    def test_remove_user_from_organization_team_reports_api_failure(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_remove_team_member=Mock(
                side_effect=requests.RequestException("request failed")
            )
        )
        team = SimpleNamespace(id=12, name="developers")

        result = destination.forgejo_remove_user_from_organization_team(
            "alice",
            "engineering",
            team,
        )

        self.assertFalse(result)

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

    def test_archive_updates_unarchived_repository(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(return_value=SimpleNamespace(archived=False)),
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
        destination.fg_api.repository.repo_edit.assert_called_once_with(
            owner="group",
            repo="repo",
            archived=True,
        )

    def test_archive_returns_false_when_update_fails(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(return_value=SimpleNamespace(archived=False)),
            repo_edit=Mock(
                side_effect=requests.RequestException("request failed")
            ),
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

        self.assertFalse(result)
        destination.fg_api.repository.repo_edit.assert_called_once_with(
            owner="group",
            repo="repo",
            archived=True,
        )

    def test_repo_exists_uses_safe_name_and_owner(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(return_value=SimpleNamespace())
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

        result = destination.forgejo_repo_exists(owner, repo)

        self.assertTrue(result)
        destination.fg_api.repository.repo_get.assert_called_once_with(
            owner="group",
            repo="repo",
        )

    def test_repo_exists_returns_false_when_forgejo_reports_not_found(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(side_effect=NotFoundError("not found"))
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

        result = destination.forgejo_repo_exists(owner, repo)

        self.assertFalse(result)

    def test_repo_exists_returns_false_when_forgejo_request_fails(self):
        destination = self.make_destination()
        destination.fg_api.repository = SimpleNamespace(
            repo_get=Mock(
                side_effect=requests.RequestException("request failed")
            )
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

        result = destination.forgejo_repo_exists(owner, repo)

        self.assertFalse(result)

    def test_get_forgejo_organization_uses_safe_name(self):
        destination = self.make_destination()
        organization = SimpleNamespace(username="engineering", full_name="Engineering")
        destination.fg_api.organization = SimpleNamespace(
            org_get=Mock(return_value=organization)
        )
        source_organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )

        result = destination.get_forgejo_organization(source_organization)

        self.assertIs(result, organization)
        destination.fg_api.organization.org_get.assert_called_once_with(
            org="engineering"
        )

    def test_get_forgejo_organization_returns_none_when_quietly_not_found(self):
        destination = self.make_destination()
        destination.fg_api.organization = SimpleNamespace(
            org_get=Mock(side_effect=NotFoundError("not found"))
        )
        source_organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )

        result = destination.get_forgejo_organization(
            source_organization,
            quiet=True,
        )

        self.assertIsNone(result)

    def test_get_forgejo_repository_owner_returns_matching_organization(self):
        destination = self.make_destination()
        organization = SimpleNamespace(username="group", full_name="Group")
        destination.fg_api.organization = SimpleNamespace(
            org_get=Mock(return_value=organization)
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

        result = destination.get_forgejo_organization_owner_of_repository(repo)

        self.assertIs(result, organization)
        destination.fg_api.organization.org_get.assert_called_once_with("group")

    def test_iter_forgejo_organizations_fetches_all_pages(self):
        destination = self.make_destination()
        destination.forgejo_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        first_page = [SimpleNamespace(username="one"), SimpleNamespace(username="two")]
        second_page = [SimpleNamespace(username="three")]
        destination.fg_api.organization = SimpleNamespace(
            org_get_all=Mock(side_effect=[first_page, second_page])
        )

        organizations = list(destination.iter_forgejo_organizations())

        self.assertEqual(
            [organization.username for organization in organizations],
            ["one", "two", "three"],
        )
        self.assertEqual(
            [
                call.kwargs
                for call in destination.fg_api.organization.org_get_all.call_args_list
            ],
            [{"page": 1, "limit": 2}, {"page": 2, "limit": 2}],
        )

    def test_iter_forgejo_teams_fetches_pages_for_organization(self):
        destination = self.make_destination()
        destination.forgejo_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        teams_on_first_page = [
            SimpleNamespace(name="developers"),
            SimpleNamespace(name="maintainers"),
        ]
        destination.fg_api.organization = SimpleNamespace(
            org_list_teams=Mock(side_effect=[teams_on_first_page, []])
        )

        teams = list(destination.iter_forgejo_teams("engineering"))

        self.assertEqual(teams, teams_on_first_page)
        self.assertEqual(
            [
                call.kwargs
                for call in destination.fg_api.organization.org_list_teams.call_args_list
            ],
            [
                {"org": "engineering", "page": 1, "limit": 2},
                {"org": "engineering", "page": 2, "limit": 2},
            ],
        )

    def test_iter_forgejo_team_members_uses_team_id_and_pagination(self):
        destination = self.make_destination()
        destination.forgejo_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        member = SimpleNamespace(login="alice")
        destination.fg_api.organization = SimpleNamespace(
            org_list_team_members=Mock(return_value=[member])
        )
        team = SimpleNamespace(id=12, name="developers")

        members = list(destination.iter_forgejo_team_members(team))

        self.assertEqual(members, [member])
        destination.fg_api.organization.org_list_team_members.assert_called_once_with(
            id=12,
            page=1,
            limit=2,
        )

    def test_iter_forgejo_repository_teams_uses_non_paginated_api(self):
        destination = self.make_destination()
        destination.forgejo_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        team = SimpleNamespace(name="developers")
        destination.fg_api.repository = SimpleNamespace(
            repo_list_teams=Mock(return_value=[team])
        )

        teams = list(
            destination.iter_forgejo_teams_in_repository("engineering", "project")
        )

        self.assertEqual(teams, [team])
        destination.fg_api.repository.repo_list_teams.assert_called_once_with(
            owner="engineering",
            repo="project",
        )

    def test_forgejo_user_exists_when_user_is_found(self):
        destination = self.make_destination()
        destination.fg_api.user = SimpleNamespace(
            get=Mock(return_value=SimpleNamespace(login="alice", full_name="Alice"))
        )

        result = destination.forgejo_user_exists("alice")

        self.assertTrue(result)
        destination.fg_api.user.get.assert_called_once_with("alice")

    def test_forgejo_user_does_not_exist_when_not_found(self):
        destination = self.make_destination()
        destination.fg_api.user = SimpleNamespace(
            get=Mock(side_effect=NotFoundError("not found"))
        )

        result = destination.forgejo_user_exists("alice")

        self.assertFalse(result)
        destination.fg_api.user.get.assert_called_once_with("alice")

    def test_get_forgejo_user_returns_matching_user(self):
        destination = self.make_destination()
        user = SimpleNamespace(username="alice")
        destination.fg_api.user = SimpleNamespace(
            get=Mock(return_value=user)
        )

        result = destination.get_forgejo_user("alice")

        self.assertIs(result, user)
        destination.fg_api.user.get.assert_called_once_with("alice")

    def test_get_forgejo_user_returns_none_when_not_found(self):
        destination = self.make_destination()
        destination.fg_api.user = SimpleNamespace(
            get=Mock(side_effect=NotFoundError("not found"))
        )

        result = destination.get_forgejo_user("alice")

        self.assertIsNone(result)
        destination.fg_api.user.get.assert_called_once_with("alice")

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
    def make_preserving_strategy(self, existing_members, use_existing_teams=False):
        strategy = object.__new__(ExistingForgejoPreservingStrategy)
        strategy.migration_username = "migrator"
        strategy.migration_config = SimpleNamespace(
            USE_EXISTING_TEAMS=use_existing_teams
        )
        strategy.org_remapped_team_names = {}
        strategy._team_members_cache = {}
        strategy.migration_dest = SimpleNamespace(
            iter_forgejo_team_members=Mock(return_value=existing_members)
        )
        return strategy

    def make_team_definition(self, name="developers", permission=ForgejoPermission.WRITE):
        return ForgejoTeamDefinition(
            name=name,
            description="",
            permissions=ForgejoRolePermissionDefinition(
                role=ForgejoRepositoryRole(permission.value.upper()),
                permission=permission,
            ),
            allow_empty=False,
        )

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

    def test_conflicting_team_is_preserved_and_remapped_team_is_reused(self):
        strategy = self.make_preserving_strategy(
            [SimpleNamespace(login="legacy-user")]
        )
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )
        existing_team = SimpleNamespace(id=1, name="developers")
        definition = self.make_team_definition()

        result = strategy._find_existing_org_team_for_new_users_matching(
            organization,
            {"developers": existing_team},
            definition,
            [CanonicalUser(username="alice")],
        )

        self.assertIsInstance(result, strategy.TeamMatchNoResult)
        self.assertEqual(result.team_definition.name, "developers_migrated")
        self.assertEqual(existing_team.name, "developers")
        self.assertEqual(
            strategy.org_remapped_team_names,
            {"developers": "developers_migrated"},
        )

        migrated_team = SimpleNamespace(id=2, name="developers_migrated")
        remapped_result = strategy._find_existing_org_team_for_new_users_matching(
            organization,
            {
                "developers": existing_team,
                "developers_migrated": migrated_team,
            },
            definition,
            [CanonicalUser(username="alice")],
        )

        self.assertIsInstance(remapped_result, strategy.TeamMatchExactResult)
        self.assertIs(remapped_result.matched_team, migrated_team)

    def test_matching_existing_team_is_reused_when_enabled(self):
        strategy = self.make_preserving_strategy(
            [SimpleNamespace(login="alice")],
            use_existing_teams=True,
        )
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )
        existing_team = SimpleNamespace(id=1, name="developers")

        result = strategy._find_existing_org_team_for_new_users_matching(
            organization,
            {"developers": existing_team},
            self.make_team_definition(),
            [CanonicalUser(username="alice")],
        )

        self.assertIsInstance(result, strategy.TeamMatchExactResult)
        self.assertIs(result.matched_team, existing_team)

    def test_owner_team_with_only_migration_user_is_reused(self):
        strategy = self.make_preserving_strategy(
            [SimpleNamespace(login="migrator")]
        )
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )
        existing_team = SimpleNamespace(id=1, name="owners")

        result = strategy._find_existing_org_team_for_new_users_matching(
            organization,
            {"owners": existing_team},
            self.make_team_definition("owners", ForgejoPermission.OWNER),
            [CanonicalUser(username="alice")],
        )

        self.assertIsInstance(result, strategy.TeamMatchExactResult)
        self.assertIs(result.matched_team, existing_team)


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
