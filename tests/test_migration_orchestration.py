import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fg_migration.adapters.forgejo_types import (
    ForgejoPermission,
    ForgejoRepositoryRole,
    ForgejoRolePermissionDefinition,
    ForgejoTeamDefinition,
    IterativeFetchError,
)
from fg_migration.core.canonical_types import (
    CanonicalOrganization,
    CanonicalOrganizations,
    CanonicalOrganizationMembership,
    CanonicalRepo,
    CanonicalRepoMembership,
    CanonicalRepoMemberships,
    CanonicalRepoOwner,
    CanonicalSystemUser,
)
from fg_migration.services.migrator import Migrator
from fg_migration.strategies.base_access_mapping_strategy import (
    BaseAccessMappingStrategy,
)
from fg_migration.strategies.access_level_mapping_strategy import (
    AccessLevelAccessMappingStrategy,
)
from fg_migration.strategies.direct_collaborator_strategy import (
    DirectCollaboratorOnlyStrategy,
)
from fg_migration.strategies.strict_access_level_mapping_strategy import (
    StrictAccessLevelMappingStrategy,
)


class MigrationOrchestrationTests(unittest.TestCase):
    def make_migrator(self, users=None, organizations=None, repos=None):
        migrator = object.__new__(Migrator)
        migrator.checkpoint_cache = None
        migrator.from_start = False
        migrator.migration_source = SimpleNamespace(
            get_source_system_name=lambda: "GitLab",
            list_system_users=lambda: users or [],
            list_organizations=lambda: CanonicalOrganizations(
                source_type="Groups",
                members=organizations or [],
            ),
            list_repositories=lambda: repos or [],
        )
        migrator.migration_dest = SimpleNamespace()
        migrator.migration_config = SimpleNamespace(
            UPDATE_EXISTING_USER_AVATARS=False,
            RESET_MISSING_USER_AVATARS=False,
        )
        migrator.access_mapping_strategy = SimpleNamespace(
            import_teams=Mock(),
            import_repository_accessors=Mock(),
        )
        return migrator

    def test_import_users_skips_failed_user_and_imports_keys(self):
        user = CanonicalSystemUser(
            source_system="GitLab",
            username="alice",
            full_name="Alice",
            email="alice@example.com",
            avatar_url=None,
            password=None,
        )
        migrator = self.make_migrator(users=[user])
        migrator.migration_dest.forgejo_add_user = Mock(return_value=True)
        migrator._import_user_keys = Mock()
        migrator._list_user_details = Mock()

        migrator.import_users(notify=True)

        migrator.migration_dest.forgejo_add_user.assert_called_once_with(
            user=user,
            notify=True,
            must_change_password=True,
        )
        migrator._import_user_keys.assert_called_once_with(user=user)

    def test_import_users_resets_avatar_only_when_configured(self):
        user = CanonicalSystemUser(
            source_system="GitLab",
            username="alice",
            full_name="Alice",
            email="alice@example.com",
            avatar_url=None,
            password="tmp-password",
        )
        migrator = self.make_migrator(users=[user])
        migrator.migration_config.RESET_MISSING_USER_AVATARS = True
        migrator.migration_dest.forgejo_add_user = Mock(return_value=True)
        migrator.migration_dest.forgejo_delete_user_avatar = Mock(
            return_value=True
        )
        migrator.migration_dest.forgejo_force_password_change = Mock()
        migrator._import_user_keys = Mock()
        migrator._list_user_details = Mock()

        migrator.import_users()

        migrator.migration_dest.forgejo_delete_user_avatar.assert_called_once_with(
            "alice"
        )

    def test_import_users_does_not_import_keys_after_user_failure(self):
        user = CanonicalSystemUser(
            source_system="GitLab",
            username="alice",
            full_name="Alice",
            email="alice@example.com",
            avatar_url=None,
            password=None,
        )
        migrator = self.make_migrator(users=[user])
        migrator.migration_dest.forgejo_add_user = Mock(return_value=False)
        migrator._import_user_keys = Mock()
        migrator._list_user_details = Mock()

        migrator.import_users()

        migrator._import_user_keys.assert_not_called()

    def test_import_organizations_skips_failed_organization(self):
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="group",
            full_name="Group",
            description="",
        )
        migrator = self.make_migrator(organizations=[organization])
        migrator.migration_dest.get_forgejo_organization = Mock(
            return_value=None
        )
        migrator.migration_dest.forgejo_add_organization = Mock(
            return_value=False
        )

        migrator.import_organizations()

        migrator.access_mapping_strategy.import_teams.assert_not_called()

    def test_import_organizations_imports_teams_after_creation(self):
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="group",
            full_name="Group",
            description="",
        )
        migrator = self.make_migrator(organizations=[organization])
        migrator.migration_dest.get_forgejo_organization = Mock(
            return_value=None
        )
        migrator.migration_dest.forgejo_add_organization = Mock(
            return_value=True
        )

        migrator.import_organizations()

        migrator.access_mapping_strategy.import_teams.assert_called_once()

    def test_import_repositories_always_applies_accessors(self):
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="https://gitlab.example/group/repo.git",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token="token",
            source_system="GitLab",
            source_id="1",
            source_type="Project",
        )
        migrator = self.make_migrator(repos=[repo])
        migrator._run_inbuilt_repo_import = Mock(return_value=True)

        migrator.import_repos(import_repo_content=False)

        migrator.access_mapping_strategy.import_repository_accessors.assert_called_once_with(
            migration_source=migrator.migration_source,
            source_repo=repo,
        )

    def test_import_repositories_defers_archive_while_migrating(self):
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="https://gitlab.example/group/repo.git",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token="token",
            source_system="GitLab",
            source_id="1",
            source_type="Project",
            is_archived=True,
        )
        migrator = self.make_migrator(repos=[repo])
        migrator._run_inbuilt_repo_import = Mock(return_value=False)
        migrator.migration_dest.resolve_forgejo_repo_owner = Mock()
        migrator.migration_dest.forgejo_archive_repo = Mock()

        migrator.import_repos(import_repo_content=True)

        migrator.migration_dest.forgejo_archive_repo.assert_not_called()


