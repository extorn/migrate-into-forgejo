import configparser
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
import gitlab

from fg_migration.adapters.gitlab_types import IterativeFetchError
from fg_migration.adapters.source_github import GitHubApi, GitHubError, GitHubMigrationSource
from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.core.config_types import GitHubConfig
from fg_migration.core.canonical_types import CanonicalRepo
from fg_migration.core.canonical_types import (
    CanonicalOrganization,
    CanonicalSystemUser,
)


class GitHubApiTests(unittest.TestCase):
    def test_server_error_is_retried_three_times(self):
        api = object.__new__(GitHubApi)
        api.config = SimpleNamespace(
            GITHUB_API_URL="https://api.github.com",
            REQUEST_TIMEOUT=60,
        )
        response = SimpleNamespace(
            status_code=503,
            ok=False,
            content=b"",
            reason="Unavailable",
            text="",
            headers={},
            json=Mock(
                return_value={"message": "service unavailable"}
            ),
        )
        api.session = SimpleNamespace(
            get=Mock(return_value=response)
        )

        with patch(
            "fg_migration.adapters.source_github.time.sleep"
        ):
            with self.assertRaises(GitHubError) as caught:
                api.get("/user")

        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(api.session.get.call_count, 3)

    def test_permission_error_is_not_treated_as_rate_limit(self):
        api = object.__new__(GitHubApi)
        response = SimpleNamespace(
            status_code=403,
            headers={"X-RateLimit-Remaining": "10"},
            text="Resource not accessible",
        )

        self.assertFalse(api._is_rate_limited(response))

    def test_secondary_rate_limit_is_detected(self):
        api = object.__new__(GitHubApi)
        response = SimpleNamespace(
            status_code=403,
            headers={},
            text="You have exceeded a secondary rate limit",
        )

        self.assertTrue(api._is_rate_limited(response))

    def test_client_error_is_not_retried(self):
        api = object.__new__(GitHubApi)
        api.config = SimpleNamespace(
            GITHUB_API_URL="https://api.github.com",
            REQUEST_TIMEOUT=60,
        )
        response = SimpleNamespace(
            status_code=404,
            ok=False,
            content=b"",
            reason="Not Found",
            text="",
            headers={},
            json=Mock(return_value={"message": "Not Found"}),
        )
        api.session = SimpleNamespace(get=Mock(return_value=response))

        with self.assertRaises(GitHubError) as caught:
            api.get("/missing")

        self.assertEqual(caught.exception.status_code, 404)
        api.session.get.assert_called_once()
    def test_enterprise_api_url(self):
        config = configparser.RawConfigParser()
        config.add_section("github")
        config.set("github", "github_url", "https://github.example.com")
        config.set("github", "github_token", "token")

        github = GitHubConfig.from_config(config)

        self.assertEqual(github.GITHUB_API_URL,
                         "https://github.example.com/api/v3")

    def test_github_com_api_url(self):
        config = configparser.RawConfigParser()
        config.add_section("github")
        config.set("github", "github_url", "https://github.com")
        config.set("github", "github_token", "token")

        github = GitHubConfig.from_config(config)

        self.assertEqual(github.GITHUB_API_URL,
                         "https://api.github.com")

    def test_paginate_follows_page_size(self):
        api = object.__new__(GitHubApi)
        api.config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        api.get = Mock(side_effect=[
            [{"id": 1}, {"id": 2}],
            [{"id": 3}],
        ])

        items = list(api.paginate("/repositories"))

        self.assertEqual(items, [{"id": 1}, {"id": 2}, {"id": 3}])
        self.assertEqual(api.get.call_count, 2)

    def test_rate_limit_wait_seconds_uses_retry_after(self):
        response = SimpleNamespace(
            headers={"Retry-After": "12"},
        )

        self.assertEqual(GitHubApi._wait_seconds(response), 12)

    def test_download_upload_rejects_private_signin_html(self):
        api = SimpleNamespace(
            session=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(
                    ok=True,
                    headers={"Content-Type": "text/html"},
                    content=b"<html>",
                ))
            )
        )
        source = object.__new__(GitHubMigrationSource)
        source.api = api
        source.config = SimpleNamespace(
            GITHUB_URL="https://github.com",
            REQUEST_TIMEOUT=60,
        )
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitHub",
            source_id="1",
        )

        result = source.download_upload(
            repo,
            "https://github.com/user-attachments/assets/123",
            "file.bin",
        )

        self.assertIsNone(result)


