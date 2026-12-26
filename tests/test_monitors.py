import unittest

from fluxer_notifier.config import ConfigError
from tests.helpers import make_monitors


class MonitorFileTest(unittest.TestCase):
    def test_any_listed_value_matches_while_different_settings_combine(self):
        monitor = make_monitors("""
            [[monitor]]
            name = "News"
            users = [10, "20"]
            contains = ["release", "big trailer"]
            contains_all = "vi"
            has = ["image", "forward"]
            exclude_file_types = [".PNG"]
            exclude_contains = ["rumor"]
            pinned = true
        """).monitors[0]
        searches = monitor.searches()
        self.assertEqual(
            [(s["exact_phrases"], s["has"]) for s in searches],
            [
                (["vi", "release"], ["image"]),
                (["vi", "release"], ["snapshot"]),
                (["vi", "big trailer"], ["image"]),
                (["vi", "big trailer"], ["snapshot"]),
            ],
        )
        for search in searches:
            self.assertEqual(search["author_id"], ["10", "20"])
            self.assertEqual(search["exclude_attachment_extension"], ["png"])
            self.assertIs(search["pinned"], True)
            self.assertNotIn("", search)  # exclude_contains is not for the API

    def test_mistakes_are_reported_together_instead_of_widening_the_search(self):
        with self.assertRaises(ConfigError) as caught:
            make_monitors("""
                interval = 3

                [[monitor]]
                name = "A"
                user = ["10"]
                users = ["ada"]
                has = ["picture"]
                exclude_has = [["image"]]
                mentions = []
                interval = "2 minutes"
                servers = []
                channels = ["5"]

                [[monitor]]
                name = "A"
                contains = ["a", "b", "c", "d", "e", "f"]
                file_types = ["a", "b", "c", "d", "e"]
            """)
        message = str(caught.exception)
        for expected in (
            "unknown setting 'user'",
            "users: expected a numeric ID, received 'ada'",
            "has: expected one of image, video",
            "exclude_has: expected one of",
            "mentions: is empty",
            '- interval: expected "5 minutes" to "6 days"',
            "monitor 'A': interval: expected",
            "servers: is empty",
            "channels needs exactly one entry in servers",
            "two monitors are named 'A'",
            "needs 30 searches",
        ):
            self.assertIn(expected, message)
