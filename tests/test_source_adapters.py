import configparser
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
import gitlab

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
