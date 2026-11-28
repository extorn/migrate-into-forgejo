import unittest
from unittest.mock import Mock, patch

import requests

from fg_migration.adapters.gitlab_types import GitLabApiPaginator
from fg_migration.adapters.forgejo_types import ApiPaginator


class GitLabApiPaginatorTests(unittest.TestCase):
    def test_timeout_is_retried_three_times(self):
        paginator = GitLabApiPaginator(gl_api=object(), page_size=50)
        fetch = Mock(
            side_effect=[
                requests.exceptions.Timeout(),
                requests.exceptions.Timeout(),
                [{"id": 1}],
            ]
        )

        with patch("fg_migration.adapters.gitlab_types.time.sleep") as sleep:
            items = list(paginator.iterate(fetch))

        self.assertEqual(items, [{"id": 1}])
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_non_transient_http_error_is_not_retried(self):
        paginator = GitLabApiPaginator(gl_api=object(), page_size=50)
        error = requests.exceptions.HTTPError()
        fetch = Mock(side_effect=error)

        with self.assertRaises(Exception):
            list(paginator.iterate(fetch))

        fetch.assert_called_once()


class ForgejoApiPaginatorTests(unittest.TestCase):
    def test_timeout_is_retried(self):
        paginator = ApiPaginator(fg_api=object(), page_size=50)
        fetch = Mock(side_effect=[TimeoutError(), [{"id": 1}]])

        with patch("fg_migration.adapters.forgejo_types.time.sleep") as sleep:
            items = list(paginator.iterate(fetch))

        self.assertEqual(items, [{"id": 1}])
        self.assertEqual(fetch.call_count, 2)
        sleep.assert_called_once()

if __name__ == "__main__":
    unittest.main()
