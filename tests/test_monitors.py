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

    def test_one_monitor_has_several_recipients_and_webhooks(self):
        monitor = make_monitors("""
            [[monitor]]
            name = "News"
            email_to = ["a@example.com", "Bob <b@example.com>"]
            discord_webhooks = [
                "https://discord.com/api/webhooks/1/a-B_c",
                "https://ptb.discordapp.com/api/v9/webhooks/2/d?thread_id=3",
            ]
        """).monitors[0]
        self.assertEqual(monitor.email_to, "a@example.com, Bob <b@example.com>")
        self.assertEqual(monitor.channels, {"email", "discord:1", "discord:2/3"})

    def test_mistyped_webhook_is_not_repeated_because_it_is_secret(self):
        with self.assertRaisesRegex(ConfigError, "discord_webhooks: expected an address") as caught:
            make_monitors("""
                [[monitor]]
                name = "News"
                discord_webhooks = "https://discord.com/api/webhook/1/secret"
            """)
        self.assertNotIn("secret", str(caught.exception))

    def test_mistakes_are_reported_together_instead_of_widening_the_search(self):
        with self.assertRaises(ConfigError) as caught:
            make_monitors("""
                interval = 3
                discord_name = "My Discord bot"
                failure_emails = "no"
                account_name = "everyone"
                start_messages = 1
                outage_email_after = "now"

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
            "- discord_name: expected at most 80 characters",
            "- failure_emails: expected true or false",
            "- account_name: expected at most 32 characters",
            "- start_messages: expected true or false",
            "- outage_email_after: expected",
            "monitor 'A': interval: expected",
            "servers: is empty",
            "channels needs exactly one entry in servers",
            "two monitors are named 'A'",
            "needs 30 searches",
        ):
            self.assertIn(expected, message)