class StrategyHelperTests(unittest.TestCase):
    def make_strategy(self):
        role = ForgejoRepositoryRole("DEVELOPER")
        destination = SimpleNamespace(
            role_definitions={
                role: ForgejoRolePermissionDefinition(
                    role=role,
                    permission=ForgejoPermission.WRITE,
                )
            },
            team_definitions={},
            add_role_mapping=Mock(),
            add_team_mapping=Mock(),
            import_individual_user_collaborator=Mock(),
            get_active_user=Mock(
                return_value=SimpleNamespace(login="migration-user")
            ),
        )
        config = SimpleNamespace(
            IS_FUZZY_USERS_ALLOWED=False,
            IS_FUZZY_TEAMS_ALLOWED=False,
            ALLOW_FUZZY_AUTH_DOWNGRADE=False,
            ALLOW_FUZZY_AUTH_UPGRADE=False,
        )
        strategy = AccessLevelAccessMappingStrategy(destination, config)
        source = SimpleNamespace(
            get_source_system_name=lambda: "GitLab",
            get_repository_role=Mock(return_value=role),
        )
        return strategy, source, destination, role

    def test_resolve_exact_permission(self):
        strategy, source, _destination, _role = self.make_strategy()

        permission = strategy.resolve_forgejo_permission(source, "30")

        self.assertEqual(permission, ForgejoPermission.WRITE)

    def test_default_strategy_grants_direct_access_only_to_unteamed_users(self):
        strategy, source, destination, _role = self.make_strategy()
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                ),
                CanonicalRepoMembership(
                    username="bob",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                ),
            ],
        )
        existing_collaborators = {7}

        strategy.handle_missing_accessors(
            source,
            repo,
            memberships,
            {"alice"},
            existing_collaborators,
        )

        destination.import_individual_user_collaborator.assert_called_once_with(
            existing_collaborator_ids=existing_collaborators,
            accessor=memberships.members[1],
            source_repo=repo,
            forgejo_permissions=ForgejoPermission.WRITE,
        )

    def test_default_strategy_does_not_attach_team_with_non_accessor_members(self):
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                )
            ],
        )
        org_team = SimpleNamespace(id=3, name="developers")
        destination = SimpleNamespace(
            resolve_forgejo_repo_owner=Mock(
                return_value=SimpleNamespace(username="group")
            ),
            iter_forgejo_collaborators=Mock(return_value=[]),
            iter_forgejo_teams_in_repository=Mock(return_value=[]),
            get_active_user=Mock(
                return_value=SimpleNamespace(login="migration-user")
            ),
            iter_forgejo_teams=Mock(return_value=[org_team]),
            iter_forgejo_team_members=Mock(
                return_value=[
                    SimpleNamespace(login="alice"),
                    SimpleNamespace(login="unrelated-user"),
                ]
            ),
            forgejo_team_to_role_mapper=Mock(),
            forgejo_add_team_to_repository=Mock(return_value=True),
        )
        strategy = object.__new__(AccessLevelAccessMappingStrategy)
        strategy.migration_dest = destination
        strategy.migration_config = SimpleNamespace(
            ADD_EMPTY_TEAMS_TO_REPOSITORIES=False,
        )
        strategy.should_remove_migration_user_from_owners_team = Mock(
            return_value=False
        )
        strategy.handle_missing_accessors = Mock()
        source = SimpleNamespace(
            list_repository_accessors=Mock(return_value=memberships)
        )
        team_definition = SimpleNamespace(
            permissions=SimpleNamespace(permission=ForgejoPermission.WRITE)
        )

        with patch(
            "fg_migration.strategies.access_level_mapping_strategy."
            "ForgejoTeamDefinition.from_team",
            return_value=team_definition,
        ):
            strategy.import_repository_accessors(source, repo)

        destination.forgejo_add_team_to_repository.assert_not_called()
        strategy.handle_missing_accessors.assert_called_once()

    def test_default_strategy_attaches_team_when_all_members_are_accessors(self):
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                )
            ],
        )
        org_team = SimpleNamespace(id=3, name="developers")
        destination = SimpleNamespace(
            resolve_forgejo_repo_owner=Mock(
                return_value=SimpleNamespace(username="group")
            ),
            iter_forgejo_collaborators=Mock(return_value=[]),
            iter_forgejo_teams_in_repository=Mock(return_value=[]),
            get_active_user=Mock(
                return_value=SimpleNamespace(login="migration-user")
            ),
            iter_forgejo_teams=Mock(return_value=[org_team]),
            iter_forgejo_team_members=Mock(
                return_value=[SimpleNamespace(login="alice")]
            ),
            forgejo_team_to_role_mapper=Mock(),
            forgejo_add_team_to_repository=Mock(return_value=True),
            import_individual_user_collaborator=Mock(),
        )
        strategy = object.__new__(AccessLevelAccessMappingStrategy)
        strategy.migration_dest = destination
        strategy.migration_config = SimpleNamespace(
            ADD_EMPTY_TEAMS_TO_REPOSITORIES=False,
        )
        strategy.should_remove_migration_user_from_owners_team = Mock(
            return_value=False
        )
        strategy.handle_missing_accessors = Mock()
        source = SimpleNamespace(
            list_repository_accessors=Mock(return_value=memberships)
        )
        team_definition = SimpleNamespace(
            permissions=SimpleNamespace(permission=ForgejoPermission.WRITE)
        )

        with patch(
            "fg_migration.strategies.access_level_mapping_strategy."
            "ForgejoTeamDefinition.from_team",
            return_value=team_definition,
        ):
            strategy.import_repository_accessors(source, repo)

        destination.forgejo_add_team_to_repository.assert_called_once_with(
            owner_username="group",
            repo_name="repo",
            team_name="developers",
        )
        destination.import_individual_user_collaborator.assert_not_called()
        strategy.handle_missing_accessors.assert_called_once_with(
            migration_source=source,
            source_repo=repo,
            repo_accessors=memberships,
            all_team_usernames={"alice"},
            existing_collaborator_ids=set(),
        )

    def test_custom_role_without_fuzzy_mapping_is_skipped(self):
        strategy, source, destination, _role = self.make_strategy()
        custom = ForgejoRepositoryRole("CUSTOM", is_custom=True)
        source.get_repository_role.return_value = custom

        permission = strategy.resolve_forgejo_permission(source, "99")

        self.assertIsNone(permission)
        destination.add_role_mapping.assert_not_called()

    def test_custom_team_role_uses_nearest_role_when_fuzzy_mapping_is_enabled(self):
        strategy, source, destination, _role = self.make_strategy()
        custom_role = ForgejoRepositoryRole("CUSTOM", is_custom=True)
        nearest_role = ForgejoRepositoryRole("DEVELOPER")
        mapped_team_definition = object()
        source.get_repository_role.return_value = custom_role
        source.get_nearest_repository_role = Mock(return_value=nearest_role)
        destination.add_team_mapping.side_effect = (
            lambda map_from_role, to_role:
                destination.team_definitions.__setitem__(
                    map_from_role,
                    mapped_team_definition,
                )
        )
        strategy.migration_config.ALLOW_FUZZY_AUTH_DOWNGRADE = True
        strategy.migration_config.ALLOW_FUZZY_AUTH_UPGRADE = False

        team_definition = strategy._get_forgejo_team_definition(
            migration_source=source,
            source_access_level="99",
            fuzzy=True,
        )

        self.assertIs(team_definition, mapped_team_definition)
        source.get_nearest_repository_role.assert_called_once_with(
            source_access_level="99",
            allow_downgrade=True,
            allow_upgrade=False,
        )
        destination.add_team_mapping.assert_called_once_with(
            map_from_role=custom_role,
            to_role=nearest_role,
        )

    def test_team_members_are_added_once_and_cached(self):
        destination = SimpleNamespace(
            iter_forgejo_team_members=Mock(
                return_value=[SimpleNamespace(login="alice")]
            ),
            forgejo_add_user_to_organization_team=Mock(return_value=True),
        )
        config = SimpleNamespace()
        strategy = object.__new__(AccessLevelAccessMappingStrategy)
        strategy.migration_dest = destination
        strategy.migration_config = config
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="group",
            full_name="Group",
            description="",
        )
        team = SimpleNamespace(id=7, name="developers")

        strategy.import_team_users_from_usernames(
            organization,
            {"alice", "bob"},
            team,
            {},
            False,
        )

        destination.forgejo_add_user_to_organization_team.assert_called_once()

    def test_import_teams_reuses_exact_team_and_creates_other_access_levels(self):
        source = SimpleNamespace()
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
            memberships=[
                CanonicalOrganizationMembership(
                    org_username="engineering",
                    username="alice",
                    access_level="30",
                ),
                CanonicalOrganizationMembership(
                    org_username="engineering",
                    username="bob",
                    access_level="30",
                ),
                CanonicalOrganizationMembership(
                    org_username="engineering",
                    username="carol",
                    access_level="40",
                ),
            ],
        )
        existing_team = SimpleNamespace(id=1, name="developers")
        created_team = SimpleNamespace(id=2, name="maintainers")
        destination = SimpleNamespace(
            iter_forgejo_teams=Mock(return_value=[existing_team]),
            iter_forgejo_team_members=Mock(return_value=[
                SimpleNamespace(login="alice"),
                SimpleNamespace(login="bob"),
            ]),
            forgejo_add_organization_team=Mock(return_value=created_team),
            forgejo_add_user_to_organization_team=Mock(return_value=True),
            get_default_team_definitions=Mock(),
        )
        strategy = object.__new__(AccessLevelAccessMappingStrategy)
        strategy.migration_dest = destination
        strategy.migration_config = SimpleNamespace(
            IS_FUZZY_TEAMS_ALLOWED=False,
            ADD_EMPTY_TEAMS_TO_ORGANIZATIONS=False,
        )

        def make_team_definition(name, role_name, permission):
            return ForgejoTeamDefinition(
                name=name,
                description="",
                permissions=ForgejoRolePermissionDefinition(
                    role=ForgejoRepositoryRole(role_name),
                    permission=permission,
                ),
                allow_empty=False,
            )

        team_definitions = {
            "30": make_team_definition(
                "developers", "DEVELOPER", ForgejoPermission.WRITE
            ),
            "40": make_team_definition(
                "maintainers", "MAINTAINER", ForgejoPermission.ADMIN
            ),
        }
        strategy._get_forgejo_team_definition = Mock(
            side_effect=lambda migration_source, source_access_level, fuzzy:
                team_definitions[source_access_level]
        )

        strategy.import_teams(source, organization)

        destination.forgejo_add_organization_team.assert_called_once_with(
            org_name="engineering",
            definition=team_definitions["40"],
        )
        destination.forgejo_add_user_to_organization_team.assert_called_once_with(
            organization_name="engineering",
            username="carol",
            team=created_team,
        )
        destination.get_default_team_definitions.assert_not_called()

    def test_import_teams_only_adds_allowed_unconfigured_empty_teams(self):
        source = SimpleNamespace()
        organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="",
        )
        existing_team = SimpleNamespace(name="present")
        allowed_team = SimpleNamespace(name="auditors", allow_empty=True)
        disallowed_team = SimpleNamespace(name="no-empty", allow_empty=False)
        already_present_team = SimpleNamespace(name="present", allow_empty=True)
        destination = SimpleNamespace(
            iter_forgejo_teams=Mock(return_value=[existing_team]),
            get_default_team_definitions=Mock(return_value=[
                allowed_team,
                disallowed_team,
                already_present_team,
            ]),
        )
        strategy = object.__new__(AccessLevelAccessMappingStrategy)
        strategy.migration_dest = destination
        strategy.migration_config = SimpleNamespace(
            IS_FUZZY_TEAMS_ALLOWED=False,
            ADD_EMPTY_TEAMS_TO_ORGANIZATIONS=True,
        )
        strategy._safely_add_new_team = Mock()

        strategy.import_teams(source, organization)

        strategy._safely_add_new_team.assert_called_once_with(
            organization=organization,
            team_definition=allowed_team,
        )

    def test_migration_user_is_removed_only_without_owner_access(self):
        strategy, source, destination, _role = self.make_strategy()
        destination.get_active_user = Mock(
            return_value=SimpleNamespace(login="migration")
        )
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=None,
                    hierarchy=None,
                    access_level="30",
                )
            ],
        )

        role = ForgejoRepositoryRole("DEVELOPER")
        source.get_repository_role = Mock(return_value=role)

        remove = strategy.should_remove_migration_user_from_owners_team(
            source,
            "migration",
            memberships,
        )

        self.assertTrue(remove)