class GitHubSourceBehaviorTests(unittest.TestCase):
    def test_upload_link_pattern_covers_github_upload_formats(self):
        source = object.__new__(GitHubMigrationSource)
        source.config = SimpleNamespace(
            GITHUB_URL="https://github.enterprise.example",
        )
        pattern = source.upload_link_pattern()
        urls = [
            "https://github.com/user-attachments/assets/abc-123",
            "https://github.com/user-attachments/files/42/report.pdf",
            "https://user-images.githubusercontent.com/123/abc.png",
            "https://private-user-images.githubusercontent.com/123/abc.png",
            "https://github.com/acme/project/assets/123/abc.png",
            "https://github.com/acme/project/files/42/report.pdf",
            "https://github.enterprise.example/user-attachments/files/42/report.pdf",
            "https://github.enterprise.example/acme/project/assets/123/abc.png",
        ]

        for url in urls:
            with self.subTest(url=url):
                match = pattern.search(f"Uploaded file: {url}")
                self.assertIsNotNone(match)
                self.assertEqual(match.group("secret"), url)

    def test_cached_repository_item_prevents_rebuild(self):
        cached_repo = CanonicalRepo(
            is_individual=False,
            username="cached",
            name="cached",
            description="",
            owner_name="group",
            clone_url="",
            is_private=False,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitHub",
            source_id="123",
        )
        cache = SimpleNamespace(
            get=Mock(return_value=None),
            put=Mock(),
        )
        api = SimpleNamespace(
            paginate=Mock(return_value=[
                {
                    "id": 123,
                    "name": "cached",
                    "owner": {"type": "Organization", "login": "group"},
                    "clone_url": "",
                    "private": False,
                    "description": "",
                    "archived": False,
                }
            ])
        )
        source = GitHubMigrationSource(
            api=api,
            config=SimpleNamespace(
                GITHUB_TOKEN="token",
                GITHUB_URL="https://github.com",
                API_MAX_PAGE_SIZE=100,
            ),
            cache=cache,
        )

        # The cache payload should represent a canonical repository.
        cache_payload = {
            "__type__": "CanonicalRepo",
            "is_individual": False,
            "username": "cached",
            "name": "cached",
            "description": "",
            "owner_name": "group",
            "clone_url": "",
            "is_private": False,
            "auth_password": None,
            "auth_username": None,
            "auth_token": None,
            "source_system": "GitHub",
            "source_id": "123",
            "source_type": "Repository",
            "is_archived": False,
        }
        cache.get.side_effect = lambda key: (
            cache_payload
            if key.startswith("github/items/repositories/")
            else None
        )

        repos = source.list_repositories()

        self.assertEqual(repos[0].username, "cached")
        api.paginate.assert_called_once()

    def make_source(self, api):
        return GitHubMigrationSource(
            api=api,
            config=SimpleNamespace(
                GITHUB_TOKEN="token",
                GITHUB_URL="https://github.com",
                API_MAX_PAGE_SIZE=100,
            ),
        )

    def test_repository_accessors_skip_bots_and_resolve_permissions(self):
        api = SimpleNamespace(
            paginate=Mock(return_value=[
                {
                    "type": "User",
                    "login": "alice",
                    "role_name": None,
                    "permissions": {"push": True},
                },
                {
                    "type": "Bot",
                    "login": "dependabot",
                    "role_name": "read",
                },
            ])
        )
        source = self.make_source(api)
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token="token",
            source_system="GitHub",
            source_id="1",
        )

        result = source.list_repository_accessors(repo)

        self.assertEqual(len(result.members), 1)
        self.assertEqual(result.members[0].username, "alice")
        self.assertEqual(result.members[0].access_level, "write")

    def test_organizations_capture_owner_and_base_permission(self):
        api = SimpleNamespace(
            paginate=Mock(side_effect=lambda path, params=None: {
                "/user/orgs": iter([{"login": "group", "id": 1}]),
                "/orgs/group/members": iter([
                    {"type": "User", "login": "alice"},
                    {"type": "Bot", "login": "bot"},
                ]),
            }.get(path, iter([]))),
            get=Mock(return_value={
                "name": "Group",
                "description": "Team",
                "default_repository_permission": "read",
            }),
        )
        source = self.make_source(api)

        organizations = source.list_organizations()

        self.assertEqual(len(organizations.members), 1)
        org = organizations.members[0]
        self.assertEqual(org.username, "group")
        memberships = org.memberships
        self.assertEqual([member.username for member in memberships],
                         ["alice"])

    def test_list_system_users_handles_private_email_fallback(self):
        source = object.__new__(GitHubMigrationSource)
        source.source_system = "GitHub"
        source.config = SimpleNamespace(
            GITHUB_TOKEN="token",
            GITHUB_URL="https://github.com",
        )

        api = SimpleNamespace(
            get=Mock(side_effect=[
                {"id": 1, "login": "alice"},
                {"id": 2, "name": "Alice", "email": None,
                 "avatar_url": "https://github.com/alice.png"},
                [],
            ]),
            paginate=Mock(side_effect=lambda path, params=None: {
                "/user/repos": iter([]),
                "/user/orgs": iter([]),
                "/users/alice/keys": iter([]),
                "/users/alice/gpg_keys": iter([]),
            }.get(path, iter([]))),
        )
        source.api = api
        source.cache = None

        users = source.list_system_users()

        self.assertEqual(len(users), 1)
        self.assertEqual(users[0].email,
                         "alice@noemail-github.local")

    def test_github_avatar_download_rejects_signin_page(self):
        source = object.__new__(GitHubMigrationSource)
        source.config = SimpleNamespace(
            REQUEST_TIMEOUT=60,
        )
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            headers={"Content-Type": "text/html"},
            content=b"<html>",
        )

        with patch(
            "fg_migration.adapters.source_github.requests.get",
            return_value=response,
        ) as get:
            result = source.download_avatar(
                "https://avatars.githubusercontent.com/u/1?v=4"
            )

        self.assertIsNone(result)
        self.assertEqual(
            get.call_args.args[0],
            "https://avatars.githubusercontent.com/u/1?v=4&s=512&d=404",
        )
        self.assertEqual(get.call_args.kwargs, {"timeout": 60})

    def test_github_avatar_download_uses_full_size_image(self):
        source = object.__new__(GitHubMigrationSource)
        source.config = SimpleNamespace(REQUEST_TIMEOUT=30)
        response = SimpleNamespace(
            ok=True,
            status_code=200,
            headers={"Content-Type": "image/png"},
            content=b"avatar",
        )

        with patch(
            "fg_migration.adapters.source_github.requests.get",
            return_value=response,
        ) as get:
            result = source.download_avatar(
                "https://avatars.githubusercontent.com/u/1?s=80&d=identicon"
            )

        self.assertEqual(result, b"avatar")
        self.assertEqual(
            get.call_args.args[0],
            "https://avatars.githubusercontent.com/u/1?s=512&d=404",
        )


