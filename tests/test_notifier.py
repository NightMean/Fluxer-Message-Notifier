import os
import tempfile
import unittest
from unittest import mock

from fluxer_notifier.__main__ import poll_once
from fluxer_notifier.fluxer import ApiError, FluxerClient
from fluxer_notifier.notifier import Notifier
from tests.helpers import FakeClient, FakeMailer, bodies, make_config, make_message


class PollTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient([make_message(100), make_message(101, user_id="20")])
        patcher = mock.patch.object(FluxerClient, "discover", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = {"token": "t"}

    def poll(self, **env):
        config = make_config(**env)
        mailer = FakeMailer(config)
        Notifier(config, self.state, mailer, lambda: None).poll()
        return mailer

    def test_first_poll_announces_and_later_polls_email_each_message_once(self):
        first = self.poll()
        self.assertEqual(first.subjects, ["Fluxer monitor active"])
        self.assertIn("Ada in Ada's Workshop (1 recent messages)", first.sent[0].get_content())

        self.client.messages += [
            make_message(102, "first"),
            make_message(103, "second"),
            make_message(104, "from bob", user_id="20"),
        ]
        second = self.poll()
        self.assertEqual(
            second.subjects,
            ["Workshop | New messages from Ada (2)", "Workshop | New messages from bob (1)"],
        )
        plain, _html = bodies(second.sent[0])
        self.assertLess(plain.index("second"), plain.index("first"))
        self.assertEqual(self.poll().subjects, [])

    def test_late_indexed_message_is_still_emailed(self):
        self.poll()
        self.client.messages.append(make_message(50, "indexed late"))
        self.assertEqual(self.poll().subjects, ["Workshop | New messages from Ada (1)"])

    def test_added_user_does_not_backfill_or_delay_others(self):
        self.poll(FLUXER_USER_IDS="10:Ada")
        self.client.messages.append(make_message(102))
        mailer = self.poll(FLUXER_USER_IDS="10:Ada,20:Bob")
        self.assertEqual(
            mailer.subjects, ["Fluxer monitor active", "Workshop | New messages from Ada (1)"]
        )
        self.assertNotIn("Ada in", mailer.sent[0].get_content())

    def test_lost_membership_fails_instead_of_reporting_nothing(self):
        self.client.joined = {"7": "Other"}
        with self.assertRaisesRegex(ApiError, "UNKNOWN_GUILD"):
            self.poll()


class FailureReportTest(unittest.TestCase):
    def test_same_failure_emails_once_per_day_but_new_kinds_still_report(self):
        with tempfile.TemporaryDirectory() as directory:
            config = make_config(FLUXER_STATE_FILE=os.path.join(directory, "state.json"))
            mailer = FakeMailer(config)
            errors = [
                ApiError(404, "UNKNOWN_GUILD"),
                ApiError(404, "UNKNOWN_GUILD"),
                ApiError(401, "SESSION_LOST"),
            ]
            with (
                mock.patch("fluxer_notifier.__main__.SmtpMailer", return_value=mailer),
                mock.patch.object(FluxerClient, "discover", side_effect=errors),
            ):
                self.assertEqual([poll_once(config) for _ in errors], [1, 1, 1])
        self.assertEqual(
            mailer.subjects,
            ["Fluxer monitor lost access to community", "Fluxer monitor auth failure"],
        )