class StrictAndDirectStrategyTests(unittest.TestCase):
    def test_direct_collaborator_strategy_skips_team_import(self):
        strategy = object.__new__(DirectCollaboratorOnlyStrategy)

        strategy.import_teams(
            SimpleNamespace(),
            CanonicalOrganization(
                source_system="GitLab",
                source_type="Group",
                username="group",
                full_name="Group",
                description="",
            ),
        )

    def make_direct_strategy(self, memberships, collaborators=None):
        repository_roles = {
            "30": ForgejoRepositoryRole("DEVELOPER"),
            "50": ForgejoRepositoryRole("OWNER"),
        }
        team = SimpleNamespace(id=4, name="owners")
        repo = memberships.members[0].repository
        destination = SimpleNamespace(
            role_definitions={
                ForgejoRepositoryRole("DEVELOPER"): ForgejoRolePermissionDefinition(
                    role=ForgejoRepositoryRole("DEVELOPER"),
                    permission=ForgejoPermission.WRITE,
                ),
                ForgejoRepositoryRole("OWNER"): ForgejoRolePermissionDefinition(
                    role=ForgejoRepositoryRole("OWNER"),
                    permission=ForgejoPermission.OWNER,
                ),
            },
            get_active_user=Mock(return_value=SimpleNamespace(login="migrator")),
            resolve_forgejo_repo_owner=Mock(
                return_value=CanonicalRepoOwner(id=3, username="group")
            ),
            iter_forgejo_collaborators=Mock(
                return_value=collaborators if collaborators is not None else []
            ),
            forgejo_add_user_to_organization_team=Mock(return_value=True),
            forgejo_remove_user_from_organization_team=Mock(),
            import_individual_user_collaborator=Mock(),
        )
        strategy = DirectCollaboratorOnlyStrategy(
            destination,
            SimpleNamespace(
                IS_FUZZY_USERS_ALLOWED=False,
                ALLOW_FUZZY_AUTH_DOWNGRADE=False,
                ALLOW_FUZZY_AUTH_UPGRADE=False,
            ),
        )
        strategy.find_owner_team_for_repo = Mock(return_value=team)
        source = SimpleNamespace(
            list_repository_accessors=Mock(return_value=memberships),
            get_source_system_name=lambda: "GitLab",
            get_repository_role=Mock(
                side_effect=lambda source_access_level: repository_roles[
                    source_access_level
                ]
            ),
        )
        return strategy, source, destination, repo, team

    def test_direct_collaborators_are_imported_with_mapped_permission(self):
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                ),
                CanonicalRepoMembership(
                    username="bob",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                ),
            ],
        )
        strategy, source, destination, source_repo, _team = self.make_direct_strategy(
            memberships,
            collaborators=[SimpleNamespace(id=7)],
        )

        strategy.import_repository_accessors(source, source_repo)

        calls = destination.import_individual_user_collaborator.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].kwargs["existing_collaborator_ids"], {7})
        self.assertIs(calls[0].kwargs["accessor"], memberships.members[0])
        self.assertEqual(
            calls[0].kwargs["forgejo_permissions"],
            ForgejoPermission.WRITE,
        )
        self.assertIs(calls[1].kwargs["accessor"], memberships.members[1])
        destination.forgejo_add_user_to_organization_team.assert_not_called()

    def test_direct_owner_access_uses_owner_team_and_removes_migration_user(self):
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="50",
                )
            ],
        )
        strategy, source, destination, source_repo, team = self.make_direct_strategy(
            memberships
        )

        strategy.import_repository_accessors(source, source_repo)

        destination.forgejo_add_user_to_organization_team.assert_called_once_with(
            "alice",
            organization_name="group",
            team=team,
        )
        destination.forgejo_remove_user_from_organization_team.assert_called_once_with(
            username="migrator",
            organization_name="group",
            team=team,
        )
        destination.import_individual_user_collaborator.assert_not_called()

    def test_direct_collaborator_import_stops_if_existing_collaborators_fail_to_load(self):
        repo = CanonicalRepo(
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
        memberships = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="alice",
                    repository=repo,
                    hierarchy=None,
                    access_level="30",
                )
            ],
        )
        strategy, source, destination, source_repo, _team = self.make_direct_strategy(
            memberships
        )
        destination.iter_forgejo_collaborators.side_effect = IterativeFetchError(
            "collaborator listing failed"
        )

        strategy.import_repository_accessors(source, source_repo)

        destination.import_individual_user_collaborator.assert_not_called()
        destination.forgejo_add_user_to_organization_team.assert_not_called()

    def test_strict_strategy_reports_unmapped_users(self):
        strategy = object.__new__(StrictAccessLevelMappingStrategy)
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
            source_type="Project",
        )
        repo_accessors = CanonicalRepoMemberships(
            source_system="GitLab",
            members=[
                CanonicalRepoMembership(
                    username="unknown-user",
                    repository=source_repo,
                    hierarchy=None,
                    access_level="99",
                )
            ],
        )

        with patch("fg_migration.strategies.strict_access_level_mapping_strategy.fg_print.error") as error:
            strategy.handle_missing_accessors(
                SimpleNamespace(),
                source_repo,
                repo_accessors,
                set(),
                set(),
            )

        error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
