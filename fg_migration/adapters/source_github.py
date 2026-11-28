"""GitHub migration source adapter."""
import re
import time
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit

import requests

from fg_migration.core.config_types import GitHubConfig
from fg_migration.core.canonical_types import (
    CanonicalGpgKey,
    CanonicalKey,
    CanonicalOrganization,
    CanonicalOrganizationMembership,
    CanonicalOrganizations,
    CanonicalRepo,
    CanonicalRepoMembership,
    CanonicalRepoMemberships,
    CanonicalSystemUser,
)
from fg_migration.adapters.destination_forgejo import ForgejoRepositoryRole
from fg_migration.core.migration_source_type import MigrationSource
from fg_migration.core.json_cache import JsonCache, dataclass_from_dict
from fg_migration.utils import fg_print


class GitHubError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class GitHubApi:
    def __init__(self, config: GitHubConfig):
        self.config = config
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {config.GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )

    def connect(self) -> str:
        data = self.get("/user")
        return data["login"]

    def get(self, path: str, params=None):
        url = (
            path
            if path.startswith("http")
            else f"{self.config.GITHUB_API_URL}{path}"
        )
        for attempt in range(3):
            try:
                response = self.session.get(
                    url,
                    params=params,
                    timeout=self.config.REQUEST_TIMEOUT,
                )
                if response.status_code in (403, 429) and self._is_rate_limited(response):
                    wait = self._wait_seconds(response)
                    if wait is not None:
                        fg_print.warning(
                            f"GitHub rate limit reached ({urlsplit(url).path}), "
                            f"waiting {wait}s before retrying"
                        )
                        time.sleep(wait)
                        continue

                if 500 <= response.status_code < 600:
                    if attempt < 2:
                        time.sleep(2 ** attempt)
                        continue

                if not response.ok:
                    message = self._message(response)
                    raise GitHubError(
                        message,
                        status_code=response.status_code,
                    )

                if not response.content:
                    return {}
                return response.json()
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 2:
                    raise GitHubError("GitHub request timed out")
                time.sleep(2 ** attempt)
            except requests.RequestException as e:
                raise GitHubError(
                    str(e),
                    status_code=getattr(e.response, "status_code", None)
                    if getattr(e, "response", None) is not None
                    else None,
                ) from e
        raise GitHubError("GitHub request failed")

    @staticmethod
    def _is_rate_limited(response: requests.Response) -> bool:
        if "Retry-After" in response.headers:
            return True
        if response.headers.get("X-RateLimit-Remaining") == "0":
            return True
        try:
            return "secondary rate limit" in response.text.lower()
        except (AttributeError, UnicodeDecodeError):
            return False

    @staticmethod
    def _message(response: requests.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict):
                message = body.get("message")
                if message:
                    return f"HTTP {response.status_code}: {message}"
        except (ValueError, requests.RequestException):
            pass
        return f"HTTP {response.status_code}: {response.reason or 'GitHub API error'}"

    def paginate(self, path: str, params=None) -> Iterator[dict]:
        params = dict(params or {})
        params["per_page"] = self.config.API_MAX_PAGE_SIZE
        page = 1
        while True:
            page_params = dict(params)
            page_params["page"] = page
            data = self.get(path, page_params)
            if not isinstance(data, list):
                break
            yield from data
            if len(data) < self.config.API_MAX_PAGE_SIZE:
                break
            page += 1

    @staticmethod
    def _wait_seconds(response: requests.Response) -> int:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(1, int(retry_after))
            except ValueError:
                pass
        reset = response.headers.get("X-RateLimit-Reset")
        if reset:
            try:
                return max(1, int(reset) - int(time.time()))
            except ValueError:
                pass
        return 60


