import unittest
from unittest.mock import Mock, patch

import requests

from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.services.migrator import Migrator


class AvatarHandlingTests(unittest.TestCase):
    def test_gitlab_avatar_removes_thumbnail_parameters(self):
        url = GitLabMigrationSource._avatar_download_url(
            "https://gitlab.example.com/uploads/avatar.png?width=32&size=64"
        )

        self.assertEqual(
            url,
            "https://gitlab.example.com/uploads/avatar.png",
        )

    def test_download_rejects_missing_avatar(self):
        migrator = object.__new__(Migrator)
        response = Mock()
        response.raise_for_status.side_effect = requests.exceptions.HTTPError()

        with patch("fg_migration.services.migrator.requests.get",
                   return_value=response):
            result = migrator._download_avatar("https://example.com/avatar.png")

        self.assertIsNone(result)

    def test_download_rejects_non_image_content(self):
        migrator = object.__new__(Migrator)
        response = Mock()
        response.headers = {"Content-Type": "text/html"}
        response.raise_for_status.return_value = None

        with patch("fg_migration.services.migrator.requests.get",
                   return_value=response):
            result = migrator._download_avatar("https://example.com/avatar")

        self.assertIsNone(result)

    def test_download_accepts_image_content(self):
        migrator = object.__new__(Migrator)
        response = Mock()
        response.headers = {"Content-Type": "image/png"}
        response.content = b"png-data"
        response.raise_for_status.return_value = None

        with patch("fg_migration.services.migrator.requests.get",
                   return_value=response):
            result = migrator._download_avatar("https://example.com/avatar.png")

        self.assertEqual(result, b"png-data")


if __name__ == "__main__":
    unittest.main()
