import tempfile
import unittest
from unittest.mock import patch

from fg_migration.core.checkpoint import Checkpoint
from fg_migration.core.json_cache import JsonCache
from fg_migration.core.canonical_types import CanonicalRepo


class CacheCheckpointTests(unittest.TestCase):
    def test_typed_cache_round_trips_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test")

            cache.put("attachment", b"\x89PNG\r\n")
            restored = cache.get("attachment")

            self.assertEqual(restored, b"\x89PNG\r\n")

    def test_typed_cache_restores_credentials_from_config(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(
                directory,
                "test",
                secrets={
                    "auth_password": "password",
                    "auth_username": "git",
                    "auth_token": "secret-token",
                },
            )
            repo = CanonicalRepo(
                is_individual=False,
                username="repo",
                name="repo",
                description="",
                owner_name="group",
                clone_url="",
                is_private=False,
                auth_password="password",
                auth_username="git",
                auth_token="secret-token",
                source_system="GitLab",
                source_id="1",
            )

            cache.put("repo", repo)
            restored = cache.get("repo")

            self.assertIsInstance(restored, CanonicalRepo)
            self.assertEqual(restored.auth_token, "secret-token")

            with open(cache.path("repo"), "r", encoding="utf-8") as handle:
                content = handle.read()
            self.assertNotIn("secret-token", content)

    def test_cache_identity_and_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "source-one", refresh=False)
            cache.put("repositories", [{"id": 1}])

            self.assertEqual(cache.get("repositories"), [{"id": 1}])

            other = JsonCache(directory, "source-two", refresh=False)
            self.assertIsNone(other.get("repositories"))

            refreshing = JsonCache(directory, "source-one", refresh=True)
            self.assertIsNone(refreshing.get("repositories"))

    def test_checkpoint_resumes_and_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test", max_age_hours=24)
            checkpoint = Checkpoint(cache, "repositories")
            checkpoint.mark("repo-2", "group/repo-2")

            with patch(
                "fg_migration.core.checkpoint.fg_print.warning"
            ) as warning:
                resume = checkpoint.resume_index(
                    ["repo-1", "repo-2", "repo-3"]
                )

            self.assertEqual(resume, 1)
            warning.assert_called_once()
            message = warning.call_args.args[0]
            self.assertIn("2/3", message)
            self.assertIn("group/repo-2", message)
            self.assertIn("Skipping the 1 earlier items", message)
            self.assertIn("--from-start", message)
            checkpoint.finish()
            self.assertEqual(checkpoint.resume_index(
                ["repo-1", "repo-2", "repo-3"]
            ), 0)

    def test_missing_checkpoint_item_warns_and_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test")
            checkpoint = Checkpoint(cache, "organizations")
            checkpoint.mark("org-removed", "team/removed")

            with patch(
                "fg_migration.core.checkpoint.fg_print.warning"
            ) as warning:
                resume = checkpoint.resume_index(["team/current"])

            self.assertEqual(resume, 0)
            warning.assert_called_once()
            message = warning.call_args.args[0]
            self.assertIn("team/removed", message)
            self.assertIn("no longer in the list", message)
            self.assertIn("Restarting from the beginning", message)
            self.assertIn("--from-start", message)

    def test_from_start_clears_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = JsonCache(directory, "test")
            checkpoint = Checkpoint(cache, "users")
            checkpoint.mark("alice")

            fresh = Checkpoint(cache, "users", from_start=True)

            self.assertEqual(fresh.resume_index(["alice", "bob"]), 0)
            self.assertIsNone(cache.get("checkpoint/users"))


if __name__ == "__main__":
    unittest.main()