class GitLabSourceBehaviorTests(unittest.TestCase):
    def test_repository_extraction_maps_owner_metadata_and_clone_transport(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_config = SimpleNamespace(
            GITLAB_SYNC_CONNECTION_TYPE="ssh",
            GITLAB_ADMIN_PASS="admin-password",
            GITLAB_ADMIN_USER="admin",
            GITLAB_TOKEN="access-token",
        )
        group_project = SimpleNamespace(
            get_id=Mock(return_value=10),
            namespace={"kind": "group", "path": "engineering/platform"},
            path="build-tools",
            path_with_namespace="engineering/platform/build-tools",
            name="Build Tools",
            visibility="private",
            description="Build tooling",
            ssh_url_to_repo="git@gitlab.example:engineering/platform/build-tools.git",
            http_url_to_repo=(
                "https://gitlab.example/engineering/platform/build-tools.git"
            ),
            archived=True,
        )
        user_project = SimpleNamespace(
            get_id=Mock(return_value=11),
            namespace={"kind": "user", "path": "alice"},
            path="demo",
            path_with_namespace="alice/demo",
            name="Demo",
            visibility="public",
            description="Personal project",
            ssh_url_to_repo="git@gitlab.example:alice/demo.git",
            http_url_to_repo="https://gitlab.example/alice/demo.git",
        )
        source._iter_all_projects = Mock(
            return_value=[group_project, user_project]
        )

        ssh_repositories = source._list_repositories_uncached()

        self.assertEqual(len(ssh_repositories), 2)
        group_repo, user_repo = ssh_repositories
        self.assertFalse(group_repo.is_individual)
        self.assertEqual(group_repo.owner_name, "engineering/platform")
        self.assertEqual(group_repo.username, "build-tools")
        self.assertEqual(group_repo.name, "Build Tools")
        self.assertEqual(group_repo.clone_url, group_project.ssh_url_to_repo)
        self.assertTrue(group_repo.is_private)
        self.assertTrue(group_repo.is_archived)
        self.assertEqual(group_repo.auth_username, "admin")
        self.assertEqual(group_repo.auth_password, "admin-password")
        self.assertEqual(group_repo.auth_token, "access-token")
        self.assertTrue(user_repo.is_individual)
        self.assertEqual(user_repo.owner_name, "alice")
        self.assertEqual(user_repo.clone_url, user_project.ssh_url_to_repo)
        self.assertFalse(user_repo.is_private)
        self.assertFalse(user_repo.is_archived)

        source.gitlab_config.GITLAB_SYNC_CONNECTION_TYPE = "https"
        http_repositories = source._list_repositories_uncached()
        self.assertEqual(
            [repo.clone_url for repo in http_repositories],
            [
                group_project.http_url_to_repo,
                user_project.http_url_to_repo,
            ],
        )

    def test_repository_extraction_skips_invalid_and_duplicate_projects(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_config = SimpleNamespace(
            GITLAB_SYNC_CONNECTION_TYPE="https",
            GITLAB_ADMIN_PASS=None,
            GITLAB_ADMIN_USER=None,
            GITLAB_TOKEN="token",
        )
        valid_project = SimpleNamespace(
            get_id=Mock(return_value=1),
            namespace={"kind": "group", "path": "group"},
            path="repo",
            path_with_namespace="group/repo",
            name="Repository",
            visibility="private",
            description="",
            ssh_url_to_repo="",
            http_url_to_repo="https://gitlab.example/group/repo.git",
        )
        duplicate_project = SimpleNamespace(
            get_id=Mock(return_value=1),
            namespace={"kind": "group", "path": "group"},
            path="duplicate",
            path_with_namespace="group/duplicate",
            name="Duplicate",
            visibility="private",
            description="",
            ssh_url_to_repo="",
            http_url_to_repo="https://gitlab.example/group/duplicate.git",
        )
        malformed_project = SimpleNamespace(
            get_id=Mock(return_value=2),
            namespace={"kind": "group", "path": "group"},
            path="orphan",
            path_with_namespace="orphan",
            name="Malformed",
            visibility="private",
            description="",
            ssh_url_to_repo="",
            http_url_to_repo="https://gitlab.example/orphan.git",
        )
        unsupported_project = SimpleNamespace(
            get_id=Mock(return_value=3),
            namespace={"kind": "instance", "path": "instance"},
            path="repo",
            path_with_namespace="instance/repo",
            name="Unsupported",
            visibility="private",
            description="",
            ssh_url_to_repo="",
            http_url_to_repo="https://gitlab.example/instance/repo.git",
        )
        source._iter_all_projects = Mock(
            return_value=[
                valid_project,
                duplicate_project,
                malformed_project,
                unsupported_project,
            ]
        )

        repositories = source._list_repositories_uncached()

        self.assertEqual(len(repositories), 1)
        self.assertEqual(repositories[0].name, "Repository")

    def test_repository_extraction_preserves_projects_before_page_failure(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_config = SimpleNamespace(
            GITLAB_SYNC_CONNECTION_TYPE="https",
            GITLAB_ADMIN_PASS=None,
            GITLAB_ADMIN_USER=None,
            GITLAB_TOKEN="token",
        )
        project = SimpleNamespace(
            get_id=Mock(return_value=1),
            namespace={"kind": "group", "path": "engineering"},
            path="repo",
            path_with_namespace="engineering/repo",
            name="Repository",
            visibility="private",
            description="",
            ssh_url_to_repo="",
            http_url_to_repo="https://gitlab.example/engineering/repo.git",
        )

        def projects():
            yield project
            raise IterativeFetchError("next project page unavailable")

        source._iter_all_projects = Mock(return_value=projects())

        repositories = source._list_repositories_uncached()

        self.assertEqual([repo.name for repo in repositories], ["Repository"])

    def test_non_admin_user_enumeration_deduplicates_visible_members(self):
        source = object.__new__(GitLabMigrationSource)
        project = SimpleNamespace(path_with_namespace="group/project")
        incomplete_project = SimpleNamespace(
            path_with_namespace="group/incomplete"
        )
        group = SimpleNamespace(full_path="group")
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=False),
            users=SimpleNamespace(
                get=Mock(side_effect=lambda user_id: SimpleNamespace(
                    id=user_id,
                    username={7: "alice", 8: "bob"}[user_id],
                ))
            ),
        )
        source._iter_all_projects = Mock(
            return_value=[project, incomplete_project]
        )
        source._iter_all_members_of_project = Mock(
            side_effect=[
                [SimpleNamespace(id=7, username="alice")],
                IterativeFetchError("project members unavailable"),
            ]
        )
        source._iter_all_groups = Mock(return_value=[group])
        source._iter_all_members_of_group = Mock(return_value=[
            SimpleNamespace(id=7, username="alice"),
            SimpleNamespace(id=7, username="alice"),
            SimpleNamespace(id=8, username="bob"),
        ])

        users = list(source._iter_all_users())

        self.assertEqual(
            [(user.id, user.username) for user in users],
            [(7, "alice"), (8, "bob")],
        )
        self.assertEqual(
            [call.args[0] for call in source.gitlab_api.users.get.call_args_list],
            [7, 8],
        )

    def test_non_admin_user_enumeration_skips_unavailable_profiles(self):
        source = object.__new__(GitLabMigrationSource)
        group = SimpleNamespace(full_path="engineering")
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=False),
            users=SimpleNamespace(
                get=Mock(side_effect=[
                    gitlab.GitlabError("profile unavailable"),
                    SimpleNamespace(id=8, username="bob"),
                ])
            ),
        )
        source._iter_all_projects = Mock(return_value=[])
        source._iter_all_groups = Mock(return_value=[group])
        source._iter_all_members_of_group = Mock(return_value=[
            SimpleNamespace(id=7, username="alice"),
            SimpleNamespace(id=8, username="bob"),
        ])

        users = list(source._iter_all_users())

        self.assertEqual(
            [(user.id, user.username) for user in users],
            [(8, "bob")],
        )
        self.assertEqual(
            [call.args[0] for call in source.gitlab_api.users.get.call_args_list],
            [7, 8],
        )

    def test_admin_user_enumeration_uses_paginated_user_api(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        first_page = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
        second_page = [SimpleNamespace(id=3)]
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=True),
            users=SimpleNamespace(
                list=Mock(side_effect=[first_page, second_page])
            ),
        )

        users = list(source._iter_all_users())

        self.assertEqual(users, first_page + second_page)
        self.assertEqual(
            source.gitlab_api.users.list.call_args_list,
            [
                unittest.mock.call(page=1, per_page=2),
                unittest.mock.call(page=2, per_page=2),
            ],
        )

    def test_public_key_reader_paginates_user_keys(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        source.gitlab_api = SimpleNamespace()
        first_page = [SimpleNamespace(title="key-1"), SimpleNamespace(title="key-2")]
        second_page = [SimpleNamespace(title="key-3")]
        user = SimpleNamespace(
            keys=SimpleNamespace(
                list=Mock(side_effect=[first_page, second_page])
            )
        )

        keys = list(source._iter_all_public_keys_of_user(user))

        self.assertEqual(keys, first_page + second_page)
        self.assertEqual(
            user.keys.list.call_args_list,
            [
                unittest.mock.call(page=1, per_page=2),
                unittest.mock.call(page=2, per_page=2),
            ],
        )

    def test_gpg_key_reader_paginates_user_keys(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(API_MAX_PAGE_SIZE=2)
        source.gitlab_api = SimpleNamespace()
        first_page = [SimpleNamespace(key_id="key-1"), SimpleNamespace(key_id="key-2")]
        second_page = [SimpleNamespace(key_id="key-3")]
        user = SimpleNamespace(
            gpgkeys=SimpleNamespace(
                list=Mock(side_effect=[first_page, second_page])
            )
        )

        keys = list(source._iter_all_gpg_keys_of_user(user))

        self.assertEqual(keys, first_page + second_page)
        self.assertEqual(
            user.gpgkeys.list.call_args_list,
            [
                unittest.mock.call(page=1, per_page=2),
                unittest.mock.call(page=2, per_page=2),
            ],
        )

    def test_system_user_conversion_includes_avatar_and_keys(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source._iter_all_users = Mock(return_value=[
            SimpleNamespace(
                id=7,
                username="alice",
                name="Alice Example",
                avatar_url="https://gitlab.example/avatar.png",
            )
        ])
        source._item_get = Mock(return_value=None)
        source._item_put = Mock()
        source._is_ignore_gitlab_user = Mock(return_value=False)
        source._avatar_download_url = Mock(
            return_value="https://gitlab.example/avatar.png"
        )
        source._build_or_extract_email = Mock(
            return_value="alice@example.com"
        )
        source._iter_all_public_keys_of_user = Mock(return_value=[
            SimpleNamespace(title="laptop", key="ssh-ed25519 public-key")
        ])
        source._iter_all_gpg_keys_of_user = Mock(return_value=[
            SimpleNamespace(key_id="ABC123", public_key="armored-key"),
            SimpleNamespace(key_id="DEF456", key="fallback-key"),
        ])

        users = source._list_system_users_uncached()

        self.assertEqual(len(users), 1)
        user = users[0]
        self.assertEqual(user.username, "alice")
        self.assertEqual(user.full_name, "Alice Example")
        self.assertEqual(user.email, "alice@example.com")
        self.assertEqual(user.avatar_url, "https://gitlab.example/avatar.png")
        self.assertEqual([(key.name, key.key) for key in user.keys],
                         [("laptop", "ssh-ed25519 public-key")])
        self.assertEqual(
            [
                (key.name, key.armored_public_key, key.armored_signature)
                for key in user.gpg_keys
            ],
            [
                ("ABC123", "armored-key", None),
                ("DEF456", "fallback-key", None),
            ],
        )
        source._item_put.assert_called_once_with("gitlab/items/users/7", user)

    def test_system_user_is_skipped_when_key_fetch_fails(self):
        source = object.__new__(GitLabMigrationSource)
        source._iter_all_users = Mock(return_value=[
            SimpleNamespace(
                id=7,
                username="alice",
                avatar_url=None,
            )
        ])
        source._item_get = Mock(return_value=None)
        source._item_put = Mock()
        source._is_ignore_gitlab_user = Mock(return_value=False)
        source._avatar_download_url = Mock(return_value=None)
        source._build_or_extract_email = Mock(return_value="alice@example.com")
        source._iter_all_public_keys_of_user = Mock(
            side_effect=IterativeFetchError("keys unavailable")
        )
        source._iter_all_gpg_keys_of_user = Mock()

        users = source._list_system_users_uncached()

        self.assertEqual(users, [])
        source._item_put.assert_not_called()
        source._iter_all_gpg_keys_of_user.assert_not_called()

    def test_configured_system_user_is_not_converted(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_migration_config = SimpleNamespace(
            IGNORE_GITLAB_SYSTEM_USERS=True
        )
        source._iter_all_users = Mock(return_value=[
            SimpleNamespace(id=7, username="ghost", avatar_url=None)
        ])
        source._item_get = Mock(return_value=None)
        source._item_put = Mock()
        source._is_ignore_gitlab_user = Mock(return_value=True)
        source._build_or_extract_email = Mock()
        source._iter_all_public_keys_of_user = Mock()
        source._iter_all_gpg_keys_of_user = Mock()

        users = source._list_system_users_uncached()

        self.assertEqual(users, [])
        source._build_or_extract_email.assert_not_called()
        source._iter_all_public_keys_of_user.assert_not_called()
        source._iter_all_gpg_keys_of_user.assert_not_called()
        source._item_put.assert_not_called()

    def test_group_extraction_omits_ignored_system_users(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_migration_config = SimpleNamespace(
            IGNORE_GITLAB_SYSTEM_USERS=True,
        )
        source._iter_all_members_of_group = Mock(return_value=[
            SimpleNamespace(username="alice", access_level=40),
            SimpleNamespace(username="ghost", access_level=50),
        ])
        source._is_ignore_gitlab_user = Mock(
            side_effect=lambda username: username == "ghost"
        )
        group = SimpleNamespace(
            path="engineering",
            full_name="Engineering",
            description="Engineering group",
        )

        organization = source._build_organization_from_group(group)

        self.assertEqual(organization.source_system, "GitLab")
        self.assertEqual(organization.username, "engineering")
        self.assertEqual([user.username for user in organization.members], ["alice"])
        self.assertEqual(
            [
                (membership.username, membership.access_level)
                for membership in organization.memberships
            ],
            [("alice", "40")],
        )

    def test_organization_listing_skips_group_when_member_fetch_fails(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_migration_config = SimpleNamespace(
            IGNORE_GITLAB_SYSTEM_USERS=False
        )
        source._iter_all_groups = Mock(return_value=[
            SimpleNamespace(
                id=1,
                name="Engineering",
                path="engineering",
                full_name="Engineering",
                description="",
            )
        ])
        source._item_get = Mock(return_value=None)
        source._item_put = Mock()
        source._iter_all_members_of_group = Mock(
            side_effect=IterativeFetchError("group members unavailable")
        )

        organizations = source._list_organizations_uncached()

        self.assertEqual(organizations.members, [])
        source._item_put.assert_not_called()

    def test_organization_listing_builds_and_caches_groups(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.gitlab_migration_config = SimpleNamespace(
            IGNORE_GITLAB_SYSTEM_USERS=False
        )
        group = SimpleNamespace(
            id=1,
            name="Engineering",
            path="engineering",
            full_name="Engineering",
            description="Engineering group",
        )
        source._iter_all_groups = Mock(return_value=[group])
        source._item_get = Mock(return_value=None)
        source._item_put = Mock()
        source._iter_all_members_of_group = Mock(return_value=[
            SimpleNamespace(username="alice", access_level=40)
        ])
        source._is_ignore_gitlab_user = Mock(return_value=False)

        organizations = source._list_organizations_uncached()

        self.assertEqual(organizations.source_type, "Groups")
        self.assertEqual(len(organizations.members), 1)
        organization = organizations.members[0]
        self.assertEqual(organization.username, "engineering")
        self.assertEqual(organization.full_name, "Engineering")
        self.assertEqual(
            [(membership.username, membership.access_level)
             for membership in organization.memberships],
            [("alice", "40")],
        )
        source._item_put.assert_called_once_with(
            "gitlab/items/groups/1",
            organization,
        )

    def test_organization_listing_reuses_cached_group(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        group = SimpleNamespace(
            id=1,
            name="Engineering",
            path="engineering",
            full_name="Engineering",
            description="Engineering group",
        )
        cached_organization = CanonicalOrganization(
            source_system="GitLab",
            source_type="Group",
            username="engineering",
            full_name="Engineering",
            description="Engineering group",
        )
        source._iter_all_groups = Mock(return_value=[group])
        source._item_get = Mock(return_value=cached_organization)
        source._item_put = Mock()
        source._build_organization_from_group = Mock()

        organizations = source._list_organizations_uncached()

        self.assertEqual(organizations.members, [cached_organization])
        source._build_organization_from_group.assert_not_called()
        source._item_put.assert_not_called()

    def test_public_email_is_used_before_placeholder(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=False),
            users=SimpleNamespace(
                get=Mock(
                    return_value=SimpleNamespace(
                        public_email="alice@example.com"
                    )
                )
            ),
        )
        user = SimpleNamespace(
            id=7,
            username="alice",
            email=None,
            public_email=None,
        )

        email = source._build_or_extract_email(user)

        self.assertEqual(email, "alice@example.com")

    def test_admin_email_lookup_uses_first_private_email(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=True),
            users=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(public_email=None))
            ),
        )
        source._iter_all_emails_of_user = Mock(return_value=[
            SimpleNamespace(email="first@example.com"),
            SimpleNamespace(email="second@example.com"),
        ])
        user = SimpleNamespace(
            id=7,
            username="alice",
            email=None,
            public_email=None,
        )

        email = source._build_or_extract_email(user)

        self.assertEqual(email, "first@example.com")
        source._iter_all_emails_of_user.assert_called_once_with(user)

    def test_non_admin_without_public_email_uses_placeholder(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_api = SimpleNamespace(
            user=SimpleNamespace(is_admin=False),
            users=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(public_email=None))
            ),
        )
        source._iter_all_emails_of_user = Mock()
        user = SimpleNamespace(
            id=7,
            username="alice",
            email=None,
            public_email=None,
        )

        email = source._build_or_extract_email(user)

        self.assertEqual(email, "alice@noemail-git.local")
        source._iter_all_emails_of_user.assert_not_called()

    def test_download_avatar_rejects_signin_html(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(
            GITLAB_URL="https://gitlab.example.com",
            REQUEST_TIMEOUT=60,
        )
        source.gitlab_api = SimpleNamespace(
            session=SimpleNamespace(
                get=Mock(
                    return_value=SimpleNamespace(
                        status_code=200,
                        ok=True,
                        headers={"Content-Type": "text/html"},
                        content=b"<html>",
                    )
                )
            )
        )

        result = source.download_avatar(
            "/uploads/-/system/user/avatar/7/avatar.png"
        )

        self.assertIsNone(result)

    def test_private_gitlab_avatar_download_sends_token(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(
            GITLAB_URL="https://gitlab.example.com",
            GITLAB_TOKEN="private-token",
            REQUEST_TIMEOUT=45,
        )
        source.gitlab_api = SimpleNamespace(
            session=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(
                    status_code=200,
                    ok=True,
                    headers={"Content-Type": "image/png"},
                    content=b"avatar",
                ))
            )
        )

        result = source.download_avatar(
            "https://gitlab.example.com/avatar.png?width=32&size=64&s=80&v=1"
        )

        self.assertEqual(result, b"avatar")
        source.gitlab_api.session.get.assert_called_once_with(
            "https://gitlab.example.com/avatar.png?v=1",
            timeout=45,
            headers={"PRIVATE-TOKEN": "private-token"},
        )

    def test_gravatar_requests_full_size_without_placeholder(self):
        url = GitLabMigrationSource._avatar_download_url(
            "https://www.gravatar.com/avatar/hash?size=80&d=identicon"
        )

        self.assertEqual(
            url,
            "https://www.gravatar.com/avatar/hash?d=404&s=512",
        )

    def test_external_gitlab_avatar_uses_unauthenticated_request(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(
            GITLAB_URL="https://gitlab.example.com",
            GITLAB_TOKEN="private-token",
            REQUEST_TIMEOUT=45,
        )
        source.gitlab_api = SimpleNamespace(session=SimpleNamespace(get=Mock()))
        response = SimpleNamespace(
            status_code=200,
            ok=True,
            headers={"Content-Type": "image/png"},
            content=b"avatar",
        )

        with patch(
            "fg_migration.adapters.source_gitlab.requests.get",
            return_value=response,
        ) as get:
            result = source.download_avatar(
                "https://www.gravatar.com/avatar/hash?size=80"
            )

        self.assertEqual(result, b"avatar")
        get.assert_called_once_with(
            "https://www.gravatar.com/avatar/hash?s=512&d=404",
            timeout=45,
        )
        source.gitlab_api.session.get.assert_not_called()

    def test_cached_gitlab_user_prevents_user_reload(self):
        source = object.__new__(GitLabMigrationSource)
        source.source_system = "GitLab"
        source.cache = SimpleNamespace(
            get=Mock(return_value={
                "gpg_keys": [],
                "keys": [],
                "email": "cached@example.com",
                "full_name": "Cached User",
                "password": None,
                "username": "cached",
                "source_system": "GitLab",
                "avatar_url": None,
            }),
            put=Mock(),
        )
        source.gitlab_migration_config = SimpleNamespace(
            IGNORED_GITLAB_SYSTEM_USERS=frozenset(),
            IGNORE_GITLAB_SYSTEM_USERS=False,
        )
        source.gitlab_api = SimpleNamespace()
        source._iter_all_users = Mock(return_value=[
            SimpleNamespace(id=7, username="cached")
        ])
        source._is_ignore_gitlab_user = Mock(return_value=False)

        users = source._list_system_users_uncached()

        self.assertEqual(len(users), 1)
        self.assertEqual(users[0].username, "cached")
        source._is_ignore_gitlab_user.assert_not_called()
    def test_upload_api_download_returns_content(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_api = SimpleNamespace(
            http_get=Mock(return_value=SimpleNamespace(content=b"file")),
        )
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="123",
        )

        result = source.download_upload(repo, "secret", "file.bin")

        self.assertEqual(result, b"file")

    def test_upload_web_fallback_returns_content(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_config = SimpleNamespace(
            GITLAB_URL="https://gitlab.example.com"
        )
        source.gitlab_api = SimpleNamespace(
            http_get=Mock(side_effect=gitlab.GitlabError("API unavailable")),
            projects=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(
                    path_with_namespace="group/repo"
                ))
            ),
            session=SimpleNamespace(
                get=Mock(return_value=SimpleNamespace(
                    ok=True,
                    status_code=200,
                    headers={"Content-Type": "application/octet-stream"},
                    content=b"fallback",
                ))
            ),
        )
        repo = CanonicalRepo(
            is_individual=False,
            username="repo",
            name="repo",
            description="",
            owner_name="group",
            clone_url="",
            is_private=True,
            auth_password=None,
            auth_username=None,
            auth_token=None,
            source_system="GitLab",
            source_id="123",
        )

        with patch(
            "fg_migration.adapters.source_gitlab.fg_print.debug"
        ):
            result = source.download_upload(repo, "secret", "file.bin")

        self.assertEqual(result, b"fallback")

    def test_bot_username_is_filtered(self):
        source = object.__new__(GitLabMigrationSource)
        source.gitlab_migration_config = SimpleNamespace(
            IGNORED_GITLAB_SYSTEM_USERS=frozenset(),
        )

        self.assertTrue(
            source._is_ignore_gitlab_user(
                "project_01_bot_0123456789abcdef0123456789abcdef"
            )
        )

    def test_gitlab_avatar_url_removes_thumbnail_parameters(self):
        url = GitLabMigrationSource._avatar_download_url(
            "https://gitlab.example.com/avatar.png?width=32&size=64&s=80&v=1"
        )

        self.assertEqual(url, "https://gitlab.example.com/avatar.png?v=1")


if __name__ == "__main__":
    unittest.main()
