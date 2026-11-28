import unittest
from types import SimpleNamespace

from fg_migration.adapters.source_github import GitHubMigrationSource


class GitHubSourceTests(unittest.TestCase):
    def test_migration_service_is_github(self):
        source = object.__new__(GitHubMigrationSource)

        self.assertEqual(source.migration_service(), "github")
    def test_permission_mapping(self):
        source = object.__new__(GitHubMigrationSource)

        self.assertEqual(
            source.get_repository_role("admin").id,
            "MAINTAINER",
        )
        self.assertEqual(
            source.get_repository_role("write").id,
            "DEVELOPER",
        )

    def test_repository_listing(self):
        api = SimpleNamespace()

        def paginate(path, params=None):
            if path == "/user/repos":
                return iter([
                    {
                        "id": 123,
                        "name": "repo",
                        "owner": {"type": "Organization", "login": "group"},
                        "clone_url": "https://github.com/group/repo.git",
                        "private": True,
                        "description": "test",
                        "archived": False,
                    }
                ])
            return iter([])

        api.paginate = paginate
        source = GitHubMigrationSource(
            api=api,
            config=SimpleNamespace(GITHUB_TOKEN="token"),
        )

        repos = source.list_repositories()

        self.assertEqual(len(repos), 1)
        self.assertEqual(repos[0].source_id, "123")
        self.assertEqual(repos[0].owner_name, "group")
        self.assertFalse(repos[0].is_individual)


if __name__ == "__main__":
    unittest.main()