class GitHubMigrationSource(MigrationSource):
    source_system = "GitHub"
    ROLE_MAP = {
        "owner": "OWNER",
        "admin": "MAINTAINER",
        "maintain": "MAINTAINER",
        "write": "DEVELOPER",
        "triage": "REPORTER",
        "read": "GUEST",
    }

    def __init__(
        self,
        api: GitHubApi,
        config: GitHubConfig,
        cache: JsonCache | None = None,
        refresh_cache: bool = False,
    ):
        self.api = api
        self.config = config
        self.cache = cache
        self.refresh_cache = refresh_cache

    def get_source_system_name(self) -> str:
        return self.source_system

    def migration_service(self) -> str:
        return "github"

    def list_mapped_forgejo_repository_roles(self) -> set:
        return {
            ForgejoRepositoryRole(role)
            for role in set(self.ROLE_MAP.values())
        }

    def get_repository_role(
        self, source_access_level: str
    ) -> ForgejoRepositoryRole:
        role = self.ROLE_MAP.get(source_access_level.lower())
        if role is None:
            role = f"GitHub_Custom_{source_access_level}"
        return ForgejoRepositoryRole(role, is_custom=role.startswith("GitHub_Custom"))

    def get_nearest_repository_role(
        self,
        source_access_level: str,
        allow_downgrade: bool,
        allow_upgrade: bool,
    ) -> ForgejoRepositoryRole | None:
        return self.get_repository_role(source_access_level)

    def _cached(self, key: str, cls, loader):
        if self.cache is not None:
            value = self.cache.get(key)
            if value is not None:
                if isinstance(value, list):
                    return [
                        dataclass_from_dict(item, cls)
                        for item in value
                    ]
                return dataclass_from_dict(value, cls)
        result = loader()
        if self.cache is not None:
            self.cache.put(key, result)
        return result


    def _item_get(self, key: str, cls):
        if self.cache is None:
            return None
        value = self.cache.get(key)
        if value is None:
            return None
        return dataclass_from_dict(value, cls)


    def _item_put(self, key: str, value) -> None:
        if self.cache is not None:
            self.cache.put(key, value)

    def list_repositories(self) -> list[CanonicalRepo]:
        def load():
            repos = []
            for repo in self.api.paginate(
                "/user/repos",
                {"affiliation": "owner,collaborator,organization_member"},
            ):
                cache_key = f"github/items/repositories/{repo['id']}"
                cached_repo = self._item_get(cache_key, CanonicalRepo)
                if cached_repo is not None:
                    repos.append(cached_repo)
                    continue
                owner = repo["owner"]
                canonical_repo = CanonicalRepo(
                    source_system=self.source_system,
                    source_id=str(repo["id"]),
                    is_individual=owner["type"] == "User",
                    username=repo["name"],
                    name=repo["name"],
                    owner_name=owner["login"],
                    clone_url=repo["clone_url"],
                    is_private=bool(repo.get("private")),
                    description=repo.get("description") or "",
                    auth_username=None,
                    auth_password=None,
                    auth_token=self.config.GITHUB_TOKEN,
                    source_type="Repository",
                    is_archived=bool(repo.get("archived")),
                )
                repos.append(canonical_repo)
                self._item_put(
                    f"github/items/repositories/{repo['id']}",
                    canonical_repo,
                )
            return repos

        return self._cached("github/repositories", CanonicalRepo, load)

    def list_organizations(self) -> CanonicalOrganizations:
        def load():
            organizations = []
            for org in self.api.paginate("/user/orgs"):
                cache_key = f"github/items/organizations/{org['login']}"
                cached_org = self._item_get(
                    cache_key,
                    CanonicalOrganization,
                )
                if cached_org is not None:
                    organizations.append(cached_org)
                    continue
                details = self.api.get(f"/orgs/{org['login']}")
                memberships = []
                owners = {
                    user["login"]
                    for user in self.api.paginate(
                        f"/orgs/{org['login']}/members",
                        {"role": "admin"},
                    )
                }
                for user in self.api.paginate(
                    f"/orgs/{org['login']}/members"
                ):
                    if user.get("type") != "User":
                        continue
                    memberships.append(
                        CanonicalOrganizationMembership(
                            org_username=org["login"],
                            username=user["login"],
                            access_level=(
                                "owner"
                                if user["login"] in owners
                                else (
                                    details.get(
                                        "default_repository_permission"
                                    )
                                    or "read"
                                )
                            ),
                        )
                    )
                canonical_org = CanonicalOrganization(
                    source_system=self.source_system,
                    source_type="Organization",
                    username=org["login"],
                    full_name=details.get("name") or org["login"],
                    description=details.get("description") or "",
                    memberships=memberships,
                )
                organizations.append(canonical_org)
                self._item_put(
                    f"github/items/organizations/{org['login']}",
                    canonical_org,
                )
            return CanonicalOrganizations(
                source_type="Organizations",
                members=organizations,
            )

        return self._cached(
            "github/organizations",
            CanonicalOrganizations,
            load,
        )

    def list_repository_accessors(
        self, repo: CanonicalRepo
    ) -> CanonicalRepoMemberships:
        def load():
            members = []
            try:
                for user in self.api.paginate(
                    f"/repos/{repo.owner_name}/{repo.name}/collaborators",
                    {"affiliation": "all"},
                ):
                    if user.get("type") != "User":
                        continue
                    permission = user.get("role_name")
                    if not permission:
                        permissions = user.get("permissions") or {}
                        for name, key in (
                            ("admin", "admin"),
                            ("maintain", "maintain"),
                            ("write", "push"),
                            ("triage", "triage"),
                            ("read", "pull"),
                        ):
                            if permissions.get(key):
                                permission = name
                                break
                    members.append(
                        CanonicalRepoMembership(
                            username=user["login"],
                            repository=repo,
                            hierarchy=None,
                            access_level=permission or "read",
                        )
                    )
            except GitHubError as e:
                fg_print.warning(
                    f"Unable to list collaborators for "
                    f"{repo.owner_name}/{repo.name}: {e}"
                )
            return CanonicalRepoMemberships(
                source_system=self.source_system,
                source_type="Users",
                members=members,
            )

        return self._cached(
            f"github/repository-accessors/{repo.source_id}",
            CanonicalRepoMemberships,
            load,
        )

    def list_system_users(self) -> list[CanonicalSystemUser]:
        def load():
            users = []
            user_ids = {}
            try:
                me = self.api.get("/user")
                user_ids[me["id"]] = me["login"]
                for repo in self.list_repositories():
                    try:
                        for user in self.api.paginate(
                            f"/repos/{repo.owner_name}/{repo.name}/collaborators",
                            {"affiliation": "all"},
                        ):
                            if user.get("type") == "User":
                                user_ids[user["id"]] = user["login"]
                    except GitHubError:
                        continue
                for org in self.list_organizations().members:
                    try:
                        for user in self.api.paginate(
                            f"/orgs/{org.username}/members"
                        ):
                            if user.get("type") == "User":
                                user_ids[user["id"]] = user["login"]
                    except GitHubError:
                        continue

                for user_id, login in user_ids.items():
                    try:
                        cache_key = f"github/items/users/{user_id}"
                        cached_user = self._item_get(
                            cache_key,
                            CanonicalSystemUser,
                        )
                        if cached_user is not None:
                            users.append(cached_user)
                            continue

                        details = self.api.get(f"/users/{login}")
                        email = details.get("email")
                        if login == me["login"] and not email:
                            try:
                                emails = self.api.get("/user/emails")
                                email = next(
                                    (
                                        item["email"]
                                        for item in emails
                                        if item.get("primary")
                                    ),
                                    email,
                                )
                            except GitHubError:
                                pass
                        if not email:
                            email = f"{login}@noemail-github.local"
                        keys = [
                            CanonicalKey(
                                name=f"github-{key['id']}",
                                key=key["key"],
                            )
                            for key in self.api.paginate(
                                f"/users/{login}/keys"
                            )
                        ]
                        gpg_keys = [
                            CanonicalGpgKey(
                                name=key.get("key_id"),
                                armored_public_key=(
                                    key.get("raw_key")
                                    or key.get("public_key")
                                ),
                                armored_signature=None,
                            )
                            for key in self.api.paginate(
                                f"/users/{login}/gpg_keys"
                            )
                        ]
                        canonical_user = CanonicalSystemUser(
                                gpg_keys=gpg_keys,
                                keys=keys,
                                email=email,
                                full_name=details.get("name") or login,
                                password=None,
                                username=login,
                                source_system=self.source_system,
                                avatar_url=details.get("avatar_url"),
                        )
                        users.append(canonical_user)
                        self._item_put(cache_key, canonical_user)
                    except GitHubError as e:
                        fg_print.warning(
                            f"Failed to load GitHub user {login}: {e}"
                        )
            except GitHubError as e:
                fg_print.error(f"Failed to load GitHub users: {e}")
            return users

        return self._cached(
            "github/users",
            CanonicalSystemUser,
            load,
        )

    def upload_link_pattern(self) -> re.Pattern:
        configured_host = urlsplit(self.config.GITHUB_URL).netloc
        hosts = "|".join(
            re.escape(host)
            for host in dict.fromkeys(("github.com", configured_host))
            if host
        )
        github_host = rf"(?:{hosts})"
        filename = r"(?P<filename>[^/\s()<>\"'\[\]?#]+)"
        return re.compile(
            r"(?P<secret>https://(?:"
            rf"{github_host}/user-attachments/(?:assets|files/\d+)"
            rf"|(?:private-)?user-images\.githubusercontent\.com/\d+"
            rf"|{github_host}/[^/\s()<>\"'\[\]]+/[^/\s()<>\"'\[\]]+/(?:assets|files)/\d+"
            rf")/{filename}(?:\?[^\s()<>\"'\[\]]*)?)"
        )

    def download_upload(
        self, repo: CanonicalRepo, secret: str, filename: str
    ) -> bytes | None:
        url = secret
        if not url.startswith("http"):
            url = f"{self.config.GITHUB_URL}{secret}"
        try:
            response = self.api.session.get(
                url,
                headers={"Accept": "*/*"},
                timeout=self.config.REQUEST_TIMEOUT,
            )
            if response.ok:
                content_type = response.headers.get("Content-Type", "")
                if "text/html" not in content_type:
                    return response.content
        except requests.RequestException:
            return None
        return None


    def download_avatar(self, avatar_url: str) -> bytes | None:
        parts = urlsplit(avatar_url)
        query = dict(parse_qsl(parts.query))
        query.update({"s": "512", "d": "404"})
        url = parts._replace(query=urlencode(query)).geturl()
        try:
            response = requests.get(
                url,
                timeout=self.config.REQUEST_TIMEOUT,
            )
            if response.ok:
                content_type = response.headers.get("Content-Type", "")
                if content_type.startswith("image/"):
                    return response.content
            if response.status_code != 404:
                fg_print.warning(
                    f"Failed to download GitHub avatar {url}: "
                    f"HTTP {response.status_code}"
                )
        except requests.RequestException as e:
            fg_print.warning(
                f"Failed to download GitHub avatar {url}: {e}"
            )
        return None
