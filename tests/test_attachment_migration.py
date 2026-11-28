import unittest

from fg_migration.adapters.source_gitlab import GitLabMigrationSource
from fg_migration.services.attachment_migrator import AttachmentMigrator


class AttachmentMigrationTests(unittest.TestCase):
    def test_gitlab_upload_regex_finds_secret_and_filename(self):
        pattern = GitLabMigrationSource.upload_link_pattern(
            object.__new__(GitLabMigrationSource)
        )
        body = (
            "https://gitlab.example.com/group/repo/-/uploads/"
            "0123456789abcdef0123456789abcdef/report.pdf"
        )

        match = pattern.search(body)

        self.assertIsNotNone(match)
        self.assertEqual(match.group("secret"), "0123456789abcdef0123456789abcdef")
        self.assertEqual(match.group("filename"), "report.pdf")

    def test_attachment_links_are_unique_and_ordered(self):
        migrator = object.__new__(AttachmentMigrator)
        migrator.link_pattern = GitLabMigrationSource.upload_link_pattern(
            object.__new__(GitLabMigrationSource)
        )
        body = (
            "/uploads/0123456789abcdef0123456789abcdef/a.png "
            "/uploads/0123456789abcdef0123456789abcdef/a.png "
            "/uploads/abcdef0123456789abcdef0123456789/b.pdf"
        )

        links = migrator._links(body)

        self.assertEqual(
            links,
            [
                ("0123456789abcdef0123456789abcdef", "a.png"),
                ("abcdef0123456789abcdef0123456789", "b.pdf"),
            ],
        )

    def test_extension_is_inferred_from_file_signature(self):
        self.assertEqual(
            AttachmentMigrator._extension(b"\x89PNG rest"),
            ".png",
        )
        self.assertEqual(
            AttachmentMigrator._extension(b"%PDF rest"),
            ".pdf",
        )
        self.assertIsNone(
            AttachmentMigrator._extension(b"unknown")
        )


if __name__ == "__main__":
    unittest.main()
