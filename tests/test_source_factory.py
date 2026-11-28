import configparser
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fg_migration.core.migration_source import SourceFactory


class SourceFactoryTests(unittest.TestCase):
    def test_build_migration_source_dispatches_and_forwards_options(self):
        config = configparser.RawConfigParser()
        migration_config = SimpleNamespace(MIGRATION_SOURCE="github")
        expected_source = object()
        builder = Mock(return_value=expected_source)

        with patch.dict(
            SourceFactory.SOURCE_BUILDERS,
            {SourceFactory.SourceType.GITHUB: builder},
        ):
            source = SourceFactory.build_migration_source(
                config=config,
                migration_config=migration_config,
                cache_dir="cache",
                refresh_cache=True,
                cache_hours=12,
            )

        self.assertIs(source, expected_source)
        builder.assert_called_once_with(
            config=config,
            cache_dir="cache",
            refresh_cache=True,
            cache_hours=12,
        )

    def test_build_gitlab_source_wires_client_and_configs(self):
        config = configparser.RawConfigParser()
        gitlab_config = object()
        migration_config = object()
        api = object()
        expected_source = object()
        builder = Mock()
        builder.build_gitlab_api_client.return_value = api
        builder.test_gitlab_connection.return_value = True

        with (
            patch(
                "fg_migration.core.migration_source.GitLabConfig.from_config",
                return_value=gitlab_config,
            ),
            patch(
                "fg_migration.core.migration_source.GitLabMigrationConfig.from_config",
                return_value=migration_config,
            ),
            patch(
                "fg_migration.core.migration_source.GitLabApiBuilder",
                return_value=builder,
            ),
            patch(
                "fg_migration.core.migration_source.GitLabMigrationSource",
                return_value=expected_source,
            ) as source_constructor,
        ):
            source = SourceFactory.build_gitlab_source(config=config)

        self.assertIs(source, expected_source)
        source_constructor.assert_called_once_with(
            gitlab_api=api,
            gitlab_config=gitlab_config,
            gitlab_migration_config=migration_config,
            cache=None,
            refresh_cache=False,
        )

    def test_build_gitlab_source_rejects_failed_connection_check(self):
        config = configparser.RawConfigParser()
        builder = Mock()
        builder.build_gitlab_api_client.return_value = object()
        builder.test_gitlab_connection.return_value = False

        with (
            patch(
                "fg_migration.core.migration_source.GitLabConfig.from_config",
                return_value=object(),
            ),
            patch(
                "fg_migration.core.migration_source.GitLabMigrationConfig.from_config",
                return_value=object(),
            ),
            patch(
                "fg_migration.core.migration_source.GitLabApiBuilder",
                return_value=builder,
            ),
            patch("fg_migration.core.migration_source.GitLabMigrationSource") as source_constructor,
        ):
            with self.assertRaisesRegex(ConnectionError, "Unable to connect to GitLab"):
                SourceFactory.build_gitlab_source(config=config)

        source_constructor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
