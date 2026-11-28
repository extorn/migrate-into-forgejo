"""A factory for the source system"""

import configparser
import hashlib
from enum import StrEnum


from fg_migration.adapters.gitlab_types import GitLabApiBuilder
from fg_migration.core.config_types import (
    GitHubConfig,
    GitLabConfig,
    GitLabMigrationConfig,
    MigrationConfig,
)
from fg_migration.core.json_cache import JsonCache
from fg_migration.core.migration_source_type import MigrationSource
from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.adapters.source_github import (
    GitHubApi,
    GitHubError,
    GitHubMigrationSource,
)



class SourceFactory:
    """Build source system"""

    class SourceType(StrEnum):
        """List of valid source types and config value"""
        GITLAB = "gitlab"
        GITHUB = "github"

    @staticmethod
    def build_gitlab_source(
        config: configparser.RawConfigParser,
        cache_dir: str | None = None,
        refresh_cache: bool = False,
        cache_hours: float = 24,
    ) -> MigrationSource:
        """Builder for a GitLab source"""
        gitlab_config = GitLabConfig.from_config(config=config)
        migration_config_gitlab = GitLabMigrationConfig.from_config(config=config)

        gl_api_builder = GitLabApiBuilder(gitlab_config)
        gl_api = gl_api_builder.build_gitlab_api_client()
        gl_conn_success = gl_api_builder.test_gitlab_connection(gl_api)
        if not gl_conn_success:
            raise ConnectionError("Unable to connect to GitLab")

        cache = None
        if cache_dir is not None:
            identity = hashlib.sha256(
                f"{gitlab_config.GITLAB_URL}|{gitlab_config.GITLAB_TOKEN or ''}".encode()
            ).hexdigest()
            cache = JsonCache(
                cache_dir=cache_dir,
                identity=identity,
                max_age_hours=cache_hours,
                refresh=refresh_cache,
                secrets={
                    "auth_password": gitlab_config.GITLAB_ADMIN_PASS,
                    "auth_username": gitlab_config.GITLAB_ADMIN_USER,
                    "auth_token": gitlab_config.GITLAB_TOKEN,
                },
            )

        return GitLabMigrationSource(
                                    gitlab_api=gl_api,
                                    gitlab_config=gitlab_config,
                                    gitlab_migration_config=migration_config_gitlab,
                                    cache=cache,
                                    refresh_cache=refresh_cache)


    @staticmethod
    def build_github_source(
        config: configparser.RawConfigParser,
        cache_dir: str | None = None,
        refresh_cache: bool = False,
        cache_hours: float = 24,
    ) -> MigrationSource:
        github_config = GitHubConfig.from_config(config=config)
        api = GitHubApi(github_config)
        try:
            api.connect()
        except GitHubError as e:
            raise ConnectionError(str(e)) from e

        cache = None
        if cache_dir is not None:
            identity = hashlib.sha256(
                f"{github_config.GITHUB_URL}|{github_config.GITHUB_TOKEN}".encode()
            ).hexdigest()
            cache = JsonCache(
                cache_dir=cache_dir,
                identity=identity,
                max_age_hours=cache_hours,
                refresh=refresh_cache,
                secrets={
                    "auth_password": None,
                    "auth_username": None,
                    "auth_token": github_config.GITHUB_TOKEN,
                },
            )
        return GitHubMigrationSource(
            api=api,
            config=github_config,
            cache=cache,
            refresh_cache=refresh_cache,
        )


    SOURCE_BUILDERS = {
        SourceType.GITLAB: build_gitlab_source,
        SourceType.GITHUB: build_github_source,
    }

    @staticmethod
    def build_migration_source(
        config: configparser.RawConfigParser,
        migration_config: MigrationConfig,
        cache_dir: str | None = None,
        refresh_cache: bool = False,
        cache_hours: float = 24,
    ) -> MigrationSource:
        """
        Build an instance of MigrationSource

        Raises
        ------
            ConnectionError
                If a quick diagnostic test of the source system API fails
            ValueError
                If the source type is not recognised
        """

        try:
            source_type = SourceFactory.SourceType(migration_config.MIGRATION_SOURCE)
        except ValueError as exc:
            valid_types = ", ".join(t.value for t in SourceFactory.SourceType)
            dev_msg = ""
            err_msg = ""
            if "" != migration_config.MIGRATION_SOURCE:
                err_msg = f"Unsupported migration source '{migration_config.MIGRATION_SOURCE}'. "
                dev_msg = "\nPlease look at the README-Developers.md and " \
                          "consider implementing the desired source system"
            raise ValueError(
                f"{err_msg}Supported migration sources: {valid_types}{dev_msg}") from exc
        builder = SourceFactory.SOURCE_BUILDERS[source_type]
        return builder(
            config=config,
            cache_dir=cache_dir,
            refresh_cache=refresh_cache,
            cache_hours=cache_hours,
        )
