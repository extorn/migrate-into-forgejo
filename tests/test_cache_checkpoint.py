import tempfile
import unittest

from fg_migration.core.checkpoint import Checkpoint
from fg_migration.core.json_cache import JsonCache


class CacheCheckpointTests(unittest.TestCase):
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

            resume = checkpoint.resume_index(["repo-1", "repo-2", "repo-3"])

            self.assertEqual(resume, 1)
            checkpoint.finish()
            self.assertEqual(checkpoint.resume_index(
                ["repo-1", "repo-2", "repo-3"]
            ), 0)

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
